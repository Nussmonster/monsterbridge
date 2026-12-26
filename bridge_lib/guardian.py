"""A guardian's signing policy, and the HTTP service relayers query.

The service holds no queue and trusts no request: the caller names a transfer,
and the guardian reads both chains itself before it signs. Digests depend only
on chain state, so guardians agree without coordinating, and asking again after
a rotation returns a signature for the new epoch.
"""

from __future__ import annotations

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from bridge_lib.chain import Bridge
from bridge_lib.signers import Signer
from bridge_lib.wallet_monitor import WalletMonitor

# How far past the deadline the destination chain must be before a refund.
REFUND_MARGIN_SECONDS = 600
HEALTH_PREFIX = b"monsterbridge-guardian-health:"


class Refused(Exception):
    """The guardian will not sign this in the current chain state."""


class Guardian:
    def __init__(self, bridge: Bridge, signer: Signer, monitor: WalletMonitor | None = None):
        self.bridge = bridge
        self.signer = signer
        self.monitor = monitor if monitor is not None else WalletMonitor()

    def _observe(self, wallet: str, amount: int, *, ts: int, outcome: str, reason: str, dedupe: str) -> None:
        self.monitor.record_attempt(
            wallet, amount, ts=ts, outcome=outcome, reason=reason, dedupe=dedupe
        )
        try:
            self.monitor.assert_allowed(wallet)
        except PermissionError as exc:
            raise Refused(str(exc)) from exc

    def attest(self, kind: str, source: str, nonce: int) -> dict:
        src, dst = self.bridge.route(source)
        vault_state, voi_state = self.bridge.states()
        src_state, dst_state = (
            (vault_state, voi_state) if source == "vault" else (voi_state, vault_state)
        )
        transfer = src.transfer(nonce)
        if transfer is None:
            raise Refused("no open transfer with that nonce")
        now_src = src.chain_time()
        self._observe(
            transfer.sender,
            transfer.amount,
            ts=now_src,
            outcome="observed",
            reason=f"{source} transfer {nonce}",
            dedupe=f"{source}:{nonce}:{transfer.sender}",
        )
        if transfer.recipient != transfer.sender:
            self._observe(
                transfer.recipient,
                transfer.amount,
                ts=now_src,
                outcome="observed",
                reason=f"{source} transfer {nonce} recipient",
                dedupe=f"{source}:{nonce}:{transfer.recipient}",
            )
        if src.wallet_flagged(transfer.sender) or dst.wallet_flagged(transfer.recipient):
            raise Refused("wallet is flagged")

        # Order matters. Once the destination's own clock is past the deadline no
        # later block can consume the nonce, so the check after it is final.
        now = dst.chain_time()
        if dst.consumed(src.app_id, nonce):
            raise Refused("transfer already claimed on the destination")

        if kind == "claim":
            if now > transfer.deadline:
                raise Refused("transfer deadline passed")
            if vault_state["paused"] or voi_state["paused"]:
                raise Refused("bridge is paused")
            impairment = self.bridge.vault_impairment(vault_state)
            if impairment:
                raise Refused(impairment)
            digest = self.bridge.claim_digest(src, dst, dst_state, transfer)
            epoch = dst_state["guardian_epoch"]
        elif kind == "refund":
            if now <= transfer.deadline + REFUND_MARGIN_SECONDS:
                raise Refused("destination may still honor this transfer")
            digest = self.bridge.refund_digest(src, src_state, transfer)
            epoch = src_state["guardian_epoch"]
        else:
            raise Refused("unknown attestation kind")
        return {
            "public_key": self.signer.public_key.hex(),
            "guardian_epoch": epoch,
            "digest": digest.hex(),
            "signature": self.signer.sign(digest).hex(),
        }

    def health(self) -> dict:
        """Sign the current time, which shows the HSM is working.

        The message is never 32 bytes, so it cannot be a bridge digest.
        """
        message = HEALTH_PREFIX + str(int(time.time())).encode()
        return {
            "public_key": self.signer.public_key.hex(),
            "message": message.decode(),
            "signature": self.signer.sign(message).hex(),
        }


def make_server(guardian: Guardian, host: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parts = self.path.strip("/").split("/")
            try:
                if parts == ["health"]:
                    status, body = 200, guardian.health()
                elif len(parts) == 4 and parts[0] == "attest" and parts[3].isdecimal():
                    status, body = 200, guardian.attest(parts[1], parts[2], int(parts[3]))
                else:
                    status, body = 404, {"error": "not found"}
            except (Refused, ValueError, OverflowError) as exc:
                status, body = 409, {"error": str(exc)}
            except Exception as exc:  # noqa: BLE001
                self.log_error("attestation failed: %r", exc)
                status, body = 503, {"error": "guardian could not read chain state or sign"}
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    return ThreadingHTTPServer((host, port), Handler)
