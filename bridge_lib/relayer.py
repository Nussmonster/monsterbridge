"""Permissionless relayer: finish every open transfer by claim or refund.

Open transfers are boxes on the source chain, and signatures are requested
fresh each pass against the current on-chain guardian set. The last settled
nonce cursor is persisted in the shared SQLite monitor so a restart does not
rescan from nonce 0. Several relayers can run at once: the contracts reject
the slower one's duplicate.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from bridge_lib.chain import Bridge, Side, Transfer
from bridge_lib.guardian import TOKEN_ENV
from bridge_lib.wallet_monitor import WalletMonitor

log = logging.getLogger("monsterbridge.relayer")

# Takes a path such as "attest/claim/vault/7" and returns the decoded reply.
Fetch = Callable[[str], dict]
MAX_GUARDIAN_RESPONSE_BYTES = 64 * 1024


def _read_json(reply) -> dict:
    payload = reply.read(MAX_GUARDIAN_RESPONSE_BYTES + 1)
    if len(payload) > MAX_GUARDIAN_RESPONSE_BYTES:
        raise RuntimeError("guardian response exceeds 64 KiB")
    return json.loads(payload)


def http_fetch(base_url: str, timeout: float = 10.0, token: str | None = None) -> Fetch:
    resolved = token if token is not None else os.environ.get(TOKEN_ENV) or None

    def fetch(path: str) -> dict:
        request = urllib.request.Request(f"{base_url.rstrip('/')}/{path}")
        if resolved:
            request.add_header("Authorization", f"Bearer {resolved}")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as reply:
                return _read_json(reply)
        except urllib.error.HTTPError as exc:
            try:
                return _read_json(exc)
            except Exception:  # noqa: BLE001
                return {"error": f"http {exc.code}"}

    return fetch


def open_transfers(src: Side, dst: Side, settled: set[int], start: int = 0) -> Iterator[Transfer]:
    """Yield transfers that are neither claimed nor refunded, updating `settled`."""
    for nonce in range(start, int(src.state()["outbound_nonce"])):
        if nonce in settled:
            continue
        transfer = src.transfer(nonce)
        if transfer is None or dst.consumed(src.app_id, nonce):
            settled.add(nonce)
        else:
            yield transfer


def pause_voi_if_needed(bridge: Bridge, pauser_sk: str | None, reason: str) -> bool:
    """Pause the Voi bridge after vault impairment. Returns True if a pause was submitted."""
    _vault_state, voi_state = bridge.states()
    if voi_state["paused"]:
        return False
    if not pauser_sk:
        log.critical(
            "vault impairment requires a Voi pause, but no pauser key is configured: %s",
            reason,
        )
        return False
    bridge.voi.call(pauser_sk, "pause()void", [], fee=1_000)
    log.critical("voi bridge paused after vault impairment: %s", reason)
    return True


class Relayer:
    def __init__(
        self,
        bridge: Bridge,
        guardians: list[Fetch],
        sk: str,
        min_amount: int = 0,
        monitor: WalletMonitor | None = None,
        pauser_sk: str | None = None,
    ):
        """`min_amount` stops dust transfers from draining the relayer's fees.

        Anyone, including the user, can still submit a skipped transfer.
        """
        self.bridge = bridge
        self.guardians = guardians
        self.sk = sk
        self.min_amount = min_amount
        self.monitor = monitor if monitor is not None else WalletMonitor()
        self.pauser_sk = pauser_sk
        self._settled: dict[str, set[int]] = {"vault": set(), "voi": set()}
        self._cursor: dict[str, int] = {
            "vault": self.monitor.relayer_cursor("vault"),
            "voi": self.monitor.relayer_cursor("voi"),
        }

    def _observe_transfer(self, source: str, transfer: Transfer, outcome: str) -> None:
        src, dst = self.bridge.route(source)
        now = src.chain_time()
        for wallet in {transfer.sender, transfer.recipient}:
            self.monitor.record_attempt(
                wallet,
                transfer.amount,
                ts=now,
                outcome=outcome,
                reason=f"{source} transfer {transfer.nonce}",
                dedupe=f"{source}:{transfer.nonce}:{wallet}",
            )
            if self.monitor.is_flagged(wallet) or src.wallet_flagged(wallet) or dst.wallet_flagged(wallet):
                raise RuntimeError(f"wallet {wallet} is flagged")

    def collect(self, signing_side: Side, state: dict, path: str, digest: bytes) -> tuple[bytes, bytes]:
        """Gather a quorum of valid signatures over `digest`, or raise."""
        keys = signing_side.guardian_keys()
        found: dict[int, bytes] = {}
        problems: list[str] = []

        def ask(fetch: Fetch) -> dict:
            try:
                return fetch(path)
            except Exception as exc:  # noqa: BLE001
                return {"error": f"unreachable: {exc}"}

        with ThreadPoolExecutor(max_workers=max(1, len(self.guardians))) as pool:
            for reply in pool.map(ask, self.guardians):
                try:
                    key = bytes.fromhex(reply["public_key"])
                    signature = bytes.fromhex(reply["signature"])
                    index = keys.index(key)
                    VerifyKey(key).verify(digest, signature)
                    found[index] = signature
                except (KeyError, TypeError, ValueError, BadSignatureError) as exc:
                    problems.append(str(reply.get("error") or f"unusable reply: {exc!r}"))
        threshold = int(state["threshold"])
        if len(found) < threshold:
            raise RuntimeError(f"{len(found)} of {threshold} signatures; {'; '.join(problems)}")
        chosen = sorted(found)[:threshold]
        return bytes(chosen), b"".join(found[i] for i in chosen)

    def settle(self, source: str, transfer: Transfer) -> str:
        src, dst = self.bridge.route(source)
        vault_state, voi_state = self.bridge.states()
        src_state, dst_state = (
            (vault_state, voi_state) if source == "vault" else (voi_state, vault_state)
        )
        self._observe_transfer(source, transfer, "relay")
        if dst.chain_time() <= transfer.deadline:
            digest = self.bridge.claim_digest(src, dst, dst_state, transfer)
            quorum = self.collect(dst, dst_state, f"attest/claim/{source}/{transfer.nonce}", digest)
            try:
                self.bridge.submit_claim(self.sk, src, dst, dst_state, transfer, digest, *quorum)
            except Exception:
                self.monitor.record_attempt(
                    transfer.recipient,
                    transfer.amount,
                    ts=dst.chain_time(),
                    outcome="reverted",
                    reason="on-chain claim reverted",
                    dedupe=f"reverted:{source}:{transfer.nonce}:{transfer.recipient}",
                )
                raise
            return "claimed"
        digest = self.bridge.refund_digest(src, src_state, transfer)
        quorum = self.collect(src, src_state, f"attest/refund/{source}/{transfer.nonce}", digest)
        try:
            self.bridge.submit_refund(self.sk, src, src_state, transfer, *quorum)
        except Exception:
            self.monitor.record_attempt(
                transfer.sender,
                transfer.amount,
                ts=src.chain_time(),
                outcome="reverted",
                reason="on-chain refund reverted",
                dedupe=f"reverted-refund:{source}:{transfer.nonce}:{transfer.sender}",
            )
            raise
        return "refunded"

    def trip_breaker(self) -> bool:
        """Pause the vault if the USDC issuer has frozen or clawed it back."""
        state, _voi_state = self.bridge.states()
        reason = self.bridge.vault_impairment(state)
        paused_vault = False
        if reason and not state["paused"]:
            self.bridge.vault.call(
                self.sk, "pause_if_impaired()void", [], assets=[int(state["usdc_asset_id"])], fee=1_000
            )
            log.critical("vault paused: %s", reason)
            paused_vault = True
        if reason:
            pause_voi_if_needed(self.bridge, self.pauser_sk, reason)
        return paused_vault

    def _advance_cursor(self, source: str) -> None:
        src, dst = self.bridge.route(source)
        nonce = self._cursor[source] + 1
        outbound = int(src.state()["outbound_nonce"])
        while nonce < outbound:
            if nonce not in self._settled[source]:
                transfer = src.transfer(nonce)
                if transfer is None or dst.consumed(src.app_id, nonce):
                    self._settled[source].add(nonce)
                else:
                    break
            nonce += 1
        settled_through = nonce - 1
        if settled_through > self._cursor[source]:
            self._cursor[source] = settled_through
            self.monitor.set_relayer_cursor(source, settled_through)

    def run_once(self) -> dict[tuple[str, int], str]:
        """Try every open transfer once. One failure never blocks the others."""
        results: dict[tuple[str, int], str] = {}
        try:
            self.trip_breaker()
        except Exception:
            log.exception("vault health check failed")
        for source, settled in self._settled.items():
            src, dst = self.bridge.route(source)
            start = self._cursor[source] + 1
            for transfer in open_transfers(src, dst, settled, start=start):
                if transfer.amount < self.min_amount:
                    results[(source, transfer.nonce)] = "skipped: below the relayer's minimum"
                    continue
                try:
                    outcome = self.settle(source, transfer)
                    settled.add(transfer.nonce)
                except Exception as exc:  # noqa: BLE001
                    outcome = f"pending: {exc}"
                    log.warning("%s transfer %d %s", source, transfer.nonce, outcome)
                results[(source, transfer.nonce)] = outcome
            self._advance_cursor(source)
        return results
