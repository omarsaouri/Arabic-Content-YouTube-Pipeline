"""Local, conservative OpenAI spending ledger for all channel work.

This is an accounting gate, not an API client. A verified shared account usage
snapshot and a supported authenticated caller are required before any API spend.
The default pipeline has neither, and therefore cannot invoke the paid route.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

LEDGER = Path("state/model_usage.sqlite")
LIMIT_CENTS = 15000
CATEGORIES = ("setup", "production", "retry", "other")


class SpendingUnavailable(RuntimeError):
    pass


def cents(value: str) -> int:
    """Accept exact cent amounts; never silently round an unknown charge down."""
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("Invalid charge") from exc
    if not amount.is_finite() or amount < 0 or amount * 100 != (amount * 100).to_integral_value():
        raise ValueError("Charge must be nonnegative and exact to a cent")
    return int(amount * 100)


def month_now() -> str:
    return datetime.now(ZoneInfo("Africa/Casablanca")).strftime("%Y-%m")


class Ledger:
    def __init__(self, path: Path = LEDGER):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.db.execute("PRAGMA busy_timeout=30000")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS charges (
                id TEXT PRIMARY KEY, month TEXT NOT NULL, category TEXT NOT NULL,
                amount_cents INTEGER, recorded_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS snapshots (
                month TEXT PRIMARY KEY, external_cents INTEGER NOT NULL,
                observed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reservations (
                id TEXT PRIMARY KEY, month TEXT NOT NULL,
                ceiling_cents INTEGER NOT NULL
            );
        """)

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> Ledger:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def record_charge(self, event_id: str, month: str, category: str,
                      amount_usd: str | None) -> None:
        """Idempotent actual charge import. None means cost is unknown and blocks spend."""
        if not event_id or category not in CATEGORIES or not valid_month(month):
            raise ValueError("Invalid charge identity")
        amount = None if amount_usd is None else cents(amount_usd)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT month, category, amount_cents FROM charges WHERE id=?",
                                  (event_id,)).fetchone()
            if row is None:
                self.db.execute("INSERT INTO charges VALUES (?, ?, ?, ?, ?)",
                                (event_id, month, category, amount, now_iso()))
            elif row[:2] != (month, category) or (row[2] is not None and row[2] != amount):
                raise ValueError("Conflicting charge replay")
            elif row[2] is None and amount is not None:
                self.db.execute("UPDATE charges SET amount_cents=?, recorded_at=? WHERE id=?",
                                (amount, now_iso(), event_id))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def reconcile(self, month: str, external_usd: str) -> None:
        """Import an authoritative account total covering all work through now.

        Never decrease a prior snapshot. Charges recorded afterward add on top of
        this total, conservatively, until the next account reconciliation.
        """
        if not valid_month(month):
            raise ValueError("Invalid month")
        external = cents(external_usd)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT external_cents FROM snapshots WHERE month=?",
                                  (month,)).fetchone()
            if row and external < row[0]:
                raise ValueError("Account total cannot decrease")
            known = self.db.execute("SELECT COALESCE(SUM(amount_cents), 0) FROM charges "
                                    "WHERE month=?", (month,)).fetchone()[0]
            if external < known:
                raise ValueError("Account total cannot be below recorded charges")
            self.db.execute("INSERT OR REPLACE INTO snapshots VALUES (?, ?, ?)",
                            (month, external, now_iso()))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def reserve(self, event_id: str, month: str, maximum_usd: str) -> None:
        """Atomically reserve a known upper bound for one possible API call."""
        if not event_id or not valid_month(month) or month != month_now():
            raise SpendingUnavailable("invalid_or_inactive_month")
        ceiling = cents(maximum_usd)
        if ceiling == 0:
            raise SpendingUnavailable("unknown_or_zero_ceiling")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            prior = self.db.execute("SELECT month, ceiling_cents FROM reservations WHERE id=?",
                                    (event_id,)).fetchone()
            if prior:
                if prior != (month, ceiling):
                    raise ValueError("Conflicting reservation replay")
                self.db.execute("COMMIT")
                return
            snapshot = self.db.execute("SELECT external_cents, observed_at FROM snapshots WHERE month=?",
                                       (month,)).fetchone()
            if snapshot is None:
                raise SpendingUnavailable("account_total_unverified")
            unknown = self.db.execute("SELECT 1 FROM charges WHERE month=? AND amount_cents IS NULL LIMIT 1",
                                      (month,)).fetchone()
            if unknown:
                raise SpendingUnavailable("unknown_cost")
            later = self.db.execute("SELECT COALESCE(SUM(amount_cents), 0) FROM charges "
                                    "WHERE month=? AND recorded_at>?", (month, snapshot[1])).fetchone()[0]
            pending = self.db.execute("SELECT COALESCE(SUM(ceiling_cents), 0) FROM reservations "
                                      "WHERE month=?", (month,)).fetchone()[0]
            if snapshot[0] + later + pending + ceiling > LIMIT_CENTS:
                raise SpendingUnavailable("monthly_api_cutoff")
            self.db.execute("INSERT INTO reservations VALUES (?, ?, ?)", (event_id, month, ceiling))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def settle(self, event_id: str, month: str, category: str, amount_usd: str | None) -> None:
        """Record an attempted call once, including retries and unknown costs."""
        if category not in CATEGORIES or not valid_month(month):
            raise ValueError("Invalid settlement")
        amount = None if amount_usd is None else cents(amount_usd)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT month, ceiling_cents FROM reservations WHERE id=?",
                                  (event_id,)).fetchone()
            if row is None or row[0] != month:
                raise SpendingUnavailable("missing_reservation")
            self.db.execute("INSERT INTO charges VALUES (?, ?, ?, ?, ?)",
                            (event_id, month, category, amount, now_iso()))
            self.db.execute("DELETE FROM reservations WHERE id=?", (event_id,))
            self.db.execute("COMMIT")
            if amount is not None and amount > row[1]:
                raise SpendingUnavailable("actual_exceeded_ceiling")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise


def valid_month(month: str) -> bool:
    try:
        return datetime.strptime(month, "%Y-%m").strftime("%Y-%m") == month
    except (TypeError, ValueError):
        return False


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
