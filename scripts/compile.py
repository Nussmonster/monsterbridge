#!/usr/bin/env python3
"""Compile both bridge contracts to TEAL, bytecode, ARC-32, and ARC-56."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"
CONTRACTS = [
    ROOT / "smart_contracts" / "algorand_usdc_vault.py",
    ROOT / "smart_contracts" / "voi_usdc_bridge.py",
]


def main() -> int:
    if ARTIFACTS.exists():
        shutil.rmtree(ARTIFACTS)
    ARTIFACTS.mkdir(parents=True)
    cmd = [
        sys.executable,
        "-m",
        "puyapy",
        *[str(path) for path in CONTRACTS],
        "--out-dir",
        str(ARTIFACTS),
        "--output-arc32",
        "--output-arc56",
        "--output-bytecode",
        "--target-avm-version",
        "11",
    ]
    print(" ".join(cmd))
    subprocess.run(cmd, check=True, cwd=ROOT)
    required = [
        "AlgorandUsdcVault.approval.teal",
        "AlgorandUsdcVault.clear.teal",
        "AlgorandUsdcVault.approval.bin",
        "AlgorandUsdcVault.arc32.json",
        "AlgorandUsdcVault.arc56.json",
        "VoiUsdcBridge.approval.teal",
        "VoiUsdcBridge.clear.teal",
        "VoiUsdcBridge.approval.bin",
        "VoiUsdcBridge.arc32.json",
        "VoiUsdcBridge.arc56.json",
    ]
    missing = [name for name in required if not (ARTIFACTS / name).exists()]
    if missing:
        raise SystemExit(f"missing artifacts: {missing}")
    for name in ("AlgorandUsdcVault", "VoiUsdcBridge"):
        teal = (ARTIFACTS / f"{name}.approval.teal").read_text()
        if not teal.startswith("#pragma version 11"):
            raise SystemExit(f"{name} is not TEAL version 11")
        for opcode in (
            "ed25519verify_bare",
            "sha512_256",
            "box_create",
            "box_get",
            "mulw",
            "divmodw",
        ):
            if opcode not in teal:
                raise SystemExit(f"{name} TEAL missing {opcode}")
    print(f"compiled artifacts written to {ARTIFACTS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
