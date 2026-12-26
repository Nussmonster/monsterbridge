"""Local AVM test harness for the USDC bridge."""

from __future__ import annotations

import base64
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from algosdk import account, encoding, mnemonic
from algosdk.abi import Method
from algosdk.transaction import (
    ApplicationCallTxn,
    ApplicationCreateTxn,
    AssetConfigTxn,
    AssetTransferTxn,
    OnComplete,
    PaymentTxn,
    StateSchema,
    assign_group_id,
)
from algosdk.v2client import algod
from nacl.signing import SigningKey

from bridge_lib.attestation import (
    MSG_ACCEPT_GUARDIANS,
    accept_extra,
    admin_digest,
    attest,
    concat_guardian_keys,
    guardian_public_key_bytes,
    transfer_digest,
)

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "artifacts"
ALGOD_DIR = Path(os.environ.get("ALGORAND_DATA", "/tmp/bridgepriv/Node"))
VOI_ALGOD_DIR = Path(os.environ.get("VOI_ALGORAND_DATA", "/tmp/voibridgepriv/Node"))
GOAL = os.environ.get("GOAL_BIN", "/tmp/algorand-node/bin/goal")


def _algod(data_dir: Path | None = None) -> algod.AlgodClient:
    directory = data_dir or ALGOD_DIR
    token = (directory / "algod.token").read_text().strip()
    net = (directory / "algod.net").read_text().strip()
    return algod.AlgodClient(token, f"http://{net}")


def wait_for_network(client: algod.AlgodClient, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            status = client.status()
            if "last-round" in status:
                return
        except Exception as exc:  # noqa: BLE001
            last_error = exc
        time.sleep(0.2)
    raise RuntimeError(f"algod not ready: {last_error}")


def dispenser_account(data_dir: Path | None = None) -> tuple[str, str]:
    directory = data_dir or ALGOD_DIR
    listing = subprocess.check_output(
        [GOAL, "account", "list", "-d", str(directory)],
        text=True,
    )
    richest = None
    richest_bal = -1
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[-1] == "microAlgos":
            addr = parts[1]
            bal = int(parts[-2])
            if bal > richest_bal:
                richest = addr
                richest_bal = bal
    if richest is None:
        raise RuntimeError("no dispenser account found")
    exported = subprocess.check_output(
        [GOAL, "account", "export", "-a", richest, "-d", str(directory)],
        text=True,
    )
    phrase = exported.split('"')[1]
    sk = mnemonic.to_private_key(phrase)
    return account.address_from_private_key(sk), sk


def wait(client: algod.AlgodClient, txid: str) -> dict:
    last = client.status()["last-round"]
    while True:
        pending = client.pending_transaction_info(txid)
        if pending.get("confirmed-round", 0) > 0:
            return pending
        if pending.get("pool-error"):
            raise RuntimeError(pending["pool-error"])
        client.status_after_block(last)
        last += 1


def send(client: algod.AlgodClient, signed) -> dict:
    txid = client.send_transaction(signed)
    return wait(client, txid)


def send_group(client: algod.AlgodClient, signed_txns) -> dict:
    client.send_transactions(signed_txns)
    return wait(client, signed_txns[-1].get_txid())


def fund(client: algod.AlgodClient, dispenser_sk: str, receiver: str, amount: int) -> None:
    sp = client.suggested_params()
    sender = account.address_from_private_key(dispenser_sk)
    txn = PaymentTxn(sender, sp, receiver, amount)
    send(client, txn.sign(dispenser_sk))


def new_account(client: algod.AlgodClient, dispenser_sk: str, amount: int = 20_000_000) -> tuple[str, str]:
    sk, addr = account.generate_account()
    fund(client, dispenser_sk, addr, amount)
    return addr, sk


def genesis_hash(client: algod.AlgodClient) -> bytes:
    gh = client.suggested_params().gh
    return base64.b64decode(gh)


def app_address(app_id: int) -> str:
    return encoding.encode_address(encoding.checksum(b"appID" + app_id.to_bytes(8, "big")))


def method(spec_name: str, signature: str) -> Method:
    return Method.from_signature(signature)


def load_program(name: str) -> tuple[bytes, bytes]:
    approval = (ARTIFACTS / f"{name}.approval.bin").read_bytes()
    clear = (ARTIFACTS / f"{name}.clear.bin").read_bytes()
    return approval, clear


def extra_pages(approval: bytes) -> int:
    return max(0, (len(approval) + 2047) // 2048 - 1)


def create_usdc(
    client: algod.AlgodClient,
    creator_sk: str,
    *,
    freeze: str | None = None,
    clawback: str | None = None,
) -> int:
    sp = client.suggested_params()
    creator = account.address_from_private_key(creator_sk)
    txn = AssetConfigTxn(
        sender=creator,
        sp=sp,
        total=10_000_000_000_000,
        default_frozen=False,
        unit_name="USDC",
        asset_name="USD Coin",
        manager=creator,
        reserve=creator,
        freeze=freeze,
        clawback=clawback,
        decimals=6,
        strict_empty_address_check=False,
    )
    result = send(client, txn.sign(creator_sk))
    return int(result["asset-index"])


def opt_in(client: algod.AlgodClient, sk: str, asset_id: int) -> None:
    addr = account.address_from_private_key(sk)
    sp = client.suggested_params()
    txn = AssetTransferTxn(addr, sp, addr, 0, asset_id)
    send(client, txn.sign(sk))


def asset_balance(client: algod.AlgodClient, addr: str, asset_id: int) -> int:
    info = client.account_info(addr)
    for holding in info.get("assets", []):
        if holding["asset-id"] == asset_id:
            return int(holding["amount"])
    return 0


def transfer_asset(client: algod.AlgodClient, sk: str, receiver: str, asset_id: int, amount: int) -> None:
    addr = account.address_from_private_key(sk)
    sp = client.suggested_params()
    txn = AssetTransferTxn(addr, sp, receiver, amount, asset_id)
    send(client, txn.sign(sk))


def decode_abi_return(pending: dict) -> bytes:
    logs = pending.get("logs") or []
    if not logs:
        raise RuntimeError("no logs")
    raw = base64.b64decode(logs[-1])
    if raw[:4] != bytes.fromhex("151f7c75"):
        raise RuntimeError(f"unexpected ABI return prefix: {raw[:4]!r}")
    return raw[4:]


def decode_uint64_return(pending: dict) -> int:
    return int.from_bytes(decode_abi_return(pending), "big")


def decode_bool_return(pending: dict) -> bool:
    raw = decode_abi_return(pending)
    if len(raw) != 1:
        raise RuntimeError(f"unexpected bool return: {raw!r}")
    return raw[0] != 0


@dataclass
class Guardians:
    keys: list[SigningKey]

    @property
    def pubkeys(self) -> bytes:
        return concat_guardian_keys(guardian_public_key_bytes(k) for k in self.keys)

    def attest_indices(self, digest: bytes, indices: list[int]) -> tuple[bytes, bytes]:
        return attest(digest, [(i, self.keys[i]) for i in indices])


def make_guardians(n: int = 3) -> Guardians:
    return Guardians([SigningKey.generate() for _ in range(n)])


class BridgeApp:
    def __init__(self, client: algod.AlgodClient, app_id: int, name: str):
        self.client = client
        self.app_id = app_id
        self.name = name
        self.address = app_address(app_id)

    def global_uint(self, key: str) -> int:
        info = self.client.application_info(self.app_id)
        for item in info["params"]["global-state"]:
            decoded = base64.b64decode(item["key"]).decode()
            if decoded == key:
                return int(item["value"]["uint"])
        raise KeyError(key)

    def global_bytes(self, key: str) -> bytes:
        info = self.client.application_info(self.app_id)
        for item in info["params"]["global-state"]:
            decoded = base64.b64decode(item["key"]).decode()
            if decoded == key:
                return base64.b64decode(item["value"]["bytes"])
        raise KeyError(key)


def deploy_app(
    client: algod.AlgodClient,
    creator_sk: str,
    name: str,
    schema_ints: int,
    schema_bytes: int,
    selector_and_args: list[bytes],
) -> BridgeApp:
    approval, clear = load_program(name)
    sp = client.suggested_params()
    creator = account.address_from_private_key(creator_sk)
    txn = ApplicationCreateTxn(
        sender=creator,
        sp=sp,
        on_complete=OnComplete.NoOpOC,
        approval_program=approval,
        clear_program=clear,
        global_schema=StateSchema(schema_ints, schema_bytes),
        local_schema=StateSchema(0, 0),
        extra_pages=extra_pages(approval),
        app_args=selector_and_args,
    )
    result = send(client, txn.sign(creator_sk))
    return BridgeApp(client, int(result["application-index"]), name)


def abi_args(method_sig: str, values: list) -> list[bytes]:
    m = Method.from_signature(method_sig)
    encoded = [m.get_selector()]
    for spec, value in zip(m.args, values, strict=True):
        type_name = str(spec.type)
        if type_name in {"pay", "axfer", "txn", "appl"}:
            # ARC-4 transaction arguments are not encoded into application args.
            continue
        encoded.append(_encode(spec.type, value))
    return encoded


def _encode(abi_type, value):
    from algosdk.abi import ABIType

    if isinstance(abi_type, str):
        return ABIType.from_string(abi_type).encode(value)
    return abi_type.encode(value)


def call_app(
    client: algod.AlgodClient,
    sk: str,
    app: BridgeApp,
    method_sig: str,
    values: list,
    *,
    boxes: list[bytes] | None = None,
    foreign_assets: list[int] | None = None,
    accounts: list[str] | None = None,
    extra_txns: list | None = None,
    fee: int = 200_000,
    note: bytes | None = None,
    rekey_to: str | None = None,
) -> dict:
    sender = account.address_from_private_key(sk)
    sp = client.suggested_params()
    sp.flat_fee = True
    sp.fee = fee
    app_txn = ApplicationCallTxn(
        sender=sender,
        sp=sp,
        index=app.app_id,
        on_complete=OnComplete.NoOpOC,
        app_args=abi_args(method_sig, values),
        boxes=[(app.app_id, box) for box in (boxes or [])],
        foreign_assets=foreign_assets,
        accounts=accounts,
        note=note,
        rekey_to=rekey_to,
    )
    if extra_txns:
        group = extra_txns + [app_txn]
        assign_group_id(group)
        signed = [txn.sign(sk) for txn in group]
        return send_group(client, signed)
    return send(client, app_txn.sign(sk))


def payment(client: algod.AlgodClient, sk: str, receiver: str, amount: int, fee: int | None = None, **kwargs) -> PaymentTxn:
    sender = account.address_from_private_key(sk)
    sp = client.suggested_params()
    if fee is not None:
        sp.flat_fee = True
        sp.fee = fee
    return PaymentTxn(sender, sp, receiver, amount, **kwargs)


def axfer(
    client: algod.AlgodClient,
    sk: str,
    receiver: str,
    amount: int,
    asset_id: int,
    **kwargs,
) -> AssetTransferTxn:
    sender = account.address_from_private_key(sk)
    sp = client.suggested_params()
    return AssetTransferTxn(sender, sp, receiver, amount, asset_id, **kwargs)


def wallet_boxes(address: str) -> list[bytes]:
    return [b"W" + encoding.decode_address(address), b"F" + encoding.decode_address(address)]


def flag_box(address: str) -> bytes:
    return b"F" + encoding.decode_address(address)


def claim_boxes(digest: bytes, src_app: int, nonce: int, recipient: str | None = None) -> list[bytes]:
    boxes = [
        b"G",
        b"C" + digest,
        b"N" + src_app.to_bytes(8, "big") + nonce.to_bytes(8, "big"),
    ]
    if recipient:
        boxes.extend(wallet_boxes(recipient))
    return boxes


def sign_transfer(
    guardians: Guardians,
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
    indices: list[int] | None = None,
) -> tuple[bytes, bytes, bytes]:
    digest = transfer_digest(
        src_chain=src_chain,
        dst_chain=dst_chain,
        src_app=src_app,
        dst_app=dst_app,
        nonce=nonce,
        asset_id=asset_id,
        recipient=recipient,
        amount=amount,
        deadline=deadline,
        guardian_epoch=guardian_epoch,
    )
    idx, sigs = guardians.attest_indices(digest, indices or [0, 1])
    return digest, idx, sigs


def sign_admin(
    guardians: Guardians,
    *,
    action: int,
    genesis: bytes,
    app_id: int,
    extra: bytes,
    guardian_epoch: int,
    indices: list[int] | None = None,
) -> tuple[bytes, bytes]:
    digest = admin_digest(
        action=action,
        genesis_hash=genesis,
        app_id=app_id,
        guardian_epoch=guardian_epoch,
        extra=extra,
    )
    return guardians.attest_indices(digest, indices or [0, 1])


def advance_rounds(client: algod.AlgodClient, sk: str, rounds: int) -> None:
    addr = account.address_from_private_key(sk)
    for _ in range(rounds):
        sp = client.suggested_params()
        send(client, PaymentTxn(addr, sp, addr, 0).sign(sk))


def latest_timestamp(client: algod.AlgodClient) -> int:
    last = client.status()["last-round"]
    return int(client.block_info(last)["block"]["ts"])


def next_transfer_box(app: BridgeApp) -> list[bytes]:
    return [b"T" + app.global_uint("outbound_nonce").to_bytes(8, "big")]


def lock_boxes(app: BridgeApp, sender: str, recipient: str) -> list[bytes]:
    boxes = next_transfer_box(app) + wallet_boxes(sender)
    if recipient != sender:
        boxes.extend(wallet_boxes(recipient))
    return boxes


def transfer_deadline(app: BridgeApp, nonce: int) -> int:
    box = app.client.application_box_by_name(app.app_id, b"T" + nonce.to_bytes(8, "big"))
    return int.from_bytes(base64.b64decode(box["value"])[72:80], "big")


DEFAULT_FEE_BPS = 25
DEFAULT_MIN_FEE = 100_000
FEE_DENOMINATOR = 10_000


def bridge_fee(gross: int, fee_bps: int = DEFAULT_FEE_BPS, min_fee: int = DEFAULT_MIN_FEE) -> int:
    pct = (gross * fee_bps + FEE_DENOMINATOR - 1) // FEE_DENOMINATOR
    return pct if pct > min_fee else min_fee


def net_of(gross: int, fee_bps: int = DEFAULT_FEE_BPS, min_fee: int = DEFAULT_MIN_FEE) -> int:
    fee = bridge_fee(gross, fee_bps, min_fee)
    if gross <= fee:
        raise ValueError("gross amount must exceed the bridge fee")
    return gross - fee


def gross_for_net(net: int, fee_bps: int = DEFAULT_FEE_BPS, min_fee: int = DEFAULT_MIN_FEE) -> int:
    """Smallest gross whose net payout equals `net` under the default fee curve."""
    if net <= 0:
        raise ValueError("net amount must be positive")
    candidate = net + min_fee
    for _ in range(8):
        fee = bridge_fee(candidate, fee_bps, min_fee)
        got = candidate - fee
        if got == net:
            return candidate
        candidate += net - got
        if candidate <= fee:
            candidate = fee + 1
    raise RuntimeError(f"could not invert fee for net={net}")


def transfer_amount(app: BridgeApp, nonce: int) -> int:
    box = app.client.application_box_by_name(app.app_id, b"T" + nonce.to_bytes(8, "big"))
    return int.from_bytes(base64.b64decode(box["value"])[64:72], "big")


def sign_acceptances(
    guardians: Guardians, client: algod.AlgodClient, app_id: int, threshold: int, epoch: int = 0, nonce: int = 0
) -> bytes:
    """Every guardian signs to accept its seat."""
    _, signatures = sign_admin(
        guardians,
        action=MSG_ACCEPT_GUARDIANS,
        genesis=genesis_hash(client),
        app_id=app_id,
        extra=accept_extra(rotation_nonce=nonce, guardian_keys=guardians.pubkeys, threshold=threshold),
        guardian_epoch=epoch,
        indices=list(range(len(guardians.keys))),
    )
    return signatures


def accept_pending(guardians: Guardians, app: BridgeApp) -> bytes:
    return sign_acceptances(
        guardians,
        app.client,
        app.app_id,
        app.global_uint("pending_threshold"),
        app.global_uint("guardian_epoch") + 1,
        app.global_uint("rotation_nonce") + 1,
    )


def set_timestamp_offset(clients: list[algod.AlgodClient], offset: int) -> None:
    for client in clients:
        client.set_timestamp_offset(offset)


def freeze_time(clients: list[algod.AlgodClient]) -> None:
    """Hold LatestTimestamp still so a filled hourly bucket cannot refill between calls."""
    set_timestamp_offset(clients, 0)


def unfreeze_time(clients: list[algod.AlgodClient]) -> None:
    set_timestamp_offset(clients, 1)


def advance_time(clients: list[algod.AlgodClient], sk: str, seconds: int) -> None:
    """Move dev-mode clocks together. latest_timestamp lags one block, so send two."""
    for client in clients:
        client.set_timestamp_offset(seconds)
        advance_rounds(client, sk, 1)
        client.set_timestamp_offset(1)
        advance_rounds(client, sk, 1)
