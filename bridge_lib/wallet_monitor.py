"""Persistent rolling 1-hour per-wallet attempt tracker.

AVM reverts roll back on-chain writes, so rejected or reverted attempts cannot
flag a wallet in contract state. This monitor records every attempt off chain
and flags a wallet whose attempted total exceeds $10 in any 3,600-second window.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("monsterbridge.wallet_monitor")

HOURLY_CAP = 10_000_000
WINDOW_SECONDS = 3_600


@dataclass(frozen=True)
class FlagRecord:
    wallet: str
    flagged_at: int
    attempted_total: int
    trigger_amount: int
    reason: str


class WalletMonitor:
    def __init__(self, path: str | Path | None = None, *, hourly_cap: int = HOURLY_CAP):
        self.hourly_cap = hourly_cap
        self.path = str(path) if path is not None else ":memory:"
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY,
                wallet TEXT NOT NULL,
                amount INTEGER NOT NULL,
                ts INTEGER NOT NULL,
                outcome TEXT NOT NULL,
                reason TEXT NOT NULL,
                dedupe TEXT
            )
            """
        )
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS flags (
                wallet TEXT PRIMARY KEY,
                flagged_at INTEGER NOT NULL,
                attempted_total INTEGER NOT NULL,
                trigger_amount INTEGER NOT NULL,
                reason TEXT NOT NULL
            )
            """
        )
        self._db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS attempts_dedupe ON attempts(dedupe) WHERE dedupe IS NOT NULL"
        )
        self._db.execute(
            """
            CREATE TABLE IF NOT EXISTS relayer_cursor (
                source TEXT PRIMARY KEY,
                settled_through INTEGER NOT NULL
            )
            """
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def is_flagged(self, wallet: str) -> bool:
        with self._lock:
            row = self._db.execute("SELECT 1 FROM flags WHERE wallet = ?", (wallet,)).fetchone()
            return row is not None

    def flag_record(self, wallet: str) -> FlagRecord | None:
        with self._lock:
            row = self._db.execute(
                "SELECT wallet, flagged_at, attempted_total, trigger_amount, reason FROM flags WHERE wallet = ?",
                (wallet,),
            ).fetchone()
            if row is None:
                return None
            return FlagRecord(*row)

    def rolling_total(self, wallet: str, now: int | None = None) -> int:
        now = int(time.time() if now is None else now)
        cutoff = now - WINDOW_SECONDS
        with self._lock:
            row = self._db.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM attempts WHERE wallet = ? AND ts > ?",
                (wallet, cutoff),
            ).fetchone()
            return int(row[0])

    def record_attempt(
        self,
        wallet: str,
        amount: int,
        *,
        ts: int | None = None,
        outcome: str = "attempted",
        reason: str = "",
        dedupe: str | None = None,
    ) -> FlagRecord | None:
        """Record an attempt and flag the wallet if the rolling hour exceeds the cap."""
        if amount < 0:
            raise ValueError("amount must be non-negative")
        now = int(time.time() if ts is None else ts)
        with self._lock:
            if dedupe:
                existing = self._db.execute(
                    "SELECT 1 FROM attempts WHERE dedupe = ?", (dedupe,)
                ).fetchone()
                if existing:
                    return self.flag_record(wallet)
            try:
                self._db.execute(
                    "INSERT INTO attempts(wallet, amount, ts, outcome, reason, dedupe) VALUES (?, ?, ?, ?, ?, ?)",
                    (wallet, int(amount), now, outcome, reason, dedupe),
                )
            except sqlite3.IntegrityError:
                return self.flag_record(wallet)
            total = self.rolling_total(wallet, now)
            flagged = None
            if amount > self.hourly_cap or total > self.hourly_cap:
                flag_reason = reason or (
                    "single attempt exceeds $10"
                    if amount > self.hourly_cap
                    else "cumulative attempts exceed $10 in one hour"
                )
                flagged = self._flag(wallet, now, total, amount, flag_reason)
            self._db.commit()
            if self.is_flagged(wallet) and flagged is None:
                return self.flag_record(wallet)
            return flagged

    def _flag(
        self, wallet: str, ts: int, attempted_total: int, trigger_amount: int, reason: str
    ) -> FlagRecord:
        self._db.execute(
            """
            INSERT INTO flags(wallet, flagged_at, attempted_total, trigger_amount, reason)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(wallet) DO UPDATE SET
                flagged_at = excluded.flagged_at,
                attempted_total = excluded.attempted_total,
                trigger_amount = excluded.trigger_amount,
                reason = excluded.reason
            """,
            (wallet, ts, attempted_total, trigger_amount, reason),
        )
        record = FlagRecord(wallet, ts, attempted_total, trigger_amount, reason)
        alert = {
            "severity": "critical",
            "code": "wallet-flagged",
            "wallet": wallet,
            "timestamp": ts,
            "attempted_total": attempted_total,
            "trigger_amount": trigger_amount,
            "reason": reason,
        }
        log.critical("wallet flagged: %s", json.dumps(alert, sort_keys=True))
        return record

    def clear(self, wallet: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM flags WHERE wallet = ?", (wallet,))
            self._db.commit()

    def flagged_wallets(self) -> list[FlagRecord]:
        with self._lock:
            rows = self._db.execute(
                "SELECT wallet, flagged_at, attempted_total, trigger_amount, reason FROM flags"
            ).fetchall()
            return [FlagRecord(*row) for row in rows]

    def assert_allowed(self, wallet: str) -> None:
        record = self.flag_record(wallet)
        if record is not None:
            raise PermissionError(
                f"wallet {wallet} is flagged: {record.reason} "
                f"(attempted {record.attempted_total} at {record.flagged_at})"
            )

    def relayer_cursor(self, source: str) -> int:
        """Last nonce such that every nonce through it is settled, or -1."""
        with self._lock:
            row = self._db.execute(
                "SELECT settled_through FROM relayer_cursor WHERE source = ?", (source,)
            ).fetchone()
            return int(row[0]) if row is not None else -1

    def set_relayer_cursor(self, source: str, settled_through: int) -> None:
        with self._lock:
            self._db.execute(
                """
                INSERT INTO relayer_cursor(source, settled_through) VALUES (?, ?)
                ON CONFLICT(source) DO UPDATE SET settled_through = excluded.settled_through
                """,
                (source, int(settled_through)),
            )
            self._db.commit()
