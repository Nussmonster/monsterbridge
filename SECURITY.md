# Security model

## What the contracts enforce

The vault and the Voi bridge are immutable after deployment: the ARC-4 router rejects update and delete, and clear-state returns failure. Each contract checks `Global.genesis_hash` against the genesis stored at creation. `create` rejects identical local and peer genesis hashes and bounds `timelock_rounds` and `epoch_length` to `1_000_000`.

A transfer attestation is the SHA-512/256 digest of this fixed-width payload:

```
"VOIUSDCBR1" || 0x01 || MSG_TRANSFER || guardian_epoch || src_genesis || dst_genesis || src_app || dst_app || nonce || asset_id || recipient || amount || expiry_round
```

`MSG_TRANSFER` is the 8-byte integer `1`. Integers are 8-byte big-endian. Addresses and genesis hashes are 32 bytes. The payload is 171 bytes. Guardians sign the 32-byte digest, not a partial field list and not a separately encoded proof. `guardian_epoch` is the destination contract epoch and increments on every successful `execute_rotation`.

Admin attestations use:

```
"VOIUSDCBR1" || 0x01 || action || genesis || app_id || guardian_epoch || extra
```

- `MSG_UNPAUSE` extra is `unpause_ready_round`.
- `MSG_ROTATE` extra is `rotation_nonce || expiry_round || new_guardian_keys || new_threshold`.
- `MSG_CANCEL_ROTATE` extra is `rotation_nonce || pending_ready_round || sha512_256(pending_guardians)`.
- `MSG_GUARDIAN_PROPOSE_UNPAUSE` extra is empty.
- `MSG_SET_PAUSER` extra is the new pauser address bytes.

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

- Vault: USDC balance `>= total_locked`. Direct USDC donations increase the surplus and do not halt lock or release.
- Voi bridge: circulating bUSDC `<= total_minted`. Direct bUSDC donations reduce circulating supply and do not halt mint or burn.

`lock` and `burn` reject amounts above `per_tx_cap`, matching `mint` and `release`, so a user cannot trap funds in a deposit the destination cannot honor.

Rotation, cancel, unpause, and pauser recovery require `bootstrapped == 1`. `bootstrap` requires `pending_ready_round == 0`. A pre-bootstrap caller cannot arm a zero-signature rotation.

## What the contracts do not enforce

- **Guardian honesty and availability.** The contracts cannot observe the source chain. A colluding majority can sign a lock or burn that never happened. An offline majority can halt mints, releases, unpause, and rotation.
- **Guardian key custody.** Key generation, hardware storage, rotation ceremonies, and compromise response are operational controls.
- **Relayer liveness.** Anyone can submit a valid attestation, but someone must submit it before expiry. After rotation, relayers must obtain fresh signatures for the new `guardian_epoch`.
- **Native USDC issuer controls.** Circle USDC on Algorand retains its own freeze and clawback authorities. This bridge cannot disable those authorities on ASA `31566704`. If Circle freezes the vault or a recipient, `release` inner transfers fail. The contracts reject clawback-style `asset_sender` deposits as defense in depth.
- **Fiat ramps and exchange custody.** Bank transfers, card processors, and exchange withdrawal systems are outside AVM.
- **Cross-chain atomicity.** A lock can remain unmatched if guardians never attest it. Recovery of unmatched locks is an operational process, not an automatic refund path in these contracts.
- **Independent audit.** Passing the local test suite is not a formal audit and is not authorization for mainnet funds. A third-party human audit is required before mainnet.

## Operational controls

- `pause` is callable by the configured pauser and takes effect immediately. Production deployments should use a multisig pauser.
- Unpause requires a proposal, a timelock, and a guardian supermajority of `ceil(2n/3)` or the mint/release threshold, whichever is larger.
- If the pauser is lost or refuses to propose, a guardian supermajority can call `guardian_propose_unpause`. A later pauser proposal cannot push back an already armed unpause timelock.
- A guardian quorum can call `set_pauser` to replace a lost or hostile pauser.
- Guardian rotation is propose, wait `timelock_rounds`, then execute. The current guardian set can cancel a pending rotation. Propose requires caller-paid box MBR for the pending guardian set. Execute charges only a positive MBR delta.
- Outbound and inbound amounts are limited by `per_tx_cap`. Mint and release are also limited by a rolling `epoch_cap`.
- Readonly getters expose `per_tx_cap`, `epoch_cap`, `threshold`, `guardian_count`, `bootstrapped`, `rotation_nonce`, and `guardian_epoch`.

## Replay and AVM checks covered by tests

The pytest suite runs compiled TEAL on `algod` and checks:

- end-to-end lock → attest → mint and burn → attest → release
- replay of a consumed mint or release, including a replay with a different note
- duplicate guardian index
- wrong genesis hash, wrong app id, expired round, tampered recipient, tampered amount, and below-threshold signatures
- `rekey_to`, `close_remainder_to`, `asset_close_to`, `asset_sender`, wrong group size, and zero amount
- per-transaction cap on lock, burn, mint, and release; epoch cap; pause; timelocked unpause; timelocked rotation with cancel; and locked-versus-minted accounting
- direct 1-unit bUSDC and USDC donations that must not brick the bridge
- pre-bootstrap zero-signature rotation rejection
- cancelled and historical rotation replay rejection
- same-round cancel replay rejection
- guardian unpause and pauser rotation when the pauser is hostile
- in-flight attestation invalidation after guardian epoch rotation
- identical-genesis and extreme timelock/epoch rejection at create
- receiver-not-opted-in mint failure

## Deployment caution

Use distinct production guardian keys, confirm both genesis hashes from trusted nodes, and keep the pauser key separate from guardian keys. Prefer a multisig pauser. Set caps low until the guardian process has been exercised on test networks. After rotation, coordinate a relayer cutover so in-flight transfers are re-signed for the new epoch. Do not treat the bridged Voi ASA as native Circle USDC. Complete an independent human audit before any mainnet funds are deposited.
