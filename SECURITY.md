# Security model

## What the contracts enforce

The vault and the Voi bridge are immutable after deployment: the ARC-4 router rejects update and delete, and clear-state returns failure. Each contract checks `Global.genesis_hash` against the genesis stored at creation. `create` rejects identical local and peer genesis hashes and bounds `timelock_rounds` and `epoch_length` to `1_000_000` and `transfer_ttl` to between one hour and 30 days.

A transfer attestation is the SHA-512/256 digest of this fixed-width payload:

```
"VOIUSDCBR1" || 0x01 || MSG_TRANSFER || guardian_epoch || src_genesis || dst_genesis || src_app || dst_app || nonce || asset_id || recipient || amount || deadline
```

`MSG_TRANSFER` is the 8-byte integer `1`. Integers are 8-byte big-endian. Addresses and genesis hashes are 32 bytes. The payload is 171 bytes. Guardians sign the 32-byte digest, not a partial field list and not a separately encoded proof. `guardian_epoch` is the destination contract epoch and increments on every successful `execute_rotation`.

Admin attestations use:

```
"VOIUSDCBR1" || 0x01 || action || genesis || app_id || guardian_epoch || extra
```

- `MSG_UNPAUSE` extra is `unpause_ready_round`.
- `MSG_ROTATE` extra is `rotation_nonce || expiry_round || new_guardian_keys || new_threshold`.
- `MSG_CANCEL_ROTATE` extra is `rotation_nonce || pending_ready_round || sha512_256(pending_guardians)`.
- `MSG_GUARDIAN_PROPOSE_UNPAUSE` extra is `admin_nonce`, which increments on each use.
- `MSG_SET_PAUSER` and `MSG_SET_RECOVERY` extra is `admin_nonce || address`. `admin_nonce` increments on each use, so an old approval cannot be replayed.
- `MSG_REFUND` extra is `nonce || transfer_record || refund_to`. `refund_to` is the payout address after the contract maps the zero address to the original sender.
- `MSG_CLEANUP_TRANSFER` extra is `nonce || transfer_record`. Guardians sign this only after they see the destination nonce consumed.
- `MSG_ACCEPT_GUARDIANS` extra is `rotation_nonce || guardian_keys || threshold`, using the epoch and nonce that will be in force once the set is installed.

`rotation_nonce` increments on both `execute_rotation` and `cancel_rotation`, so cancelled or historical rotation signatures cannot be replayed.

Before releasing or minting, the destination contract:

1. Recomputes the digest from on-chain configuration and the caller-supplied fields.
2. Verifies at least `threshold` Ed25519 signatures against the registered guardian keys.
3. Requires strictly ascending guardian indices.
4. Rejects a zero threshold or an uninitialized guardian set.
5. Rejects the call if the digest box or the `(src_app, nonce)` box already exists.
6. Creates those boxes, then moves the asset.

Because the nullifier is the signed digest, a submitter cannot keep a valid signature set and change an unsigned encoding to obtain a fresh claim key. That separation is what made the November 2026 Aramid Base bridge replay possible: validator signatures covered transfer fields, while the duplicate-claim guard keyed on an unsigned proof encoding.

Solvency invariants:

- Vault: USDC balance `>= total_locked + ops_reserve_balance + voi_liquidity_surplus`. Direct USDC donations increase the surplus and do not halt lock or release. Fee balances are segregated from user principal.
- Voi bridge: circulating bUSDC `<= total_minted`. Direct bUSDC donations reduce circulating supply and do not halt mint or burn.

`lock` and `burn` reject amounts above `per_tx_cap`, matching `mint` and `release`, so a user cannot trap funds in a deposit the destination cannot honor.

### Refunds

`lock` and `burn` store `sender || recipient || amount || deadline`. The deadline is `latest_timestamp + transfer_ttl` and is part of the signed transfer. The destination rejects a claim once its own clock passes the deadline. A guardian signs a refund only after it sees the destination clock past the deadline and the nonce unconsumed, in that order, so a transfer cannot be both claimed and refunded by honest guardians. `refund` deletes the record, pays the original sender by default, and counts toward a refund-only hourly cap that is independent of mint and release outflow.

`refund` stays available while the bridge is paused, so an incident pause cannot trap an expired transfer. It still requires bootstrap, a guardian quorum, and an unflagged payout wallet. On the vault it also re-checks backing after the payout.

If the original sender cannot receive the ASA, for example because it opted out, the quorum may attest a fallback `refund_to` address. Passing the zero address or the sender keeps the payout on the original sender. The fallback must itself be opted in and unflagged. Guardians should require an off-chain request from the sender, or other evidence that the fallback belongs to that user, before they sign a non-default `refund_to`. The transfer-box MBR still returns to the original sender.

A successful claim leaves the source `T` box in place. `cleanup_claimed_transfer` lets a guardian quorum delete that box after the destination nonce is consumed and returns the 38,100 micro-unit MBR to the original sender. The cleanup digest is domain-separated from refunds, and deleting the box is the replay guard.

A refund without guardians is deliberately not offered. The source chain cannot see whether a transfer was claimed, so a timeout alone would let a user keep the minted tokens and take the deposit back. If the quorum itself is lost, the recovery account installs a new one, which can then sign refunds.

Mint and release share one rolling leaky-bucket rate limit. Refunds use a second bucket with the same `$10.00` (`10_000_000` micro-USDC) cap and `3600` second `epoch_length`, so a wave of refunds cannot starve normal withdrawals. Production caps are `$10.00` and `epoch_length` is `3600` seconds. Each bucket keeps two `uint64` slots: last accounted timestamp and used capacity (`epoch_start` / `epoch_outflow` for mint and release, `refund_epoch_start` / `refund_epoch_outflow` for refunds). On each of those calls the contract reads `Global.latest_timestamp` and, when `0 < elapsed < epoch_length`, refills `floor(elapsed * epoch_cap / epoch_length)` using `mulw` and `divmodw`. That wide multiply/divide keeps `elapsed * epoch_cap` from overflowing `uint64` even when `epoch_cap` is large. If used capacity is zero, or elapsed seconds are at least `epoch_length`, the bucket resets and the new amount must still be `<= epoch_cap`. Floor rounding is conservative: when a positive refill is applied, last accounted timestamp advances to the current timestamp and the unused fractional remainder is discarded. When the floored refill is zero, last accounted timestamp is left unchanged so a burst of same-second calls cannot stall refill forever. Each limiter keeps its own outflow at or below `epoch_cap` in every window of `epoch_length` seconds. Each wallet has the same hourly bucket in box storage, so one wallet cannot exceed `$10` even if the global bucket still has room.

AVM transaction reverts roll back every on-chain write, so a rejected `>$10` attempt cannot flag the wallet in contract state. Guardians and relayers therefore keep a persistent rolling 1-hour attempt tracker and refuse to sign or relay for a wallet whose attempted total exceeds `$10` in any 3,600-second window, including pre-flight rejects and on-chain reverts. A guardian quorum can also call `flag_wallet` / `unflag_wallet` with the same `admin_nonce` pattern as other admin actions. Flagged wallets cannot lock, mint, burn, release, or refund.

Rotation, cancel, unpause, and pauser recovery require `bootstrapped == 1`. `bootstrap` requires `pending_ready_round == 0`. A pre-bootstrap caller cannot arm a zero-signature rotation.

## What the contracts do not enforce

- **Guardian honesty and availability.** The contracts cannot observe the source chain. A colluding majority can sign a lock or burn that never happened. An offline majority can halt mints, releases, unpause, and rotation.
- **Guardian key custody.** Key generation, hardware storage, rotation ceremonies, and compromise response are operational controls. The contracts check that each key can sign when it is installed, not how it is stored.
- **Recovery account honesty.** If the guardian quorum is lost or inattentive for the whole recovery delay, the recovery account can install any guardian set. Use a multisig, or the zero address to disable it.
- **Relayer liveness.** Someone must submit an attestation before the deadline. After it, the transfer can only be refunded.
- **Native USDC issuer controls.** Circle USDC on Algorand retains its own freeze and clawback authorities. This bridge cannot disable those authorities on ASA `31566704`. If Circle freezes the vault or a recipient, `release` inner transfers fail. Anyone can then pause the vault, and stranded burns become refundable in bUSDC. A clawback halts every release until the vault is recapitalized. The contracts reject clawback-style `asset_sender` deposits as defense in depth.
- **Fiat ramps and exchange custody.** Bank transfers, card processors, and exchange withdrawal systems are outside AVM.
- **Cross-chain atomicity.** A lock can remain unmatched until its deadline. Refunding it then needs a guardian quorum. With no quorum and recovery disabled, it stays locked.
- **Independent audit.** Passing the local test suite is not a formal audit and is not authorization for mainnet funds. A third-party human audit is required before mainnet.

## Operational controls

- `pause` is callable by the configured pauser and takes effect immediately. Production deployments should use a multisig pauser.
- Unpause requires a proposal, a timelock, and a guardian supermajority of `ceil(2n/3)` or the mint/release threshold, whichever is larger. Vault `execute_unpause` also requires that the vault is not frozen and that USDC balance is at least `total_locked`.
- `propose_rotation` rejects an `expiry_round` more than `MAX_PROPOSAL_LIFETIME_ROUNDS` (30,000) ahead of the current round, so a signed proposal cannot linger indefinitely.
- If the pauser is lost or refuses to propose, a guardian supermajority can call `guardian_propose_unpause`. A later pauser proposal cannot push back an already armed unpause timelock.
- A guardian quorum can call `set_pauser` to replace a lost or hostile pauser.
- Guardian rotation is propose, wait `timelock_rounds`, then execute. The current guardian set can cancel a pending rotation. Propose requires caller-paid box MBR for the pending guardian set. Execute charges only a positive MBR delta.
- Outbound and inbound amounts are limited by `per_tx_cap` of `$10`. Mint and release share a rolling leaky-bucket `epoch_cap` of `$10` per hour. Refunds have a separate `$10` hourly bucket with the same linear refill and 128-bit math. Each wallet has a matching `$10` hourly cap.
- Guardians and relayers flag any wallet that attempts more than `$10` in a rolling hour and refuse further signatures or relays until the flag is cleared. A guardian quorum can record the same flag on chain.
- Readonly getters expose `per_tx_cap`, `epoch_cap`, `wallet_hourly_cap`, `epoch_length`, `is_wallet_flagged`, `threshold`, `guardian_count`, `bootstrapped`, `rotation_nonce`, and `guardian_epoch`.

## Replay and AVM checks covered by tests

The pytest suite runs compiled TEAL on `algod` and checks:

- end-to-end lock → attest → mint and burn → attest → release
- replay of a consumed mint or release, including a replay with a different note
- duplicate guardian index
- wrong genesis hash, wrong app id, expired round, tampered recipient, tampered amount, and below-threshold signatures
- `rekey_to`, `close_remainder_to`, `asset_close_to`, `asset_sender`, wrong group size, and zero amount
- per-transaction cap on lock, burn, mint, and release; `$10`/hour leaky-bucket epoch cap, including boundary-burst rejection, full refill after `epoch_length` seconds, and wide-math refill when `elapsed * epoch_cap` exceeds `2^64-1`; per-wallet hourly cap; on-chain flag/unflag; pause; timelocked unpause; timelocked rotation with cancel; and locked-versus-minted accounting
- direct 1-unit bUSDC and USDC donations that must not brick the bridge
- pre-bootstrap zero-signature rotation rejection
- cancelled and historical rotation replay rejection
- same-round cancel replay rejection
- guardian unpause and pauser rotation when the pauser is hostile
- in-flight attestation invalidation after guardian epoch rotation
- identical-genesis and extreme timelock/epoch rejection at create
- receiver-not-opted-in mint failure

`tests/test_operations.py` runs the guardian, relayer, monitor, and ceremony code against the same networks:

- a refund before the deadline, twice, or below quorum; a signed mint after the deadline; and a refund request for a claimed transfer
- a relayer finishing transfers across a rotation, and with unreachable, impostor, or tampering guardians
- issuer freeze of the vault and of a recipient, clawback, and recapitalization
- rotation without every new key, recovery from a lost quorum, cancelled and disabled recovery, and pauser approval replay
- a guardian set held in PKCS#11 tokens

## Deployment caution

Use distinct production guardian keys, confirm both genesis hashes from trusted nodes, and keep the pauser key separate from guardian keys. Prefer a multisig pauser. Set caps low until the guardian process has been exercised on test networks. Keep old guardian services running until both chains have rotated. Do not treat the bridged Voi ASA as native Circle USDC. Complete an independent human audit before any mainnet funds are deposited.
