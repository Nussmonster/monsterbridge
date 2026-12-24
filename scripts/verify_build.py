#!/usr/bin/env python3
"""Rebuild contracts and assert committed artifacts match a clean compile."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"
COMPARE = [
    "AlgorandUsdcVault.approval.teal",
    "AlgorandUsdcVault.clear.teal",
    "AlgorandUsdcVault.approval.bin",
    "AlgorandUsdcVault.clear.bin",
    "AlgorandUsdcVault.arc32.json",
    "AlgorandUsdcVault.arc56.json",
    "VoiUsdcBridge.approval.teal",
    "VoiUsdcBridge.clear.teal",
    "VoiUsdcBridge.approval.bin",
    "VoiUsdcBridge.clear.bin",
    "VoiUsdcBridge.arc32.json",
    "VoiUsdcBridge.arc56.json",
]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    subprocess.run([sys.executable, str(ROOT / "scripts" / "compile.py")], check=True, cwd=ROOT)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "puyapy",
                str(ROOT / "smart_contracts" / "algorand_usdc_vault.py"),
                str(ROOT / "smart_contracts" / "voi_usdc_bridge.py"),
                "--out-dir",
                str(out),
                "--output-arc32",
                "--output-arc56",
                "--output-bytecode",
                "--target-avm-version",
                "11",
            ],
            check=True,
            cwd=ROOT,
        )
        mismatches = []
        for name in COMPARE:
            committed = ARTIFACTS / name
            rebuilt = out / name
            if not committed.exists() or not rebuilt.exists():
                mismatches.append(f"missing {name}")
                continue
            if digest(committed) != digest(rebuilt):
                mismatches.append(name)
        if mismatches:
            raise SystemExit(f"artifact mismatch: {mismatches}")
    solidity = list(ROOT.rglob("*.sol"))
    if solidity:
        raise SystemExit(f"EVM/Solidity files are forbidden: {solidity}")
    print("build verification passed: committed TEAL/ARC artifacts match a clean compile")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
