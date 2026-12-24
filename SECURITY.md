# Security model

## What the contracts enforce

The vault and the Voi bridge are immutable after deployment: the ARC-4 router rejects update and delete, and clear-state returns failure. Each contract checks `Global.genesis_hash` against the genesis stored at creation.

A transfer attestation is the SHA-512/256 digest of this fixed-width payload:

```
"VOIUSDCBR1" || 0x01 || src_genesis || dst_genesis || src_app || dst_app || nonce || asset_id || recipient || amount || expiry_round
```

Integers are 8-byte big-endian. Addresses and genesis hashes are 32 bytes. Guardians sign the 32-byte digest, not a partial field list and not a separately encoded proof.

Before releasing or minting, the destination contract:

1. Recomputes the digest from on-chain configuration and the caller-supplied fields.
2. Verifies at least `threshold` Ed25519 signatures against the registered guardian keys.
3. Requires strictly ascending guardian indices.
4. Rejects the call if the digest box or the `(src_app, nonce)` box already exists.
5. Creates those boxes, then moves the asset.

Because the nullifier is the signed digest, a submitter cannot keep a valid signature set and change an unsigned encoding to obtain a fresh claim key. That separation is what made the November 2026 Aramid Base bridge replay possible: validator signatures covered transfer fields, while the duplicate-claim guard keyed on an unsigned proof encoding.

## What the contracts do not enforce

- **Guardian honesty and availability.** The contracts cannot observe the source chain. A colluding majority can sign a lock or burn that never happened. An offline majority can halt mints, releases, unpause, and rotation.
- **Guardian key custody.** Key generation, hardware storage, rotation ceremonies, and compromise response are operational controls.
- **Relayer liveness.** Anyone can submit a valid attestation, but someone must submit it before expiry.
- **Native USDC issuer controls.** Circle USDC on Algorand retains its own freeze and clawback authorities. This bridge cannot disable those authorities on ASA `31566704`.
- **Fiat ramps and exchange custody.** Bank transfers, card processors, and exchange withdrawal systems are outside AVM.
- **Cross-chain atomicity.** A lock can remain unmatched if guardians never attest it. Recovery of unmatched locks is an operational process, not an automatic refund path in these contracts.
- **Independent audit.** Passing the local test suite is not a formal audit and is not authorization for mainnet funds.

## Operational controls

- `pause` is callable by the configured pauser and takes effect immediately.
- Unpause requires `propose_unpause`, a timelock, and a guardian supermajority of `ceil(2n/3)` or the mint/release threshold, whichever is larger.
- Guardian rotation is propose, wait `timelock_rounds`, then execute. The current guardian set can cancel a pending rotation.
- Outbound mint and release amounts are limited by `per_tx_cap` and a rolling `epoch_cap`.

## Replay and AVM checks covered by tests

The pytest suite runs compiled TEAL on `algod` and checks:

- end-to-end lock → attest → mint and burn → attest → release
- replay of a consumed mint or release, including a replay with a different note
- duplicate guardian index
- wrong genesis hash, wrong app id, expired round, tampered recipient, tampered amount, and below-threshold signatures
- `rekey_to`, `close_remainder_to`, `asset_close_to`, wrong group size, and zero amount
- per-transaction cap, epoch cap, pause, timelocked unpause, timelocked rotation with cancel, and locked-versus-minted accounting

## Deployment caution

Use distinct production guardian keys, confirm both genesis hashes from trusted nodes, and keep the pauser key separate from guardian keys. Set caps low until the guardian process has been exercised on test networks. Do not treat the bridged Voi ASA as native Circle USDC.
