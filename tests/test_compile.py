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
        for opcode in ("ed25519verify_bare", "sha512_256", "box_create", "box_get"):
            assert opcode in approval
        assert "txn OnCompletion" in approval
        arc56 = json.loads((ARTIFACTS / f"{name}.arc56.json").read_text())
        arc32 = json.loads((ARTIFACTS / f"{name}.arc32.json").read_text())
        assert arc56["name"] == name
        assert "contract" in arc32 or "hints" in arc32
        assert (ARTIFACTS / f"{name}.approval.bin").stat().st_size > 100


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
        expiry_round=9,
    )
    assert len(payload) == 155
    assert payload.startswith(b"VOIUSDCBR1\x01")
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
        expiry_round=9,
    )
    assert sha512_256(tampered) != digest
