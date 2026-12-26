"""Guardian ceremonies: describe an admin action, sign it, and submit it.

Each guardian builds the digest from their own node and sees what it means in
plain words before signing, so nobody signs an opaque hash.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from algosdk import encoding
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from bridge_lib.attestation import (
    MSG_ACCEPT_GUARDIANS,
    MSG_CANCEL_ROTATE,
    MSG_FLAG_WALLET,
    MSG_GUARDIAN_PROPOSE_UNPAUSE,
    MSG_ROTATE,
    MSG_SET_FEE_CONFIG,
    MSG_SET_PAUSER,
    MSG_SET_RECOVERY,
    MSG_UNFLAG_WALLET,
    MSG_UNPAUSE,
    MSG_WITHDRAW_OPS_RESERVE,
    accept_extra,
    admin_digest,
    cancel_rotate_extra,
    flag_wallet_extra,
    rotate_extra,
    set_account_extra,
    set_fee_config_extra,
    unflag_wallet_extra,
    withdraw_ops_reserve_extra,
)
from bridge_lib.chain import FLAG_BOX_MBR, wallet_boxes
from bridge_lib.chain import Side
from bridge_lib.signers import Signer

ACTIONS = (
    "accept-bootstrap",
    "accept-rotation",
    "rotate",
    "cancel-rotation",
    "propose-unpause",
    "unpause",
    "set-pauser",
    "set-recovery",
    "flag-wallet",
    "unflag-wallet",
    "set-fee-config",
    "withdraw-ops-reserve",
)


@dataclass
class AdminAction:
    summary: list[str]
    digest: bytes
    signer_keys: list[bytes]
    required: int
    method: str
    args: list = field(default_factory=list)
    payment: int | None = None
    boxes: list[bytes] = field(default_factory=lambda: [b"G"])
    assets: list[int] = field(default_factory=list)
    # Acceptances are positional: every guardian signs, so no indices are sent.
    sends_indices: bool = True
    extra_accounts: list[str] = field(default_factory=list)
    fee: int | None = None


def split_keys(raw: bytes) -> list[bytes]:
    return [raw[i : i + 32] for i in range(0, len(raw), 32)]


def _describe_set(keys: bytes, threshold: int) -> list[str]:
    members = split_keys(keys)
    return [f"new threshold: {threshold} of {len(members)}"] + [
        f"new guardian {i}: {key.hex()}" for i, key in enumerate(members)
    ]


def build(
    side: Side,
    action: str,
    *,
    keys: bytes = b"",
    threshold: int = 0,
    expiry_round: int = 0,
    address: str = "",
    reason: bytes = b"",
    fee_bps: int = 0,
    min_fee: int = 0,
    ops_reserve_cap: int = 0,
    ops_treasury: str = "",
    voi_liquidity_treasury: str = "",
    amount: int = 0,
) -> AdminAction:
    if action not in ACTIONS:
        raise ValueError(f"unknown action: {action}")
    state = side.state()
    if state["local_genesis"] != side.genesis_hash():
        raise RuntimeError("node is on a different chain from this application")
    epoch, nonce = int(state["guardian_epoch"]), int(state["rotation_nonce"])
    header = [f"{action} on {side.kind} app {side.app_id}", f"guardian epoch: {epoch}"]

    def digest(message: int, extra: bytes, at_epoch: int = epoch) -> bytes:
        return admin_digest(
            action=message,
            genesis_hash=state["local_genesis"],
            app_id=side.app_id,
            guardian_epoch=at_epoch,
            extra=extra,
        )

    if action == "accept-bootstrap":
        if state["bootstrapped"]:
            raise RuntimeError("application is already bootstrapped")
        extra = accept_extra(rotation_nonce=0, guardian_keys=keys, threshold=threshold)
        members = split_keys(keys)
        # Bootstrap also needs the asset arguments, so the deployer submits it.
        return AdminAction(
            header + _describe_set(keys, threshold),
            digest(MSG_ACCEPT_GUARDIANS, extra),
            members, len(members), "", sends_indices=False,
        )

    pending = side.pending_guardian_keys() or b""
    if action in ("accept-rotation", "cancel-rotation") and not state["pending_ready_round"]:
        raise RuntimeError("no rotation is pending")
    if action == "accept-rotation":
        pending_threshold = int(state["pending_threshold"])
        members = split_keys(pending)
        extra = accept_extra(rotation_nonce=nonce + 1, guardian_keys=pending, threshold=pending_threshold)
        return AdminAction(
            header + _describe_set(pending, pending_threshold)
            + [f"can execute from round: {state['pending_ready_round']}"],
            digest(MSG_ACCEPT_GUARDIANS, extra, epoch + 1),
            members, len(members), "execute_rotation(pay,byte[])void",
            # Covers the box growth in every case; the contract needs only the delta.
            payment=100_000, boxes=[b"G", b"P"], sends_indices=False,
        )

    current = side.guardian_keys()
    quorum, supermajority = int(state["threshold"]), int(state["unpause_threshold"])
    if action == "rotate":
        extra = rotate_extra(
            rotation_nonce=nonce, expiry_round=expiry_round,
            new_guardian_keys=keys, new_threshold=threshold,
        )
        return AdminAction(
            header + _describe_set(keys, threshold) + [f"proposal expires at round: {expiry_round}"],
            digest(MSG_ROTATE, extra), current, quorum,
            "propose_rotation(pay,byte[],uint64,uint64,byte[],byte[])void",
            [keys, threshold, expiry_round],
            payment=2_500 + 400 * (1 + len(keys)), boxes=[b"G", b"P"],
        )
    if action == "cancel-rotation":
        extra = cancel_rotate_extra(
            rotation_nonce=nonce,
            pending_ready_round=int(state["pending_ready_round"]),
            pending_guardian_keys=pending,
        )
        return AdminAction(
            header + ["cancels this pending set:"] + _describe_set(pending, int(state["pending_threshold"])),
            digest(MSG_CANCEL_ROTATE, extra), current, quorum,
            "cancel_rotation(byte[],byte[])void", boxes=[b"G", b"P"],
        )
    if action == "propose-unpause":
        return AdminAction(
            header, digest(MSG_GUARDIAN_PROPOSE_UNPAUSE, int(state["admin_nonce"]).to_bytes(8, "big")), current, supermajority,
            "guardian_propose_unpause(byte[],byte[])void",
        )
    if action == "unpause":
        ready = int(state["unpause_ready_round"])
        if not ready:
            raise RuntimeError("no unpause has been proposed")
        assets = [int(state["usdc_asset_id"])] if side.kind == "vault" else []
        return AdminAction(
            header + [f"can execute from round: {ready}"],
            digest(MSG_UNPAUSE, ready.to_bytes(8, "big")), current, supermajority,
            "execute_unpause(byte[],byte[])void",
            assets=assets,
        )
    if action == "flag-wallet":
        extra = flag_wallet_extra(
            admin_nonce=int(state["admin_nonce"]), wallet=address, reason=reason
        )
        return AdminAction(
            header + [f"flag wallet: {address}", f"reason: {reason.decode(errors='replace')}"],
            digest(MSG_FLAG_WALLET, extra),
            current,
            quorum,
            "flag_wallet(pay,address,byte[],byte[],byte[])void",
            [address, reason],
            payment=FLAG_BOX_MBR,
            boxes=[b"G", *wallet_boxes(address)[1:]],
        )
    if action == "unflag-wallet":
        extra = unflag_wallet_extra(admin_nonce=int(state["admin_nonce"]), wallet=address)
        return AdminAction(
            header + [f"unflag wallet: {address}"],
            digest(MSG_UNFLAG_WALLET, extra),
            current,
            quorum,
            "unflag_wallet(address,byte[],byte[])void",
            [address],
            boxes=[b"G", *wallet_boxes(address)[1:]],
        )
    if action == "set-fee-config":
        extra = set_fee_config_extra(
            admin_nonce=int(state["admin_nonce"]),
            fee_bps=fee_bps,
            min_fee=min_fee,
            ops_reserve_cap=ops_reserve_cap,
            ops_treasury=ops_treasury,
            voi_liquidity_treasury=voi_liquidity_treasury,
        )
        return AdminAction(
            header
            + [
                f"fee_bps: {fee_bps}",
                f"min_fee: {min_fee}",
                f"ops_reserve_cap: {ops_reserve_cap}",
                f"ops_treasury: {ops_treasury}",
                f"voi_liquidity_treasury: {voi_liquidity_treasury}",
            ],
            digest(MSG_SET_FEE_CONFIG, extra),
            current,
            quorum,
            "set_fee_config(uint64,uint64,uint64,address,address,byte[],byte[])void",
            [fee_bps, min_fee, ops_reserve_cap, ops_treasury, voi_liquidity_treasury],
        )
    if action == "withdraw-ops-reserve":
        extra = withdraw_ops_reserve_extra(admin_nonce=int(state["admin_nonce"]), amount=amount)
        raw_treasury = state.get("ops_treasury", b"")
        if not isinstance(raw_treasury, (bytes, bytearray)) or len(raw_treasury) != 32:
            raise RuntimeError("ops_treasury is not configured")
        treasury = encoding.encode_address(bytes(raw_treasury))
        assets = [side.asset_id(state)]
        return AdminAction(
            header + [f"withdraw ops reserve: {amount}", f"ops_treasury: {treasury}"],
            digest(MSG_WITHDRAW_OPS_RESERVE, extra),
            current,
            quorum,
            "withdraw_ops_reserve(uint64,byte[],byte[])void",
            [amount],
            boxes=[b"G", *wallet_boxes(treasury)[1:]],
            assets=assets,
            extra_accounts=[treasury],
            fee=200_000,
        )
    message = MSG_SET_PAUSER if action == "set-pauser" else MSG_SET_RECOVERY
    extra = set_account_extra(admin_nonce=int(state["admin_nonce"]), address=address)
    return AdminAction(
        header + [f"new account: {address}"], digest(message, extra), current, quorum,
        f"{action.replace('-', '_')}(address,byte[],byte[])void", [address],
    )


def sign(action: AdminAction, signer: Signer) -> dict:
    if signer.public_key not in action.signer_keys:
        raise RuntimeError("this key is not one of the guardians that must sign")
    return {
        "digest": action.digest.hex(),
        "public_key": signer.public_key.hex(),
        "signature": signer.sign(action.digest).hex(),
    }


def combine(action: AdminAction, parts: list[dict]) -> tuple[bytes, bytes]:
    """Verify collected signatures and order them by guardian index."""
    found: dict[int, bytes] = {}
    for part in parts:
        key, signature = bytes.fromhex(part["public_key"]), bytes.fromhex(part["signature"])
        if key not in action.signer_keys:
            raise RuntimeError(f"not a signer for this action: {key.hex()}")
        try:
            VerifyKey(key).verify(action.digest, signature)
        except BadSignatureError as exc:
            raise RuntimeError(f"signature from {key.hex()} does not match this action") from exc
        found[action.signer_keys.index(key)] = signature
    if len(found) < action.required:
        raise RuntimeError(f"{len(found)} of {action.required} required signatures")
    order = sorted(found)[: action.required]
    return bytes(order), b"".join(found[i] for i in order)


def submit(side: Side, action: AdminAction, parts: list[dict], sk: str) -> dict:
    if not action.method:
        raise RuntimeError("pass the combined acceptances to bootstrap instead")
    indices, signatures = combine(action, parts)
    args = [*action.args, *([indices] if action.sends_indices else []), signatures]
    accounts = [a for a in action.args if isinstance(a, str)] + list(action.extra_accounts)
    return side.call(
        sk, action.method, args, payment=action.payment, boxes=action.boxes,
        accounts=accounts, assets=action.assets,
        **({"fee": action.fee} if action.fee is not None else {}),
    )
