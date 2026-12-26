#!/usr/bin/env python3
"""Operate the bridge: guardian service, relayer, monitor, and key ceremonies.

See docs/OPERATIONS.md for the config format and runbooks.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from algosdk import mnemonic  # noqa: E402
from algosdk.v2client.algod import AlgodClient  # noqa: E402

from bridge_lib import admin  # noqa: E402
from bridge_lib.chain import Bridge, Side  # noqa: E402
from bridge_lib.guardian import Guardian, make_server  # noqa: E402
from bridge_lib.monitor import check  # noqa: E402
from bridge_lib.relayer import Relayer, http_fetch  # noqa: E402
from bridge_lib.signers import load_signer  # noqa: E402
from bridge_lib.wallet_monitor import WalletMonitor  # noqa: E402


def load_monitor(config: dict) -> WalletMonitor:
    path = config.get("wallet_monitor_path", "wallet_monitor.sqlite")
    return WalletMonitor(path)


def load_side(config: dict, kind: str) -> Side:
    entry = config[kind]
    token = os.environ[entry["algod_token_env"]] if entry.get("algod_token_env") else ""
    return Side(kind, AlgodClient(token, entry["algod_url"]), int(entry["app_id"]))


def load_bridge(config: dict) -> Bridge:
    return Bridge(load_side(config, "vault"), load_side(config, "voi"))


def submitter_key(config: dict) -> str:
    return mnemonic.to_private_key(os.environ[config["submitter_mnemonic_env"]])


def pauser_key(config: dict) -> str | None:
    env_name = config.get("pauser_mnemonic_env")
    if not env_name:
        return None
    phrase = os.environ.get(env_name)
    if not phrase:
        return None
    return mnemonic.to_private_key(phrase)


def cmd_guardian(args: argparse.Namespace, config: dict) -> int:
    bridge = load_bridge(config)
    bridge.states()
    server = make_server(
        Guardian(bridge, load_signer(config["signer"]), load_monitor(config)), args.host, args.port
    )
    logging.info("guardian listening on %s:%d", args.host, args.port)
    server.serve_forever()
    return 0


def cmd_relay(args: argparse.Namespace, config: dict) -> int:
    bridge = load_bridge(config)
    bridge.states()
    relayer = Relayer(
        bridge,
        [http_fetch(url) for url in config["guardians"]],
        submitter_key(config),
        int(config.get("min_relay_amount", 0)),
        load_monitor(config),
        pauser_key(config),
    )
    while True:
        try:
            for (source, nonce), outcome in relayer.run_once().items():
                logging.info("%s transfer %d: %s", source, nonce, outcome)
        except Exception:
            logging.exception("relay pass failed")
            if args.once:
                return 1
        if args.once:
            return 0
        time.sleep(args.interval)


def cmd_monitor(args: argparse.Namespace, config: dict) -> int:
    try:
        alerts = check(
            load_bridge(config),
            [http_fetch(u) for u in config["guardians"]],
            args.max_age,
            load_monitor(config),
            pauser_key(config),
        )
        found = [vars(alert) for alert in alerts]
    except Exception as exc:  # noqa: BLE001
        # A monitor that cannot see the bridge must not look healthy.
        found = [{"severity": "critical", "code": "monitor-failed", "message": repr(exc)}]
    print(json.dumps(found, indent=2))
    if any(alert["severity"] == "critical" for alert in found):
        return 2
    return 1 if found else 0


def cmd_fees(args: argparse.Namespace, config: dict) -> int:
    sides = ("vault", "voi") if args.side == "both" else (args.side,)
    report = {}
    for kind in sides:
        side = load_side(config, kind)
        state = side.state()
        report[kind] = {
            "fee_bps": int(state.get("fee_bps", 0)),
            "min_fee": int(state.get("min_fee", 0)),
            "ops_reserve_cap": int(state.get("ops_reserve_cap", 0)),
            "ops_reserve_balance": int(state.get("ops_reserve_balance", 0)),
            "voi_liquidity_surplus": int(state.get("voi_liquidity_surplus", 0)),
            "ops_treasury": _state_address(state.get("ops_treasury")),
            "voi_liquidity_treasury": _state_address(state.get("voi_liquidity_treasury")),
        }
    print(json.dumps(report, indent=2))
    return 0


def _state_address(value: object) -> str:
    from algosdk import encoding

    if isinstance(value, (bytes, bytearray)) and len(value) == 32:
        return encoding.encode_address(bytes(value))
    return ""


def cmd_sweep(args: argparse.Namespace, config: dict) -> int:
    from algosdk import encoding

    side = load_side(config, args.side)
    state = side.state()
    raw = state.get("voi_liquidity_treasury", b"")
    if not isinstance(raw, (bytes, bytearray)) or len(raw) != 32:
        raise RuntimeError("voi_liquidity_treasury is not configured")
    treasury = encoding.encode_address(bytes(raw))
    surplus = int(state.get("voi_liquidity_surplus", 0))
    if surplus <= 0:
        raise RuntimeError("no voi liquidity surplus")
    result = side.call(
        submitter_key(config),
        "sweep_voi_liquidity()void",
        [],
        boxes=[b"F" + encoding.decode_address(treasury)],
        assets=[side.asset_id(state)],
        accounts=[treasury],
        fee=200_000,
    )
    print(json.dumps({"confirmed_round": result["confirmed-round"], "swept": surplus, "treasury": treasury}))
    return 0


def cmd_admin(args: argparse.Namespace, config: dict) -> int:
    side = load_side(config, args.side)
    action = admin.build(
        side,
        args.action,
        keys=b"".join(bytes.fromhex(key) for key in args.key),
        threshold=args.threshold,
        expiry_round=args.expiry_round,
        address=args.address,
        reason=args.reason.encode() if getattr(args, "reason", "") else b"",
        fee_bps=args.fee_bps,
        min_fee=args.min_fee,
        ops_reserve_cap=args.ops_reserve_cap,
        ops_treasury=args.ops_treasury,
        voi_liquidity_treasury=args.voi_liquidity_treasury,
        amount=args.amount,
    )
    print("\n".join([*action.summary, f"digest: {action.digest.hex()}",
                     f"signatures needed: {action.required}"]), file=sys.stderr)
    parts = [json.loads(path.read_text()) for path in args.signatures]
    if args.step == "sign":
        print(json.dumps(admin.sign(action, load_signer(config["signer"]))))
    elif args.step == "combine":
        indices, signatures = admin.combine(action, parts)
        print(json.dumps({"indices": indices.hex(), "signatures": signatures.hex()}))
    elif args.step == "submit":
        result = admin.submit(side, action, parts, submitter_key(config))
        print(json.dumps({"confirmed_round": result["confirmed-round"]}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", required=True, type=Path)
    commands = parser.add_subparsers(required=True)

    p = commands.add_parser("guardian", help="serve attestations for verified transfers")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8800)
    p.set_defaults(run=cmd_guardian)

    p = commands.add_parser("relay", help="claim or refund every open transfer")
    p.add_argument("--once", action="store_true")
    p.add_argument("--interval", type=float, default=15.0)
    p.set_defaults(run=cmd_relay)

    p = commands.add_parser("monitor", help="print alerts; exit 1 on warnings, 2 on critical")
    p.add_argument("--max-age", type=int, default=3_600, help="seconds before a transfer counts as stuck")
    p.set_defaults(run=cmd_monitor)

    p = commands.add_parser("admin", help="inspect, sign, combine, or submit a guardian action")
    p.add_argument("step", choices=("show", "sign", "combine", "submit"))
    p.add_argument("action", choices=admin.ACTIONS)
    p.add_argument("--side", required=True, choices=("vault", "voi"))
    p.add_argument("--key", action="append", default=[], help="new guardian public key, hex, in order")
    p.add_argument("--threshold", type=int, default=0)
    p.add_argument("--expiry-round", type=int, default=0)
    p.add_argument("--address", default="")
    p.add_argument("--reason", default="", help="flag reason, 1 to 64 bytes")
    p.add_argument("--fee-bps", type=int, default=0)
    p.add_argument("--min-fee", type=int, default=0)
    p.add_argument("--ops-reserve-cap", type=int, default=0)
    p.add_argument("--ops-treasury", default="")
    p.add_argument("--voi-liquidity-treasury", default="")
    p.add_argument("--amount", type=int, default=0, help="ops reserve withdraw amount")
    p.add_argument("--signatures", nargs="*", type=Path, default=[])
    p.set_defaults(run=cmd_admin)

    p = commands.add_parser("fees", help="print live fee config, reserve, and surplus")
    p.add_argument("--side", choices=("vault", "voi", "both"), default="both")
    p.set_defaults(run=cmd_fees)

    p = commands.add_parser("sweep-voi-liquidity", help="permissionlessly sweep Voi liquidity surplus")
    p.add_argument("--side", required=True, choices=("vault", "voi"))
    p.set_defaults(run=cmd_sweep)

    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return args.run(args, json.loads(args.config.read_text()))


if __name__ == "__main__":
    raise SystemExit(main())
