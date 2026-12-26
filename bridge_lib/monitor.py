"""Bridge health checks. Every alert names something an operator must act on."""

from __future__ import annotations

import time
from dataclasses import dataclass

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from bridge_lib.chain import Bridge
from bridge_lib.guardian import HEALTH_PREFIX, REFUND_MARGIN_SECONDS
from bridge_lib.relayer import Fetch, open_transfers, pause_voi_if_needed
from bridge_lib.wallet_monitor import WalletMonitor


@dataclass(frozen=True)
class Alert:
    severity: str  # "critical" or "warning"
    code: str
    message: str


def _live_guardian_keys(guardians: list[Fetch]) -> set[bytes]:
    live = set()
    for fetch in guardians:
        try:
            reply = fetch("health")
            message = reply["message"].encode()
            key = bytes.fromhex(reply["public_key"])
            VerifyKey(key).verify(message, bytes.fromhex(reply["signature"]))
            signed_at = int(message.removeprefix(HEALTH_PREFIX))
        except (Exception, BadSignatureError):  # noqa: BLE001
            continue
        if abs(time.time() - signed_at) <= 300:
            live.add(key)
    return live


def check(
    bridge: Bridge,
    guardians: list[Fetch],
    max_age_seconds: int = 3_600,
    wallet_monitor: WalletMonitor | None = None,
    pauser_sk: str | None = None,
) -> list[Alert]:
    alerts: list[Alert] = []

    def add(severity: str, code: str, message: str) -> None:
        alerts.append(Alert(severity, code, message))

    vault_state, voi_state = bridge.states()
    impairment = bridge.vault_impairment(vault_state)
    if impairment:
        add("critical", "vault-impaired", f"{impairment}; pause the Voi bridge")
        pause_voi_if_needed(bridge, pauser_sk, impairment)
        voi_state = bridge.voi.state()

    # Locks precede mints and burns precede releases, so this never holds in
    # normal operation. Confirm on a second read to rule out a torn one.
    if voi_state["total_minted"] > vault_state["total_locked"]:
        voi_again = bridge.voi.state()["total_minted"]
        vault_again = bridge.vault.state()["total_locked"]
        if voi_again > vault_again:
            add("critical", "unbacked-supply", f"minted {voi_again} exceeds locked {vault_again}")

    live = _live_guardian_keys(guardians)
    for side, state in ((bridge.vault, vault_state), (bridge.voi, voi_state)):
        if state["paused"]:
            add("warning", "paused", f"{side.kind} is paused")
        if state["pending_ready_round"]:
            add(
                "critical",
                "rotation-pending",
                f"{side.kind} installs new guardians at round {state['pending_ready_round']}; "
                "cancel it if this was not planned",
            )
        online = len(live.intersection(side.guardian_keys()))
        if online < state["threshold"]:
            add("critical", "no-quorum", f"{side.kind}: {online} guardians live, {state['threshold']} needed")
        elif online < state["guardian_count"]:
            add("warning", "guardian-down", f"{side.kind}: {online} of {state['guardian_count']} guardians live")

    for source, src_state in (("vault", vault_state), ("voi", voi_state)):
        src, dst = bridge.route(source)
        now = dst.chain_time()
        for transfer in open_transfers(src, dst, set()):
            if now > transfer.deadline + REFUND_MARGIN_SECONDS:
                add("warning", "refund-due", f"{source} transfer {transfer.nonce} expired and is not refunded")
            elif now > transfer.deadline - src_state["transfer_ttl"] + max_age_seconds:
                add("warning", "transfer-stuck", f"{source} transfer {transfer.nonce} is unclaimed")
            if wallet_monitor is not None:
                wallet_monitor.record_attempt(
                    transfer.sender,
                    transfer.amount,
                    ts=now,
                    outcome="observed",
                    reason=f"{source} transfer {transfer.nonce}",
                    dedupe=f"{source}:{transfer.nonce}:{transfer.sender}",
                )
    if wallet_monitor is not None:
        for record in wallet_monitor.flagged_wallets():
            add(
                "critical",
                "wallet-flagged",
                f"{record.wallet} attempted {record.attempted_total} "
                f"(trigger {record.trigger_amount}) at {record.flagged_at}: {record.reason}",
            )
    return alerts
