"""Local, conservative OpenAI spending ledger for this project's own calls.

The key is shared with other work, so an account total is optional. A call whose
cost is unknown counts at its reserved maximum, never as zero.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
import os
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfo

# In a hub stage, paid calls made here (the voice) count against the hub's budget for this project.
LEDGER = (Path(os.environ["HUB_STATE"]) / "spending" / f"{os.environ['HUB_PROJECT']}.sqlite"
          if os.environ.get("HUB") else Path("state/model_usage.sqlite"))
LIMIT_CENTS = 15000
WARN_CENTS = 10500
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


def charge_cents(amount_cents: int, exact_usd: str | None) -> Decimal:
    return Decimal(amount_cents) if exact_usd is None else Decimal(exact_usd) * 100


class Ledger:
    def __init__(self, path: Path = LEDGER):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.db.execute("PRAGMA busy_timeout=30000")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS charges (
                id TEXT PRIMARY KEY, month TEXT NOT NULL, category TEXT NOT NULL,
                amount_cents INTEGER, recorded_at TEXT NOT NULL,
                covered INTEGER NOT NULL DEFAULT 0,
                ceiling_cents INTEGER,
                exact_usd TEXT
            );
            CREATE TABLE IF NOT EXISTS snapshots (
                month TEXT PRIMARY KEY, external_cents INTEGER NOT NULL,
                observed_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS reservations (
                id TEXT PRIMARY KEY, month TEXT NOT NULL,
                ceiling_cents INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS spending_holds (
                event_id TEXT PRIMARY KEY, month TEXT NOT NULL,
                reason TEXT NOT NULL, cleared INTEGER NOT NULL DEFAULT 0
            );
        """)
        # Earlier offline ledgers had no coverage marker. Preserve every actual
        # as uncovered rather than trusting a timestamp-based old snapshot.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            columns = {row[1] for row in self.db.execute("PRAGMA table_info(charges)")}
            if "covered" not in columns:
                self.db.execute("ALTER TABLE charges ADD COLUMN covered INTEGER NOT NULL DEFAULT 0")
            if "ceiling_cents" not in columns:
                self.db.execute("ALTER TABLE charges ADD COLUMN ceiling_cents INTEGER")
            if "exact_usd" not in columns:
                self.db.execute("ALTER TABLE charges ADD COLUMN exact_usd TEXT")
            self.db.execute("COMMIT")
        except BaseException:
            self.db.close()
            raise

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
            row = self.db.execute("SELECT month, category, amount_cents, ceiling_cents "
                                  "FROM charges WHERE id=?",
                                  (event_id,)).fetchone()
            if row is None:
                if self.db.execute("SELECT 1 FROM reservations WHERE id=?", (event_id,)).fetchone():
                    raise ValueError("Cannot import a pending reservation as a separate charge")
                self.db.execute("INSERT INTO charges (id, month, category, amount_cents, recorded_at) "
                                "VALUES (?, ?, ?, ?, ?)",
                                (event_id, month, category, amount, now_iso()))
            elif row[:2] != (month, category) or (row[2] is not None and row[2] != amount):
                raise ValueError("Conflicting charge replay")
            elif row[2] is None and amount is not None:
                self.db.execute("UPDATE charges SET amount_cents=?, recorded_at=? WHERE id=?",
                                (amount, now_iso(), event_id))
                if row[3] is None and category in ("production", "retry"):
                    self.db.execute("INSERT OR IGNORE INTO spending_holds (event_id, month, reason) "
                                    "VALUES (?, ?, 'ceiling_unverified')", (event_id, month))
                elif row[3] is not None and amount > row[3]:
                    self.db.execute("INSERT OR IGNORE INTO spending_holds (event_id, month, reason) "
                                    "VALUES (?, ?, 'actual_exceeded_ceiling')", (event_id, month))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def reconcile(self, month: str, external_usd: str,
                  covered_event_ids: tuple[str, ...] = ()) -> None:
        """Import a proven account total and name exactly the charges it covers.

        Repeating an unchanged balance cannot extend its coverage. Uncovered
        local charges always add to the account total, even if recorded earlier.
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
            if len(set(covered_event_ids)) != len(covered_event_ids):
                raise ValueError("Duplicate covered event")
            newly_covered = 0
            for event_id in covered_event_ids:
                charge = self.db.execute("SELECT month, amount_cents, covered, exact_usd FROM charges WHERE id=?",
                                         (event_id,)).fetchone()
                if charge is None or charge[0] != month or charge[1] is None:
                    raise ValueError("Coverage must name a known priced charge in this month")
                if row and external == row[0] and not charge[2]:
                    raise ValueError("Unchanged snapshot cannot cover a new charge")
                if not charge[2]:
                    newly_covered += charge_cents(charge[1], charge[3])
            if row and external - row[0] < newly_covered:
                raise ValueError("New account total does not cover named charges")
            if covered_event_ids:
                self.db.executemany("UPDATE charges SET covered=1 WHERE id=?",
                                    [(event_id,) for event_id in covered_event_ids])
            covered_total = sum(charge_cents(*charge) for charge in self.db.execute(
                "SELECT amount_cents, exact_usd FROM charges WHERE month=? AND covered=1", (month,)))
            if external < covered_total:
                raise ValueError("Account total cannot be below covered charges")
            if row is None or external > row[0]:
                self.db.execute("INSERT OR REPLACE INTO snapshots VALUES (?, ?, ?)",
                                (month, external, now_iso()))
                if row:
                    self.db.execute("UPDATE spending_holds SET cleared=1 WHERE month=? "
                                    "AND event_id IN (SELECT id FROM charges WHERE covered=1 "
                                    "AND amount_cents IS NOT NULL)", (month,))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def reserve(self, event_id: str, month: str, maximum_usd: str) -> bool:
        """Atomically reserve once; False means an existing caller owns the ID."""
        if not event_id or not valid_month(month) or month != month_now():
            raise SpendingUnavailable("invalid_or_inactive_month")
        ceiling = cents(maximum_usd)
        if ceiling == 0:
            raise SpendingUnavailable("unknown_or_zero_ceiling")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            settled = self.db.execute("SELECT 1 FROM charges WHERE id=?", (event_id,)).fetchone()
            if settled:
                raise SpendingUnavailable("already_settled")
            prior = self.db.execute("SELECT month, ceiling_cents FROM reservations WHERE id=?",
                                    (event_id,)).fetchone()
            if prior:
                if prior != (month, ceiling):
                    raise ValueError("Conflicting reservation replay")
                self.db.execute("COMMIT")
                return False
            snapshot = self.db.execute("SELECT external_cents FROM snapshots WHERE month=?",
                                       (month,)).fetchone()
            hold = self.db.execute("SELECT 1 FROM spending_holds WHERE month=? AND cleared=0 LIMIT 1",
                                   (month,)).fetchone()
            if hold:
                raise SpendingUnavailable("spending_hold")
            unknown = self.db.execute("SELECT 1 FROM charges WHERE month=? AND amount_cents IS NULL "
                                      "AND ceiling_cents IS NULL LIMIT 1",
                                      (month,)).fetchone()
            if unknown:
                raise SpendingUnavailable("unknown_cost")
            uncovered = sum(charge_cents(*charge) for charge in self.db.execute(
                "SELECT COALESCE(amount_cents, ceiling_cents), exact_usd FROM charges "
                "WHERE month=? AND covered=0", (month,)))
            pending = self.db.execute("SELECT COALESCE(SUM(ceiling_cents), 0) FROM reservations "
                                      "WHERE month=?", (month,)).fetchone()[0]
            total = (snapshot[0] if snapshot else 0) + uncovered + pending + ceiling
            if total > LIMIT_CENTS:
                raise SpendingUnavailable("monthly_api_cutoff")
            if total > WARN_CENTS:
                print(f"WARNING: API spend with reservations is ${total / 100:.2f} "
                      f"of ${LIMIT_CENTS / 100:.0f} this month", file=sys.stderr)
            self.db.execute("INSERT INTO reservations VALUES (?, ?, ?)", (event_id, month, ceiling))
            self.db.execute("COMMIT")
            return True
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def settle(self, event_id: str, month: str, category: str, amount_usd: str | None,
               *, exact_usd: str | None = None) -> None:
        """Record an attempted call once, including retries and unknown costs."""
        if category not in CATEGORIES or not valid_month(month):
            raise ValueError("Invalid settlement")
        amount = None if amount_usd is None else cents(amount_usd)
        if exact_usd is not None:
            exact = Decimal(exact_usd)
            if (not exact.is_finite() or exact < 0
                    or (exact * 100).to_integral_value(rounding=ROUND_CEILING) != amount):
                raise ValueError("Exact charge must agree with rounded ledger amount")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT month, ceiling_cents FROM reservations WHERE id=?",
                                  (event_id,)).fetchone()
            if row is None or row[0] != month:
                raise SpendingUnavailable("missing_reservation")
            self.db.execute("INSERT INTO charges "
                            "(id, month, category, amount_cents, recorded_at, ceiling_cents, exact_usd) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (event_id, month, category, amount, now_iso(), row[1], exact_usd))
            if amount is not None and amount > row[1]:
                self.db.execute("INSERT INTO spending_holds (event_id, month, reason) "
                                "VALUES (?, ?, 'actual_exceeded_ceiling')", (event_id, month))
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
