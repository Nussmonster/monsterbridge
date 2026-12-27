# AVM USDC bridge: Algorand ↔ Voi

Two Algorand Virtual Machine smart contracts that lock native USDC on Algorand and mint a 6-decimal bridged ASA on Voi, then reverse the flow on burn. Contract source is Algorand Python compiled by PuyaPy to TEAL. There is no EVM or Solidity code in this repository.

This is unaudited reference software. Do not deploy it to mainnet until an independent human audit, guardian ceremony, and operational review are complete.

## Architecture

| Contract | Chain | Role |
| --- | --- | --- |
| `AlgorandUsdcVault` | Algorand | Locks USDC ASA `31566704` on mainnet (`10458941` on testnet, or a local test ASA). Tracks `total_locked` and a monotonic `outbound_nonce`. Releases USDC only after an M-of-N guardian attestation of a Voi burn. |
| `VoiUsdcBridge` | Voi | Creates a bridged USDC ASA with 6 decimals. After creation, manager, freeze, and clawback are set to the zero address. Tracks `total_minted` and a monotonic `outbound_nonce`. Mints on an attested Algorand lock and burns tokens back to the application reserve on off-ramp. |

On-ramp:

1. User locks USDC in the Algorand vault. The lock amount must be at most `per_tx_cap`. A bridge fee is withheld; only the net amount is recorded and later minted.
2. Guardians observe the lock and sign the canonical transfer digest for the destination `guardian_epoch`.
3. Anyone may submit the M-of-N attestation to the Voi bridge, which mints bridged USDC to the signed recipient.

Off-ramp:

1. User burns bridged USDC back to the Voi application reserve. The burn amount must be at most `per_tx_cap`. A bridge fee is withheld; only the net amount is recorded and later released.
2. Guardians sign the canonical transfer digest for the destination `guardian_epoch`.
3. Anyone may submit the attestation to the Algorand vault, which releases native USDC.

Refund, in either direction: each lock or burn stores a transfer record with a deadline. The destination rejects the transfer after that deadline. If it was never claimed, a guardian quorum attests that fact and anyone may return the funds with `refund`. The payout is the stored **net** principal; the bridge fee stays in the fee reserve so expired transfers cannot grief guardians or relayers for free. The payout defaults to the original sender. A quorum-attested fallback address is allowed when the sender cannot receive the ASA. Refunds remain available while the bridge is paused. After a successful claim, `cleanup_claimed_transfer` returns the transfer-box MBR to the original sender.

## Bridge fees, operating reserve, and Voi liquidity

Each `lock` and `burn` charges:

```
fee = max(ceil(gross_amount * fee_bps / 10_000), min_fee)
```

Defaults are `fee_bps = 25` (0.25%) and `min_fee = 100_000` ($0.10). Transfers with `gross_amount <= fee` are rejected. Hard protocol ceilings, which a guardian quorum cannot raise, are `MAX_FEE_BPS = 100` (1.00%) and `MAX_MIN_FEE = 1_000_000` ($1.00). Percentage math uses AVM `mulw`/`divmodw`.

Only `net_amount = gross_amount - fee` is stored in the `T || nonce` box and added to `total_locked` (or released on Algorand after a Voi burn). Circulating bUSDC stays 1:1 with locked principal. Rate limits on `lock` and `burn` apply to the gross amount the user spends; mint, release, and refund apply to the stored net amount.

Fees accrue first to `ops_reserve_balance` up to `ops_reserve_cap`, covering relayer and guardian operating costs. Every fee micro-unit after the reserve is full, including a partial overflow from a single fee, goes to `voi_liquidity_surplus`. A guardian quorum calls `set_fee_config` to update the rate, floor, cap, `ops_treasury`, and `voi_liquidity_treasury`. `withdraw_ops_reserve` pays up to the reserve balance to `ops_treasury`. Anyone may call `sweep_voi_liquidity` to send 100% of the surplus to `voi_liquidity_treasury` once that address is configured, so leftover fees cannot be trapped.

Vault solvency is `USDC balance >= total_locked + ops_reserve_balance + voi_liquidity_surplus`. Fee balances are never commingled with user principal.

Both directions bind the Algorand USDC asset id in the signed payload.

## Security properties enforced on chain

- Fixed-width canonical payload hashed with SHA-512/256. The payload binds protocol tag and version, `MSG_TRANSFER`, destination `guardian_epoch`, source and destination genesis hashes, source and destination app ids, nonce, asset id, recipient, amount, and the deadline fixed when the transfer was made.
- The replay nullifier is that digest, stored in box storage and created before any asset transfer. A second box records the source app id and nonce. Changing an unsigned field such as a transaction note cannot create a new claim. This is the class of bug exploited against the Aramid bridge in November 2026, where signatures did not cover the proof bytes used as the duplicate-claim key.
- Guardian signatures are verified with `ed25519verify_bare`. Indices must be strictly ascending, so the same guardian cannot be counted twice. Threshold must be a strict majority of a 3-to-7 guardian set. `verify_m_of_n` rejects a zero threshold or an uninitialized guardian set.
- Payments and asset transfers reject `rekey_to`, `close_remainder_to`, `asset_close_to`, and `asset_sender` when those fields exist on the transaction type. Application calls reject rekey and close fields.
- `UpdateApplication` and `DeleteApplication` are not allowed. Clear-state rejects.
- Lock, mint, burn, release, bootstrap, rotation propose, and rotation execute require an exact atomic group.
- Transfer, claim, and rotation box minimum balance is paid by the caller. A refund returns the transfer box balance. Bootstrap MBR includes the application base minimum balance.
- Vault solvency is `USDC balance >= total_locked + ops_reserve_balance + voi_liquidity_surplus`. Bridged solvency is `circulating bUSDC <= total_minted`. Unsolicited ASA donations cannot brick mint, burn, lock, or release.
- Caps are `$10.00` USDC (`10_000_000` micro-units) per transaction, `$10.00` globally per hour, and `$10.00` per wallet per hour. `epoch_length` is `3600` seconds. Mint and release share one rolling leaky-bucket limiter keyed on `Global.latest_timestamp`. Refunds use a separate bucket with the same cap, so refund traffic cannot starve withdrawals. Used capacity refills linearly as `floor(elapsed_seconds * epoch_cap / epoch_length)`, computed with AVM 128-bit `mulw`/`divmodw` so large caps cannot overflow `uint64`. Each wallet also has a box-stored hourly bucket. A full `$10` spend cannot be repeated until capacity has actually refilled; after at least one hour the bucket is empty again.
- A wallet that attempts more than `$10` in any rolling hour is flagged. Because AVM reverts roll back on-chain writes, guardians and relayers keep a persistent SQLite attempt tracker and refuse to sign or relay for a flagged wallet. A guardian quorum can also write the wallet into the on-chain `flagged_wallets` registry with `flag_wallet`; `is_wallet_flagged` is a readonly getter, and flagged wallets cannot lock, mint, burn, release, or refund until `unflag_wallet`.
- Rotation, unpause, and pauser recovery require `bootstrapped == 1`. `MSG_ROTATE` binds `rotation_nonce` and `expiry_round`. Cancel and execute both advance `rotation_nonce`. `MSG_CANCEL_ROTATE` binds `rotation_nonce`, `pending_ready_round`, and `sha512_256(pending_guardians)`.
- Guardian rotation increments `guardian_epoch`, which is bound into transfer and admin digests so in-flight attestations from a retired set cannot be replayed.
- The pauser can pause immediately. Unpause requires a proposal, a timelock, and a guardian supermajority. If the pauser is lost or hostile, a guardian supermajority can propose unpause, and a guardian quorum can rotate the pauser.
- `bootstrap` and `execute_rotation` require a signature from every guardian being installed, so a mistyped or lost key cannot take a seat.
- An optional recovery account can propose replacing a lost guardian set after seven timelocks. A live quorum can cancel the proposal or disable the account.
- Anyone can pause the vault with `pause_if_impaired` while its USDC is frozen or less than `total_locked + ops_reserve_balance + voi_liquidity_surplus`.
- `create` requires distinct local and peer genesis hashes and bounds `timelock_rounds`, `epoch_length`, and `transfer_ttl`.
- Readonly getters expose caps, threshold, guardian count, bootstrap state, rotation nonce, and guardian epoch.

## Trust boundaries

Smart contracts cannot see the other chain. A mint or release is only as correct as the guardian quorum that signed it. Guardians can halt progress by going offline, and a colluding majority can authorize an unbacked mint or release. Guardian private keys, relayer liveness, Circle freeze or clawback authority over native Algorand USDC, fiat on-ramps, and a third-party human audit are outside contract scope. See [SECURITY.md](SECURITY.md) for the limits and [docs/OPERATIONS.md](docs/OPERATIONS.md) for the guardian service, relayer, monitor, and runbooks.

## Build

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python scripts/compile.py
python scripts/verify_build.py
```

Compiler target is AVM/TEAL version 11 so the programs remain executable on current Algorand and Voi nodes. Voi mainnet currently reports go-algorand 5.1.x and genesis hash `r20fSQI8gWe/kFZziNonSPCXLwcQmH/nxROvnnueWOk=`. Confirm the live genesis hash from a trusted node before deployment.

`scripts/verify_build.py` hashes the committed `artifacts/` directory against a clean temporary compile. It does not overwrite committed artifacts first.

## Test

Tests execute the compiled programs on real `algod` private networks. They do not mock signature verification or box storage. Two networks are used so local and peer genesis hashes differ.

```bash
# Example private networks. ALGORAND_DATA and VOI_ALGORAND_DATA must point at node data directories.
./scripts/start_private_net.sh
export ALGORAND_DATA=/tmp/bridgepriv/Node
export VOI_ALGORAND_DATA=/tmp/voibridgepriv/Node
export GOAL_BIN="$(command -v goal)"
pytest tests -ra
```

The suite covers end-to-end on-ramp and off-ramp, replay rejection, duplicate guardian indices, wrong genesis or app id, expiry, tampered recipient or amount, below-threshold signatures, rekey and close fields, group size, zero amount, `$10`/hour leaky-bucket rate limits, per-wallet hourly caps, wallet flagging, pause and unpause, guardian rotation, supply accounting, bridge fees and Voi liquidity surplus routing, adversarial regressions for the remediated audit findings, and the operational cases in `tests/test_operations.py`. The HSM test needs SoftHSM and `requirements-guardian.txt`, and is skipped without them.

## Deployment outline

1. Compile and compare artifacts with `scripts/verify_build.py`.
2. Validate production parameters with `scripts/validate_deploy.py`, including distinct genesis hashes, bounded timelock, epoch and TTL values, and the pauser and recovery accounts.
3. Create the vault on Algorand with the USDC asset id, both genesis hashes, pauser, caps, timelock, transfer TTL, and recovery account.
4. Fund the vault application address, then bootstrap it with guardian public keys, threshold, every guardian's acceptance signature, and a caller payment for base MBR, opt-in, and box MBR.
5. Create the Voi bridge with the Algorand USDC asset id and the swapped genesis hashes.
6. Fund the Voi application address, then bootstrap it. Record the created bridged ASA id. Confirm freeze, clawback, and manager are the zero address.
7. Call `set_peer_app` once on each contract with the other chain's app id.
8. Users must opt in to the asset they will receive before a mint or release.
9. Start the guardian services, at least two relayers, and the monitor. Relayers fetch fresh signatures after a rotation by themselves.

Off-chain signing helpers live in `bridge_lib/attestation.py` and use the same byte layout as `smart_contracts/common.py`.

## Frontend

`frontend/` is an AVM-only React UI for lock, burn, mint, and release. It loads the committed ARC-56 specs from `artifacts/AlgorandUsdcVault.arc56.json` and `artifacts/VoiUsdcBridge.arc56.json` for ABI selectors, readonly getters, and named boxes. There is no EVM wallet stack.

The UI defaults to the live Mainnet deployment. Built-in IDs apply even when `.env.local` is absent; `VITE_*` variables and the Settings drawer can still override them.

| Network | App | ID |
| --- | --- | --- |
| Algorand Mainnet (`https://mainnet-api.algonode.cloud`) | `AlgorandUsdcVault` | `3824356928` |
| Algorand Mainnet | USDC ASA | `31566704` |
| Voi Mainnet (`https://mainnet-api.voi.nodely.dev`) | `VoiUsdcBridge` | `51453010` |
| Voi Mainnet | Bridged USDC (`bUSDC`) ASA | `51453042` |

```bash
cd frontend
cp .env.example .env.local
npm install
npm test
npm run build
npm run dev
```

Open the Vite URL. **Mainnet** is selected by default (Algorand Mainnet `algonode.cloud` + Voi Mainnet `voi.nodely.dev`) and shows an unaudited-contract banner. Connect Pera, Defly, Kibisis, or Lute. The status panel reads live ARC-56 getters from the configured App IDs; it does not show placeholder TVL or history.

**Testnet** uses Algorand Testnet + Voi Testnet. Paste testnet App IDs in **Settings** or set `VITE_TESTNET_VAULT_APP_ID` and `VITE_TESTNET_VOI_APP_ID`. **LocalNet** uses the custom algod URLs, tokens, and app IDs in Settings or `VITE_LOCALNET_*` variables.

Users must opt in to USDC on Algorand and bUSDC on Voi before receiving those assets. The destination recipient must also be opted in before Lock or Burn. Each lock or burn is a 3-transaction group: a 0.0602 ALGO/VOI MBR payment covering the transfer box and the sender wallet hourly bucket, the asset deposit, then `lock()` or `burn()`. The UI reads live `per_tx_cap`, `epoch_cap`, `wallet_hourly_cap`, timestamp-based `epoch_length`, `fee_bps`, `min_fee`, `ops_reserve_balance`, `ops_reserve_cap`, and `voi_liquidity_surplus` getters, and calls `is_wallet_flagged` for the connected wallet. The Bridge tab shows Gross, Bridge Fee, and Recipient Receives before Lock or Burn, and rejects amounts that do not exceed the fee. Flagged wallets cannot submit Lock, Burn, Claim, or Refund. Claim submission expects a guardian attestation JSON object with `src_chain`, `dst_chain`, `src_app_id`, `dst_app_id`, `guardian_epoch`, `nonce`, `asset_id`, `recipient`, `amount`, `deadline`, `guardian_indices`, and `signatures`. After a transfer deadline passes unclaimed, the Refund tab can submit `refund(uint64,address,byte[],byte[])` with a guardian refund attestation JSON containing `nonce`, optional `refund_to`, `guardian_indices`, and `signatures`. `refund_to` defaults to the original sender when omitted, zero, or equal to the sender. Refunds remain available while the bridge is paused.
