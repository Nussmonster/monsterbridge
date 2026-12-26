"""Off-chain rolling-hour attempt tracking and guardian/relayer refusal."""

from __future__ import annotations

import pytest

from bridge_lib.guardian import Guardian, Refused
from bridge_lib.relayer import Relayer
from bridge_lib.signers import LocalSigner
from bridge_lib.wallet_monitor import HOURLY_CAP, WINDOW_SECONDS, WalletMonitor
from tests.support import decode_uint64_return
from tests.test_bridge import env, lock_usdc  # noqa: F401
from tests.test_operations import bridge, fetchers, lock  # noqa: F401


def test_wallet_monitor_flags_single_and_cumulative_attempts(tmp_path):
    monitor = WalletMonitor(tmp_path / "wallet.sqlite")
    wallet = "A" * 58
    assert monitor.record_attempt(wallet, HOURLY_CAP, ts=1_000, outcome="accepted") is None
    assert not monitor.is_flagged(wallet)

    flagged = monitor.record_attempt(
        wallet, 1, ts=1_100, outcome="rejected", reason="wallet hourly cap exceeded"
    )
    assert flagged is not None
    assert flagged.attempted_total == HOURLY_CAP + 1
    assert flagged.trigger_amount == 1
    assert monitor.is_flagged(wallet)
    with pytest.raises(PermissionError, match="flagged"):
        monitor.assert_allowed(wallet)

    other = "B" * 58
    single = monitor.record_attempt(
        other, HOURLY_CAP + 1, ts=2_000, outcome="reverted", reason="per-transaction cap exceeded"
    )
    assert single is not None
    assert single.trigger_amount == HOURLY_CAP + 1
    assert single.reason == "per-transaction cap exceeded"

    later = "C" * 58
    monitor.record_attempt(later, 6_000_000, ts=10, outcome="accepted")
    monitor.record_attempt(later, 5_000_000, ts=10 + WINDOW_SECONDS + 1, outcome="accepted")
    assert not monitor.is_flagged(later)
    monitor.clear(wallet)
    assert not monitor.is_flagged(wallet)


def test_guardian_and_relayer_refuse_flagged_wallets(env, bridge, tmp_path):  # noqa: F811
    monitor = WalletMonitor(tmp_path / "wallet.sqlite")
    nonce = lock(env)
    monitor.record_attempt(
        env["user_addr"],
        HOURLY_CAP + 1,
        ts=1,
        outcome="rejected",
        reason="single attempt exceeds $10",
    )
    guardian = Guardian(bridge, LocalSigner(env["guardians"].keys[0]), monitor)
    with pytest.raises(Refused, match="flagged"):
        guardian.attest("claim", "vault", nonce)

    relayer = Relayer(
        bridge, fetchers(bridge, env["guardians"]), env["deployer_sk"], monitor=monitor
    )
    outcome = relayer.run_once()[("vault", nonce)]
    assert "flagged" in outcome
    assert env["voi"].global_uint("total_minted") == 0

    monitor.clear(env["user_addr"])
    fresh = Relayer(
        bridge,
        fetchers(bridge, env["guardians"]),
        env["deployer_sk"],
        monitor=WalletMonitor(tmp_path / "cleared.sqlite"),
    )
    assert fresh.run_once() == {("vault", nonce): "claimed"}


def test_guardian_records_over_cap_observation_and_refuses(env, bridge, tmp_path):  # noqa: F811
    monitor = WalletMonitor(tmp_path / "wallet.sqlite")
    # Two locks that together exceed $10 in the same hour. The second lock is
    # rejected on chain, but the monitor still records the attempted amount.
    first = decode_uint64_return(lock_usdc(env, 6_000_000))
    monitor.record_attempt(env["user_addr"], 6_000_000, ts=100, outcome="accepted", dedupe="vault:first")
    monitor.record_attempt(
        env["user_addr"],
        6_000_000,
        ts=200,
        outcome="reverted",
        reason="wallet hourly rate limit exceeded",
    )
    assert monitor.is_flagged(env["user_addr"])
    guardian = Guardian(bridge, LocalSigner(env["guardians"].keys[0]), monitor)
    with pytest.raises(Refused, match="flagged"):
        guardian.attest("claim", "vault", first)
