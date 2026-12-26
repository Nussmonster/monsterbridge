"""Read and call one side of the bridge through that chain's algod node."""

from __future__ import annotations

import base64
from dataclasses import dataclass

from algosdk import account, encoding
from algosdk.abi import Method
from algosdk.error import AlgodHTTPError
from algosdk.transaction import (
    ApplicationCallTxn,
    OnComplete,
    PaymentTxn,
    assign_group_id,
    wait_for_confirmation,
)
from algosdk.v2client.algod import AlgodClient

from bridge_lib.attestation import (
    MSG_CLEANUP_TRANSFER,
    MSG_REFUND,
    admin_digest,
    cleanup_extra,
    refund_extra,
    transfer_digest,
)

WALLET_BUCKET_BOX_MBR = 2_500 + 400 * (1 + 32 + 16)
CLAIM_BOX_MBR = 25_800 + WALLET_BUCKET_BOX_MBR
TRANSFER_BOX_MBR = 38_100 + WALLET_BUCKET_BOX_MBR
FLAG_BOX_MBR = 2_500 + 400 * (1 + 32 + 8 + 64)
# Covers the opcode-budget inner transactions needed to verify signatures.
SIGNED_CALL_FEE = 35_000

CLAIM_ARGS = "(pay,uint64,uint64,address,uint64,uint64,byte[],byte[])void"


class BridgeConfigError(RuntimeError):
    """The two configured applications are not a matching pair."""


def _u64(value: int) -> bytes:
    return value.to_bytes(8, "big")


def wallet_boxes(address: str) -> list[bytes]:
    raw = encoding.decode_address(address)
    return [b"W" + raw, b"F" + raw]


@dataclass(frozen=True)
class Transfer:
    nonce: int
    sender: str
    recipient: str
    amount: int
    deadline: int
    record: bytes

    @classmethod
    def decode(cls, nonce: int, record: bytes) -> Transfer:
        if len(record) != 80:
            raise ValueError("transfer record must be 80 bytes")
        return cls(
            nonce=nonce,
            sender=encoding.encode_address(record[:32]),
            recipient=encoding.encode_address(record[32:64]),
            amount=int.from_bytes(record[64:72], "big"),
            deadline=int.from_bytes(record[72:80], "big"),
            record=record,
        )


class Side:
    """One bridge application. `kind` is "vault" (Algorand) or "voi"."""

    def __init__(self, kind: str, client: AlgodClient, app_id: int):
        if kind not in ("vault", "voi"):
            raise ValueError("kind must be vault or voi")
        self.kind = kind
        self.client = client
        self.app_id = app_id
        self.address = encoding.encode_address(encoding.checksum(b"appID" + _u64(app_id)))

    def state(self) -> dict[str, int | bytes]:
        info = self.client.application_info(self.app_id)
        out: dict[str, int | bytes] = {}
        for item in info["params"]["global-state"]:
            value = item["value"]
            out[base64.b64decode(item["key"]).decode()] = (
                base64.b64decode(value["bytes"]) if value["type"] == 1 else int(value["uint"])
            )
        return out

    def _box(self, name: bytes) -> bytes | None:
        try:
            return base64.b64decode(self.client.application_box_by_name(self.app_id, name)["value"])
        except AlgodHTTPError as exc:
            # Only a definite "not found" means absent. Anything else must not
            # be mistaken for it, because absence is what justifies a refund.
            if exc.code == 404:
                return None
            raise

    def guardian_keys(self) -> list[bytes]:
        raw = self._box(b"G")
        if raw is None:
            raise BridgeConfigError(f"{self.kind} is not bootstrapped")
        return [raw[i : i + 32] for i in range(0, len(raw), 32)]

    def pending_guardian_keys(self) -> bytes | None:
        return self._box(b"P")

    def transfer(self, nonce: int) -> Transfer | None:
        """Outbound record, or None if it was refunded or never existed."""
        record = self._box(b"T" + _u64(nonce))
        return None if record is None else Transfer.decode(nonce, record)

    def consumed(self, src_app: int, nonce: int) -> bool:
        return self._box(b"N" + _u64(src_app) + _u64(nonce)) is not None

    def wallet_flagged(self, address: str) -> bool:
        return self._box(b"F" + encoding.decode_address(address)) is not None

    def chain_time(self) -> int:
        """Timestamp of the node's latest block. Fails if the node is catching up."""
        status = self.client.status()
        if status.get("catchup-time", 0) != 0:
            raise RuntimeError(f"{self.kind} node is catching up")
        return int(self.client.block_info(status["last-round"])["block"].get("ts", 0))

    def genesis_hash(self) -> bytes:
        return base64.b64decode(self.client.suggested_params().gh)

    def asset_id(self, state: dict) -> int:
        return int(state["usdc_asset_id" if self.kind == "vault" else "bridged_asset_id"])

    def holding(self, asset_id: int, address: str | None = None) -> tuple[int, bool] | None:
        """(amount, frozen), or None if the account has not opted in."""
        try:
            info = self.client.account_asset_info(address or self.address, asset_id)
        except AlgodHTTPError as exc:
            if exc.code == 404:
                return None
            raise
        held = info["asset-holding"]
        return int(held["amount"]), bool(held["is-frozen"])

    def call(
        self,
        sk: str,
        signature: str,
        args: list,
        *,
        payment: int | None = None,
        boxes: list[bytes] = (),
        assets: list[int] = (),
        accounts: list[str] = (),
        fee: int = SIGNED_CALL_FEE,
    ) -> dict:
        """Call a method, with a leading payment to the app when `payment` is set."""
        sender = account.address_from_private_key(sk)
        method = Method.from_signature(signature)
        encoded = [method.get_selector()]
        plain = [a for a in method.args if str(a.type) != "pay"]
        for spec, value in zip(plain, args, strict=True):
            encoded.append(spec.type.encode(value))
        params = self.client.suggested_params()
        app_params = self.client.suggested_params()
        app_params.flat_fee = True
        app_params.fee = fee
        txns: list = []
        if payment is not None:
            txns.append(PaymentTxn(sender, params, self.address, payment))
        txns.append(
            ApplicationCallTxn(
                sender=sender,
                sp=app_params,
                index=self.app_id,
                on_complete=OnComplete.NoOpOC,
                app_args=encoded,
                boxes=[(0, name) for name in boxes],
                foreign_assets=list(assets),
                accounts=list(accounts),
            )
        )
        if len(txns) > 1:
            assign_group_id(txns)
        self.client.send_transactions([txn.sign(sk) for txn in txns])
        return wait_for_confirmation(self.client, txns[-1].get_txid(), 10)


class Bridge:
    """Both sides, with the checks and digests that need to see both chains."""

    def __init__(self, vault: Side, voi: Side):
        self.vault = vault
        self.voi = voi

    def route(self, source: str) -> tuple[Side, Side]:
        if source == "vault":
            return self.vault, self.voi
        if source == "voi":
            return self.voi, self.vault
        raise ValueError("source must be vault or voi")

    def states(self) -> tuple[dict, dict]:
        """Read both states and prove the applications point at each other."""
        vault, voi = self.vault.state(), self.voi.state()
        vault_gh, voi_gh = self.vault.genesis_hash(), self.voi.genesis_hash()
        matches = (
            vault["peer_app_id"] == self.voi.app_id
            and voi["peer_app_id"] == self.vault.app_id
            and vault["local_genesis"] == voi["peer_genesis"] == vault_gh
            and voi["local_genesis"] == vault["peer_genesis"] == voi_gh
            and vault["usdc_asset_id"] == voi["peer_usdc_asset_id"]
        )
        if not matches:
            raise BridgeConfigError("vault and Voi applications are not a matching pair")
        return vault, voi

    def vault_impairment(self, vault_state: dict) -> str | None:
        """Why the vault cannot honor redemptions, or None if it can."""
        holding = self.vault.holding(int(vault_state["usdc_asset_id"]))
        if holding is None:
            return "vault does not hold the USDC asset"
        balance, frozen = holding
        if frozen:
            return "vault USDC holding is frozen by the issuer"
        # Re-read so a release between the two reads is not reported as a loss.
        vault_state = self.vault.state()
        locked = int(vault_state["total_locked"])
        ops = int(vault_state.get("ops_reserve_balance", 0))
        surplus = int(vault_state.get("voi_liquidity_surplus", 0))
        required = locked + ops + surplus
        if balance < required:
            return f"vault holds {balance} but owes {required}"
        return None

    def claim_digest(self, src: Side, dst: Side, dst_state: dict, transfer: Transfer) -> bytes:
        asset_key = "usdc_asset_id" if dst.kind == "vault" else "peer_usdc_asset_id"
        return transfer_digest(
            src_chain=dst_state["peer_genesis"],
            dst_chain=dst_state["local_genesis"],
            src_app=src.app_id,
            dst_app=dst.app_id,
            nonce=transfer.nonce,
            asset_id=dst_state[asset_key],
            recipient=transfer.recipient,
            amount=transfer.amount,
            deadline=transfer.deadline,
            guardian_epoch=dst_state["guardian_epoch"],
        )

    def refund_digest(
        self, src: Side, src_state: dict, transfer: Transfer, refund_to: str | None = None
    ) -> bytes:
        recipient = refund_to or transfer.sender
        return admin_digest(
            action=MSG_REFUND,
            genesis_hash=src_state["local_genesis"],
            app_id=src.app_id,
            guardian_epoch=src_state["guardian_epoch"],
            extra=refund_extra(nonce=transfer.nonce, record=transfer.record, refund_to=recipient),
        )

    def cleanup_digest(self, src: Side, src_state: dict, transfer: Transfer) -> bytes:
        return admin_digest(
            action=MSG_CLEANUP_TRANSFER,
            genesis_hash=src_state["local_genesis"],
            app_id=src.app_id,
            guardian_epoch=src_state["guardian_epoch"],
            extra=cleanup_extra(nonce=transfer.nonce, record=transfer.record),
        )

    def submit_claim(
        self, sk: str, src: Side, dst: Side, dst_state: dict,
        transfer: Transfer, digest: bytes, indices: bytes, signatures: bytes,
    ) -> dict:
        return dst.call(
            sk,
            ("release" if dst.kind == "vault" else "mint") + CLAIM_ARGS,
            [src.app_id, transfer.nonce, transfer.recipient, transfer.amount,
             transfer.deadline, indices, signatures],
            payment=CLAIM_BOX_MBR,
            boxes=[
                b"G",
                b"C" + digest,
                b"N" + _u64(src.app_id) + _u64(transfer.nonce),
                *wallet_boxes(transfer.recipient),
            ],
            assets=[dst.asset_id(dst_state)],
            accounts=[transfer.recipient],
        )

    def submit_refund(
        self, sk: str, src: Side, src_state: dict,
        transfer: Transfer, indices: bytes, signatures: bytes,
        refund_to: str | None = None,
    ) -> dict:
        recipient = refund_to or transfer.sender
        accounts = [transfer.sender]
        boxes = [b"G", b"T" + _u64(transfer.nonce), *wallet_boxes(transfer.sender)]
        if recipient != transfer.sender:
            accounts.append(recipient)
            boxes.extend(wallet_boxes(recipient))
        return src.call(
            sk,
            "refund(uint64,address,byte[],byte[])void",
            [transfer.nonce, recipient, indices, signatures],
            boxes=boxes,
            assets=[src.asset_id(src_state)],
            accounts=accounts,
        )

    def submit_cleanup(
        self, sk: str, src: Side, transfer: Transfer, indices: bytes, signatures: bytes,
    ) -> dict:
        return src.call(
            sk,
            "cleanup_claimed_transfer(uint64,byte[],byte[])void",
            [transfer.nonce, indices, signatures],
            boxes=[b"G", b"T" + _u64(transfer.nonce)],
            accounts=[transfer.sender],
        )
