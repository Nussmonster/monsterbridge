"""Canonical encoding and M-of-N Ed25519 attestations.

The byte layout must match `smart_contracts/common.py` exactly.
Guardians sign the 32-byte SHA-512/256 digest of the canonical payload.
"""

from __future__ import annotations

import hashlib
from typing import Iterable, Sequence

from algosdk import encoding
from nacl.signing import SigningKey

PROTOCOL_TAG = b"VOIUSDCBR1"
PROTOCOL_VERSION = 1
MSG_TRANSFER = 1
MSG_UNPAUSE = 2
MSG_ROTATE = 3
MSG_CANCEL_ROTATE = 4
MSG_GUARDIAN_PROPOSE_UNPAUSE = 5
MSG_SET_PAUSER = 6
MSG_REFUND = 7
MSG_ACCEPT_GUARDIANS = 8
MSG_SET_RECOVERY = 9
MSG_FLAG_WALLET = 10
MSG_UNFLAG_WALLET = 11
MSG_CLEANUP_TRANSFER = 12
MSG_SET_FEE_CONFIG = 13
MSG_WITHDRAW_OPS_RESERVE = 14
TRANSFER_PAYLOAD_LENGTH = 10 + 1 + 8 + 8 + 32 + 32 + 8 * 6 + 32


def _u64(value: int) -> bytes:
    if value < 0 or value > 2**64 - 1:
        raise ValueError("uint64 out of range")
    return value.to_bytes(8, "big")


def address_bytes(address: str) -> bytes:
    raw = encoding.decode_address(address)
    if len(raw) != 32:
        raise ValueError("address must decode to 32 bytes")
    return raw


def encode_transfer(
    *,
    src_chain: bytes,
    dst_chain: bytes,
    src_app: int,
    dst_app: int,
    nonce: int,
    asset_id: int,
    recipient: str,
    amount: int,
    deadline: int,
    guardian_epoch: int,
) -> bytes:
    if len(src_chain) != 32 or len(dst_chain) != 32:
        raise ValueError("genesis hashes must be 32 bytes")
    payload = (
        PROTOCOL_TAG
        + bytes([PROTOCOL_VERSION])
        + _u64(MSG_TRANSFER)
        + _u64(guardian_epoch)
        + src_chain
        + dst_chain
        + _u64(src_app)
        + _u64(dst_app)
        + _u64(nonce)
        + _u64(asset_id)
        + address_bytes(recipient)
        + _u64(amount)
        + _u64(deadline)
    )
    if len(payload) != TRANSFER_PAYLOAD_LENGTH:
        raise RuntimeError("canonical payload length mismatch")
    return payload


def sha512_256(data: bytes) -> bytes:
    return hashlib.new("sha512_256", data).digest()


def transfer_digest(**kwargs: object) -> bytes:
    return sha512_256(encode_transfer(**kwargs))  # type: ignore[arg-type]


def admin_digest(
    *,
    action: int,
    genesis_hash: bytes,
    app_id: int,
    guardian_epoch: int,
    extra: bytes,
) -> bytes:
    if len(genesis_hash) != 32:
        raise ValueError("genesis hash must be 32 bytes")
    return sha512_256(
        PROTOCOL_TAG
        + bytes([PROTOCOL_VERSION])
        + _u64(action)
        + genesis_hash
        + _u64(app_id)
        + _u64(guardian_epoch)
        + extra
    )


def rotate_extra(
    *,
    rotation_nonce: int,
    expiry_round: int,
    new_guardian_keys: bytes,
    new_threshold: int,
) -> bytes:
    return _u64(rotation_nonce) + _u64(expiry_round) + new_guardian_keys + _u64(new_threshold)


def accept_extra(*, rotation_nonce: int, guardian_keys: bytes, threshold: int) -> bytes:
    """Bootstrap uses epoch 0 and nonce 0; a rotation uses both values incremented."""
    return _u64(rotation_nonce) + guardian_keys + _u64(threshold)


def refund_extra(*, nonce: int, record: bytes, refund_to: str) -> bytes:
    if len(record) != 80:
        raise ValueError("transfer record must be 80 bytes")
    return _u64(nonce) + record + address_bytes(refund_to)


def cleanup_extra(*, nonce: int, record: bytes) -> bytes:
    if len(record) != 80:
        raise ValueError("transfer record must be 80 bytes")
    return _u64(nonce) + record


def set_account_extra(*, admin_nonce: int, address: str) -> bytes:
    """Extra bytes for MSG_SET_PAUSER and MSG_SET_RECOVERY."""
    return _u64(admin_nonce) + address_bytes(address)


def flag_wallet_extra(*, admin_nonce: int, wallet: str, reason: bytes) -> bytes:
    if not reason or len(reason) > 64:
        raise ValueError("flag reason must be 1 to 64 bytes")
    return _u64(admin_nonce) + address_bytes(wallet) + reason


def unflag_wallet_extra(*, admin_nonce: int, wallet: str) -> bytes:
    return _u64(admin_nonce) + address_bytes(wallet)


def set_fee_config_extra(
    *,
    admin_nonce: int,
    fee_bps: int,
    min_fee: int,
    ops_reserve_cap: int,
    ops_treasury: str,
    voi_liquidity_treasury: str,
) -> bytes:
    return (
        _u64(admin_nonce)
        + _u64(fee_bps)
        + _u64(min_fee)
        + _u64(ops_reserve_cap)
        + address_bytes(ops_treasury)
        + address_bytes(voi_liquidity_treasury)
    )


def withdraw_ops_reserve_extra(*, admin_nonce: int, amount: int) -> bytes:
    return _u64(admin_nonce) + _u64(amount)


def cancel_rotate_extra(
    *,
    rotation_nonce: int,
    pending_ready_round: int,
    pending_guardian_keys: bytes,
) -> bytes:
    return _u64(rotation_nonce) + _u64(pending_ready_round) + sha512_256(pending_guardian_keys)


def sign_digest(signing_key: SigningKey, digest: bytes) -> bytes:
    if len(digest) != 32:
        raise ValueError("digest must be 32 bytes")
    return signing_key.sign(digest).signature


def attest(
    digest: bytes,
    guardians: Sequence[tuple[int, SigningKey]],
) -> tuple[bytes, bytes]:
    """Return (indices, signatures) with strictly ascending guardian indices."""
    ordered = sorted(guardians, key=lambda item: item[0])
    indices = bytearray()
    signatures = bytearray()
    prev = -1
    for index, key in ordered:
        if index <= prev:
            raise ValueError("guardian indices must be strictly ascending and unique")
        if index < 0 or index > 255:
            raise ValueError("guardian index out of range")
        indices.append(index)
        signatures.extend(sign_digest(key, digest))
        prev = index
    return bytes(indices), bytes(signatures)


def guardian_public_key_bytes(signing_key: SigningKey) -> bytes:
    return bytes(signing_key.verify_key)


def concat_guardian_keys(keys: Iterable[bytes]) -> bytes:
    out = bytearray()
    for key in keys:
        if len(key) != 32:
            raise ValueError("guardian public key must be 32 bytes")
        out.extend(key)
    return bytes(out)
