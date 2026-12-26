from __future__ import annotations

import json
from pathlib import Path

from tests.support import ARTIFACTS, ROOT


def test_artifacts_exist_and_are_avm_teal() -> None:
    for name in ("AlgorandUsdcVault", "VoiUsdcBridge"):
        approval = (ARTIFACTS / f"{name}.approval.teal").read_text()
        clear = (ARTIFACTS / f"{name}.clear.teal").read_text()
        assert approval.startswith("#pragma version 11")
        assert clear.startswith("#pragma version 11")
        for opcode in (
            "ed25519verify_bare",
            "sha512_256",
            "box_create",
            "box_get",
            "mulw",
            "divmodw",
        ):
            assert opcode in approval
        assert "txn OnCompletion" in approval
        arc56 = json.loads((ARTIFACTS / f"{name}.arc56.json").read_text())
        arc32 = json.loads((ARTIFACTS / f"{name}.arc32.json").read_text())
        assert arc56["name"] == name
        assert "contract" in arc32 or "hints" in arc32
        assert (ARTIFACTS / f"{name}.approval.bin").stat().st_size > 100
        methods = {method["name"] for method in arc56["methods"]}
        for required in (
            "get_per_tx_cap",
            "get_epoch_cap",
            "get_wallet_hourly_cap",
            "get_epoch_length",
            "is_wallet_flagged",
            "get_wallet_flag",
            "flag_wallet",
            "unflag_wallet",
            "get_threshold",
            "get_guardian_count",
            "get_bootstrapped",
            "get_rotation_nonce",
            "get_guardian_epoch",
            "guardian_propose_unpause",
            "set_pauser",
            "set_recovery",
            "recovery_propose_rotation",
            "refund",
            "cleanup_claimed_transfer",
            "set_fee_config",
            "withdraw_ops_reserve",
            "sweep_voi_liquidity",
            "get_fee_bps",
            "get_min_fee",
            "get_ops_reserve_cap",
            "get_ops_reserve_balance",
            "get_voi_liquidity_surplus",
            "get_ops_treasury",
            "get_voi_liquidity_treasury",
        ):
            assert required in methods


def test_no_evm_or_solidity_sources() -> None:
    forbidden = [
        path
        for path in ROOT.rglob("*")
        if path.is_file()
        and ".venv" not in path.parts
        and path.suffix in {".sol", ".vy"}
    ]
    assert forbidden == []
    for folder in (ROOT / "smart_contracts", ROOT / "bridge_lib", ROOT / "artifacts"):
        for path in folder.rglob("*"):
            if path.is_file() and path.suffix in {".py", ".teal", ".json"}:
                text = path.read_text(errors="ignore").lower()
                assert "pragma solidity" not in text


def test_offchain_encoding_matches_fixed_width() -> None:
    from algosdk import account

    from bridge_lib.attestation import encode_transfer, sha512_256

    _sk, recipient = account.generate_account()
    payload = encode_transfer(
        src_chain=b"\x11" * 32,
        dst_chain=b"\x22" * 32,
        src_app=1,
        dst_app=2,
        nonce=3,
        asset_id=31566704,
        recipient=recipient,
        amount=5,
        deadline=9,
        guardian_epoch=0,
    )
    assert len(payload) == 171
    assert payload.startswith(b"VOIUSDCBR1\x01")
    assert payload[11:19] == (1).to_bytes(8, "big")
    digest = sha512_256(payload)
    assert len(digest) == 32
    # Changing any signed field changes the digest; there is no unsigned proof field.
    tampered = encode_transfer(
        src_chain=b"\x11" * 32,
        dst_chain=b"\x22" * 32,
        src_app=1,
        dst_app=2,
        nonce=3,
        asset_id=31566704,
        recipient=recipient,
        amount=6,
        deadline=9,
        guardian_epoch=0,
    )
    assert sha512_256(tampered) != digest
    epoch_tampered = encode_transfer(
        src_chain=b"\x11" * 32,
        dst_chain=b"\x22" * 32,
        src_app=1,
        dst_app=2,
        nonce=3,
        asset_id=31566704,
        recipient=recipient,
        amount=5,
        deadline=9,
        guardian_epoch=1,
    )
    assert sha512_256(epoch_tampered) != digest


def test_verify_build_does_not_overwrite_committed_artifacts() -> None:
    source = (ROOT / "scripts" / "verify_build.py").read_text()
    assert "compile.py" not in source
    assert "TemporaryDirectory" in source


def test_validate_deploy_checks_accounts_and_ttl() -> None:
    import subprocess
    import sys

    from algosdk import account

    pauser, recovery = account.generate_account()[1], account.generate_account()[1]
    base = {
        "local-genesis": "11" * 32, "peer-genesis": "22" * 32, "timelock-rounds": 30_000,
        "epoch-length": 3_600, "per-tx-cap": 10_000_000, "epoch-cap": 10_000_000, "transfer-ttl": 604_800,
        "pauser": pauser, "recovery": recovery,
    }

    def run(**changes: object) -> subprocess.CompletedProcess:
        values = {**base, **{key.replace("_", "-"): value for key, value in changes.items()}}
        flags = [part for key, value in values.items() for part in (f"--{key}", str(value))]
        script = str(ROOT / "scripts" / "validate_deploy.py")
        return subprocess.run([sys.executable, script, *flags], capture_output=True, text=True)

    assert run().returncode == 0
    assert "transfer_ttl" in run(transfer_ttl=60).stderr
    assert "must differ" in run(recovery=pauser).stderr
    assert "production minimum" in run(timelock_rounds=4).stderr
    assert "3600" in run(epoch_length=40).stderr
    assert "10000000" in run(per_tx_cap=1).stderr
    assert "not a valid address" in run(pauser="nope").stderr
