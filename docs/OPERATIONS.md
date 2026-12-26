# Operations

`scripts/bridgectl.py` runs every off-chain role. Each command takes `--config config.json`:

```json
{
  "vault": {"algod_url": "http://127.0.0.1:8080", "algod_token_env": "ALGO_TOKEN", "app_id": 0},
  "voi": {"algod_url": "http://127.0.0.1:8081", "algod_token_env": "VOI_TOKEN", "app_id": 0},
  "guardians": ["https://guardian-1.example", "https://guardian-2.example", "https://guardian-3.example"],
  "submitter_mnemonic_env": "SUBMITTER_MNEMONIC",
  "pauser_mnemonic_env": "PAUSER_MNEMONIC",
  "min_relay_amount": 1000000,
  "wallet_monitor_path": "wallet_monitor.sqlite",
  "signer": {
    "type": "pkcs11",
    "module": "/usr/lib/your-hsm/pkcs11.so",
    "token_label": "bridge",
    "key_label": "guardian",
    "pin_env": "HSM_PIN"
  }
}
```

Secrets are read from the named environment variables and never from the file. Guardians need `signer`; relayers need `submitter_mnemonic_env`. The submitter account only pays fees, so keep its balance small. Relayers and the monitor also need `pauser_mnemonic_env` if they should pause the Voi bridge when the vault is impaired.

Guardian HTTP authentication uses `MONSTERBRIDGE_GUARDIAN_TOKEN`. Binding a guardian to any non-loopback address requires that token. Relayers and the monitor send `Authorization: Bearer <token>` when it is set. Each client IP is limited to 60 requests per rolling 60 seconds, and request sockets time out after 10 seconds. Relayers refuse guardian replies larger than 64 KiB.

The `insecure-local` signer is refused unless `MONSTERBRIDGE_ALLOW_INSECURE_LOCAL_SIGNER=1`. Production guardians must use PKCS#11.

## Guardian keys

- Generate each key inside its own HSM as Ed25519, sensitive and non-extractable. `bridgectl` refuses an extractable key.
- Give each guardian a different operator, location, and HSM. Three keys run by one person are one key.
- A non-extractable key has no backup. Replace a lost HSM by rotation. Keep enough spare guardians above the threshold to do so.
- Run your own Algorand and Voi nodes. A guardian attests to what its nodes report, so a shared or hosted node can deceive the quorum.
- Choose a recovery account that is a multisig held by people who are neither guardians nor the pauser.

### Bootstrap ceremony

1. Every guardian publishes their public key. Read the keys back to each other over a second channel.
2. The deployer calls `create` on both chains, then shares the app ids.
3. On each side, every guardian runs the command below, compares the printed set with the agreed one, and shares the output file:

   ```bash
   python scripts/bridgectl.py --config config.json admin sign accept-bootstrap --side vault \
     --threshold 2 --key <key-0> --key <key-1> --key <key-2> > accept-<me>.json
   ```

4. The deployer runs `admin combine` with the same arguments plus `--signatures accept-*.json`, and passes the resulting `signatures` to `bootstrap`. The contract rejects the call unless every guardian signed.

### Planned rotation

Run this on both sides. Epochs are independent, so the order does not matter.

1. `admin sign rotate --side vault --threshold 2 --expiry-round <round> --key ...` by a current quorum, then `admin submit` with the same arguments and `--signatures`. Choose a short expiry, typically a few hundred to a few thousand rounds ahead. The contract rejects any `expiry_round` more than 30,000 rounds after the submission round.
2. `admin sign accept-rotation --side vault` by **every** new guardian.
3. Start the new guardian services and add their URLs to every relayer and monitor config. Leave the old services running.
4. After the timelock, `admin submit accept-rotation --side vault --signatures ...`.
5. When both sides have rotated, stop the old services.

Open transfers need no manual re-signing. The relayer asks for new signatures on its next pass.

### Suspected key compromise

- **Fewer than the threshold:** rotate the key out. The attacker cannot move funds alone.
- **Threshold or more:** pause both sides now. The attacker can still sign an unpause after the timelock, and can cancel a recovery rotation, so a pause only buys time.
- **An unplanned `rotation-pending` alert:** a quorum runs `admin sign cancel-rotation`, then `admin submit`. If the recovery account made the proposal, also run `set-recovery`.

### Lost quorum

If too few guardians remain to sign, the recovery account calls `recovery_propose_rotation` on both sides. It takes effect after seven ordinary timelocks, and the new guardians then complete steps 2 to 4 above. They can claim or refund everything that got stuck.

If recovery was disabled with the zero address, a lost quorum locks the funds permanently.

## Fees, operating reserve, and Voi liquidity

Inspect live fee state with `python scripts/bridgectl.py --config config.json fees`. A guardian quorum updates rates and treasuries with `admin sign set-fee-config` / `admin submit set-fee-config`, passing `--fee-bps`, `--min-fee`, `--ops-reserve-cap`, `--ops-treasury`, and `--voi-liquidity-treasury`. Withdraw operating reserve with `admin sign withdraw-ops-reserve --amount <micro-usdc>`. Anyone holding the submitter key can sweep leftover surplus with `sweep-voi-liquidity --side vault` or `--side voi` once `voi_liquidity_treasury` is set.

## Relayers

```bash
python scripts/bridgectl.py --config config.json relay
```

Run at least two, with different operators and submitter accounts. Each relayer persists the last settled nonce cursor in `wallet_monitor_path`, so a restart continues from that cursor instead of rescanning from nonce 0. A transfer that a relayer skips or misses can still be submitted by anyone.

Each pass claims open transfers, refunds expired ones, and calls `pause_if_impaired` if the vault is frozen or short of USDC. When vault impairment is detected, or the vault has already auto-paused for that reason, the relayer also pauses the Voi bridge with the configured pauser key. If no pauser key is configured, it logs a critical alert and leaves the Voi pause to an operator. Relayers and guardians share `wallet_monitor_path`. Every observed, rejected, or reverted attempt is recorded. If a wallet's attempted total exceeds `$10` (`10_000_000` micro-USDC) in any rolling 3,600-second window, the wallet is flagged, a structured alert is logged, and further signatures or relays for that wallet are refused until the flag is cleared. A guardian quorum should also submit `flag_wallet` on both chains so the contracts reject the wallet even if a caller bypasses the relayer.

Expired transfers can still be refunded while either side is paused. After a claim, a guardian quorum should call `cleanup_claimed_transfer` so the source `T` box MBR returns to the original sender.

## Monitoring

```bash
python scripts/bridgectl.py --config config.json monitor
```

It exits 0 when healthy, 1 on warnings, and 2 on critical alerts, including when it cannot reach a node. Run it every minute from a machine that hosts no other role.

| Alert | Action |
| --- | --- |
| `vault-impaired` | The monitor pauses the Voi bridge when `pauser_mnemonic_env` is set. If it is not set, pause the Voi bridge yourself. See the next section. |
| `unbacked-supply` | Pause both sides. Treat it as a guardian compromise. |
| `no-quorum` | Restore guardians, or start a recovery rotation. |
| `rotation-pending` | Confirm it was planned. Otherwise cancel it. |
| `guardian-down` | Restore that guardian before another fails. |
| `transfer-stuck` | Check relayer logs, the recipient's opt-in, and the epoch cap. |
| `refund-due` | Check that relayers and a quorum are running. |
| `paused` | Expected during an incident. |
| `wallet-flagged` | A wallet attempted more than `$10` in one hour. Keep refusing that wallet, submit `flag_wallet` with a guardian quorum, and clear both flags only after review. |

## USDC issuer freeze or clawback

Circle can freeze the vault or claw USDC back from it. No contract can prevent that. When it happens:

1. A relayer, or anyone, calls `pause_if_impaired`. Guardians stop signing claims on both sides by themselves.
2. The relayer or monitor pauses the Voi bridge with the configured pauser key. If that key is not configured, the pauser must pause the Voi bridge immediately.
3. Contact Circle. Arrange a contact and a documented compliance process before launch.
4. After an unfreeze, or once missing USDC has been sent back to the vault address, unpause both sides. Vault `execute_unpause` fails while the vault is still frozen or under-backed.

While the vault is short, no release succeeds, so early redeemers cannot take what is left at others' expense. How a permanent loss is shared is a decision for the operator to publish before launch. These contracts do not implement a haircut.

If only a recipient is frozen, their burn becomes refundable in bUSDC after the deadline.

## Transfer deadlines

A transfer can be claimed for `transfer_ttl` seconds after the lock or burn, then only refunded. Seven days is a reasonable start: long enough for a pause, a planned rotation, or an epoch-cap backlog. Deadlines use block timestamps. If a chain halts, its clock lags until it catches up, which can delay a refund but cannot make one unsafe.
