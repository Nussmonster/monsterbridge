# AVM USDC bridge: Algorand ↔ Voi

Two Algorand Virtual Machine smart contracts that lock native USDC on Algorand and mint a 6-decimal bridged ASA on Voi, then reverse the flow on burn. Contract source is Algorand Python compiled by PuyaPy to TEAL. There is no EVM or Solidity code in this repository.

This is unaudited reference software. Do not deploy it to mainnet until an independent audit, guardian ceremony, and operational review are complete.

## Architecture

| Contract | Chain | Role |
| --- | --- | --- |
| `AlgorandUsdcVault` | Algorand | Locks USDC ASA `31566704` on mainnet (`10458941` on testnet, or a local test ASA). Tracks `total_locked` and a monotonic `outbound_nonce`. Releases USDC only after an M-of-N guardian attestation of a Voi burn. |
| `VoiUsdcBridge` | Voi | Creates a bridged USDC ASA with 6 decimals. After creation, manager, freeze, and clawback are set to the zero address. Tracks `total_minted` and a monotonic `outbound_nonce`. Mints on an attested Algorand lock and burns tokens back to the application reserve on off-ramp. |

On-ramp:

1. User locks USDC in the Algorand vault.
2. Guardians observe the lock and sign the canonical transfer digest.
3. Anyone may submit the M-of-N attestation to the Voi bridge, which mints bridged USDC to the signed recipient.

Off-ramp:

1. User burns bridged USDC back to the Voi application reserve.
2. Guardians sign the canonical transfer digest.
3. Anyone may submit the attestation to the Algorand vault, which releases native USDC.

Both directions bind the Algorand USDC asset id in the signed payload.

## Security properties enforced on chain

- Fixed-width canonical payload hashed with SHA-512/256. The payload binds protocol tag and version, source and destination genesis hashes, source and destination app ids, nonce, asset id, recipient, amount, and expiry round.
- The replay nullifier is that digest, stored in box storage and created before any asset transfer. A second box records the source app id and nonce. Changing an unsigned field such as a transaction note cannot create a new claim. This is the class of bug exploited against the Aramid bridge in November 2026, where signatures did not cover the proof bytes used as the duplicate-claim key.
- Guardian signatures are verified with `ed25519verify_bare`. Indices must be strictly ascending, so the same guardian cannot be counted twice. Threshold must be a strict majority of a 3-to-7 guardian set.
- Payments and asset transfers reject `rekey_to`, `close_remainder_to`, and `asset_close_to` when those fields exist on the transaction type. Application calls reject the same fields.
- `UpdateApplication` and `DeleteApplication` are not allowed. Clear-state rejects.
- Lock, mint, burn, and release require an exact atomic group.
- Claim and rotation box minimum balance is paid by the caller.
- `total_locked` cannot exceed the vault USDC balance. Bridged circulating supply must equal `total_minted`.
- Per-transaction cap, rolling epoch cap, pauser emergency stop, timelocked supermajority unpause, and timelocked guardian rotation with cancel.

## Trust boundaries

Smart contracts cannot see the other chain. A mint or release is only as correct as the guardian quorum that signed it. Guardians can halt progress by going offline, and a colluding majority can authorize an unbacked mint or release. Guardian private keys, relayer liveness, Circle freeze or clawback authority over native Algorand USDC, fiat on-ramps, and a third-party audit are outside contract scope. See [SECURITY.md](SECURITY.md).

## Build

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python scripts/compile.py
python scripts/verify_build.py
```

Compiler target is AVM/TEAL version 11 so the programs remain executable on current Algorand and Voi nodes. Voi mainnet currently reports go-algorand 5.1.x and genesis hash `r20fSQI8gWe/kFZziNonSPCXLwcQmH/nxROvnnueWOk=`. Confirm the live genesis hash from a trusted node before deployment.

## Test

Tests execute the compiled programs on a real `algod` private network. They do not mock signature verification or box storage.

```bash
# Example private network. ALGORAND_DATA must point at the node data directory.
goal network create -n bridgepriv -r /tmp/bridgepriv --devMode -s
export ALGORAND_DATA=/tmp/bridgepriv/Node
export GOAL_BIN="$(command -v goal)"
pytest tests -ra
```

The suite covers end-to-end on-ramp and off-ramp, replay rejection, duplicate guardian indices, wrong genesis or app id, expiry, tampered recipient or amount, below-threshold signatures, rekey and close fields, group size, zero amount, rate limits, pause and unpause, guardian rotation, and supply accounting.

## Deployment outline

1. Compile and compare artifacts with `scripts/verify_build.py`.
2. Create the vault on Algorand with the USDC asset id, both genesis hashes, pauser, caps, and timelock.
3. Fund the vault application address, then bootstrap it with guardian public keys, threshold, and a caller payment for opt-in and box MBR.
4. Create the Voi bridge with the Algorand USDC asset id and the swapped genesis hashes.
5. Fund the Voi application address, then bootstrap it. Record the created bridged ASA id. Confirm freeze, clawback, and manager are the zero address.
6. Call `set_peer_app` once on each contract with the other chain's app id.
7. Users must opt in to the asset they will receive before a mint or release.

Off-chain signing helpers live in `bridge_lib/attestation.py` and use the same byte layout as `smart_contracts/common.py`.
