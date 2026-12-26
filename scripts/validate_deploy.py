#!/usr/bin/env python3
"""Production deployment checks that complement on-chain create() asserts."""

from __future__ import annotations

import argparse
import sys

from algosdk.encoding import is_valid_address

MAX_TIMELOCK_ROUNDS = 1_000_000
MAX_EPOCH_LENGTH = 1_000_000
MIN_TRANSFER_TTL = 3_600
MAX_TRANSFER_TTL = 30 * 24 * 3_600
# Not enforced on chain: about a day at 2.8 s per round, so people can react.
MIN_PRODUCTION_TIMELOCK = 30_000
HOURLY_CAP = 10_000_000
HOUR_SECONDS = 3_600
ZERO_ADDRESS = "A" * 52 + "Y5HFKQ"


def _genesis(value: str) -> bytes:
    raw = bytes.fromhex(value) if all(c in "0123456789abcdefABCDEF" for c in value) and len(value) == 64 else None
    if raw is None:
        import base64

        raw = base64.b64decode(value)
    if len(raw) != 32:
        raise argparse.ArgumentTypeError("genesis hash must decode to 32 bytes")
    return raw


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate production bridge deployment parameters")
    parser.add_argument("--local-genesis", required=True, type=_genesis)
    parser.add_argument("--peer-genesis", required=True, type=_genesis)
    parser.add_argument("--timelock-rounds", required=True, type=int)
    parser.add_argument("--epoch-length", required=True, type=int)
    parser.add_argument("--per-tx-cap", required=True, type=int)
    parser.add_argument("--epoch-cap", required=True, type=int)
    parser.add_argument("--transfer-ttl", required=True, type=int, help="seconds")
    parser.add_argument("--pauser", required=True)
    parser.add_argument("--recovery", required=True, help="the zero address disables recovery rotation")
    args = parser.parse_args()

    errors: list[str] = []
    if args.local_genesis == args.peer_genesis:
        errors.append("local and peer genesis hashes must differ")
    if args.timelock_rounds <= 0 or args.timelock_rounds > MAX_TIMELOCK_ROUNDS:
        errors.append("timelock_rounds out of bounds")
    if args.epoch_length <= 0 or args.epoch_length > MAX_EPOCH_LENGTH:
        errors.append("epoch_length out of bounds")
    if args.epoch_length != HOUR_SECONDS:
        errors.append("epoch_length must be 3600 seconds")
    if args.per_tx_cap <= 0:
        errors.append("per_tx_cap must be positive")
    if args.per_tx_cap != HOURLY_CAP:
        errors.append("per_tx_cap must be 10000000 micro-USDC")
    if args.epoch_cap < args.per_tx_cap:
        errors.append("epoch_cap must cover per_tx_cap")
    if args.epoch_cap != HOURLY_CAP:
        errors.append("epoch_cap must be 10000000 micro-USDC")
    if args.timelock_rounds < MIN_PRODUCTION_TIMELOCK:
        errors.append(f"timelock_rounds below the production minimum of {MIN_PRODUCTION_TIMELOCK}")
    if not MIN_TRANSFER_TTL <= args.transfer_ttl <= MAX_TRANSFER_TTL:
        errors.append("transfer_ttl out of bounds")
    for name in ("pauser", "recovery"):
        if not is_valid_address(getattr(args, name)):
            errors.append(f"{name} is not a valid address")
    if args.pauser == ZERO_ADDRESS:
        errors.append("pauser cannot be the zero address")
    if args.pauser == args.recovery:
        errors.append("pauser and recovery must differ")
    if errors:
        for item in errors:
            print(item, file=sys.stderr)
        return 1
    print("deployment parameters accepted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
