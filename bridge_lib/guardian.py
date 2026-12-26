"""A guardian's signing policy, and the HTTP service relayers query.

The service holds no queue and trusts no request: the caller names a transfer,
and the guardian reads both chains itself before it signs. Digests depend only
on chain state, so guardians agree without coordinating, and asking again after
a rotation returns a signature for the new epoch.
"""

from __future__ import annotations

import hmac
import json
import os
import threading
import time
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address

from bridge_lib.chain import Bridge
from bridge_lib.signers import Signer
from bridge_lib.wallet_monitor import WalletMonitor

# How far past the deadline the destination chain must be before a refund.
REFUND_MARGIN_SECONDS = 600
HEALTH_PREFIX = b"monsterbridge-guardian-health:"
TOKEN_ENV = "MONSTERBRIDGE_GUARDIAN_TOKEN"
DEFAULT_RATE_LIMIT = 60
DEFAULT_RATE_WINDOW = 60.0
DEFAULT_TIMEOUT = 10.0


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


def is_loopback_host(host: str) -> bool:
    if host in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


class SlidingWindowLimiter:
    def __init__(self, limit: int, window: float):
        self.limit = limit
        self.window = window
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, client: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window
        with self._lock:
            hits = self._hits[client]
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True


class GuardianHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    timeout = DEFAULT_TIMEOUT

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(self.timeout)
        return sock, addr


def make_server(
    guardian: Guardian,
    host: str,
    port: int,
    *,
    token: str | None = None,
    rate_limit: int = DEFAULT_RATE_LIMIT,
    rate_window: float = DEFAULT_RATE_WINDOW,
    timeout: float = DEFAULT_TIMEOUT,
) -> GuardianHTTPServer:
    resolved = token if token is not None else os.environ.get(TOKEN_ENV) or None
    if not is_loopback_host(host) and not resolved:
        raise RuntimeError(
            f"{TOKEN_ENV} is required when the guardian binds a non-loopback address"
        )
    limiter = SlidingWindowLimiter(rate_limit, rate_window)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A003
            return

        def _client(self) -> str:
            return self.client_address[0]

        def _authorized(self) -> bool:
            if not resolved:
                return True
            header = self.headers.get("Authorization", "")
            expected = f"Bearer {resolved}"
            if len(header) != len(expected):
                return False
            return hmac.compare_digest(header, expected)

        def do_GET(self) -> None:  # noqa: N802
            if not limiter.allow(self._client()):
                self._write(429, {"error": "rate limit exceeded"})
                return
            if not self._authorized():
                self._write(401, {"error": "unauthorized"})
                return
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
            self._write(status, body)

        def _write(self, status: int, body: dict) -> None:
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    Handler.timeout = timeout
    server = GuardianHTTPServer((host, port), Handler)
    server.timeout = timeout
    return server
