"""Offline account accounting tests. No provider or network calls."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import unittest

from accounts import Ledger, SpendingUnavailable, month_now


class AccountLedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "usage.sqlite"
        self.month = month_now()

    def test_setup_retry_production_and_idempotent_replay(self) -> None:
        with Ledger(self.path) as ledger:
            ledger.record_charge("setup-1", self.month, "setup", "1.00")
            ledger.record_charge("setup-1", self.month, "setup", "1.00")
            ledger.reconcile(self.month, "149.00", ("setup-1",))
            self.assertTrue(ledger.reserve("production-1", self.month, "0.50"))
            self.assertFalse(ledger.reserve("production-1", self.month, "0.50"))
            ledger.settle("production-1", self.month, "production", "0.40")
            with self.assertRaisesRegex(SpendingUnavailable, "already_settled"):
                ledger.reserve("production-1", self.month, "0.50")
            ledger.reserve("retry-1", self.month, "0.50")
            ledger.settle("retry-1", self.month, "retry", "0.40")
            with self.assertRaisesRegex(SpendingUnavailable, "monthly_api_cutoff"):
                ledger.reserve("extra", self.month, "0.21")
            with self.assertRaises(ValueError):
                ledger.record_charge("setup-1", self.month, "setup", "2.00")

    def test_unknown_cost_counts_at_maximum_and_snapshot_is_optional(self) -> None:
        with Ledger(self.path) as ledger:
            self.assertTrue(ledger.reserve("no-snapshot", self.month, "1.00"))
            ledger.settle("no-snapshot", self.month, "production", "0.10")
            ledger.record_charge("unpriced", self.month, "setup", None)
            ledger.reconcile(self.month, "0.00")
            with self.assertRaisesRegex(SpendingUnavailable, "unknown_cost"):
                ledger.reserve("call", self.month, "1.00")
            ledger.record_charge("unpriced", self.month, "setup", "0.50")
            ledger.reserve("call", self.month, "1.00")
            ledger.settle("call", self.month, "production", None)
            # An unpriced call counts at its $1.00 maximum: 0.10 + 0.50 + 1.00 used.
            with self.assertRaisesRegex(SpendingUnavailable, "monthly_api_cutoff"):
                ledger.reserve("next", self.month, "148.41")
            self.assertTrue(ledger.reserve("next", self.month, "148.40"))

    def test_cutoff_and_concurrent_reservations(self) -> None:
        with Ledger(self.path) as ledger:
            ledger.reconcile(self.month, "149.00")

        def reserve(number: int) -> bool:
            with Ledger(self.path) as ledger:
                try:
                    ledger.reserve(f"parallel-{number}", self.month, "0.60")
                    return True
                except SpendingUnavailable:
                    return False

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(reserve, range(8)))
        self.assertEqual(sum(results), 1)
        with Ledger(self.path) as ledger:
            with self.assertRaises(ValueError):
                ledger.reconcile(self.month, "148.00")
            with self.assertRaises(ValueError):
                ledger.record_charge("bad", self.month, "retry", "0.001")

    def test_over_ceiling_records_actual_and_refuses_more(self) -> None:
        with Ledger(self.path) as ledger:
            ledger.reconcile(self.month, "149.00")
            ledger.reserve("call", self.month, "0.50")
            with self.assertRaisesRegex(SpendingUnavailable, "actual_exceeded_ceiling"):
                ledger.settle("call", self.month, "production", "1.10")
            with self.assertRaisesRegex(SpendingUnavailable, "spending_hold"):
                ledger.reserve("next", self.month, "0.01")

    def test_stale_snapshot_replay_does_not_cover_retry(self) -> None:
        with Ledger(self.path) as ledger:
            ledger.reconcile(self.month, "149.00")
            ledger.record_charge("retry", self.month, "retry", "1.00")
            ledger.reconcile(self.month, "149.00")
            with self.assertRaisesRegex(SpendingUnavailable, "monthly_api_cutoff"):
                ledger.reserve("new", self.month, "1.00")
            with self.assertRaisesRegex(ValueError, "Unchanged snapshot"):
                ledger.reconcile(self.month, "149.00", ("retry",))
            ledger.reconcile(self.month, "150.00", ("retry",))
            with self.assertRaisesRegex(SpendingUnavailable, "monthly_api_cutoff"):
                ledger.reserve("new", self.month, "0.01")

    def test_overrun_hold_persists_until_proven_reconciliation(self) -> None:
        with Ledger(self.path) as ledger:
            ledger.reconcile(self.month, "10.00")
            ledger.reserve("over", self.month, "0.50")
            with self.assertRaisesRegex(SpendingUnavailable, "actual_exceeded_ceiling"):
                ledger.settle("over", self.month, "production", "1.00")
        with Ledger(self.path) as ledger:
            ledger.reconcile(self.month, "10.00")
            with self.assertRaisesRegex(SpendingUnavailable, "spending_hold"):
                ledger.reserve("new", self.month, "1.00")
            with self.assertRaisesRegex(ValueError, "does not cover"):
                ledger.reconcile(self.month, "10.01", ("over",))
            with self.assertRaisesRegex(SpendingUnavailable, "spending_hold"):
                ledger.reserve("new", self.month, "1.00")
            ledger.reconcile(self.month, "11.00", ("over",))
            self.assertTrue(ledger.reserve("new", self.month, "1.00"))

    def test_concurrent_same_id_has_one_new_authorization(self) -> None:
        with Ledger(self.path) as ledger:
            ledger.reconcile(self.month, "1.00")

        def reserve(_: int) -> bool:
            with Ledger(self.path) as ledger:
                return ledger.reserve("same-event", self.month, "1.00")

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(list(pool.map(reserve, range(8))).count(True), 1)
        with Ledger(self.path) as ledger:
            ledger.settle("same-event", self.month, "production", "0.75")
            with self.assertRaisesRegex(SpendingUnavailable, "already_settled"):
                ledger.reserve("same-event", self.month, "1.00")

    def test_old_ledger_migrates_without_losing_uncovered_charge(self) -> None:
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE charges (id TEXT PRIMARY KEY, month TEXT, category TEXT, "
                       "amount_cents INTEGER, recorded_at TEXT)")
            db.execute("INSERT INTO charges VALUES (?, ?, ?, ?, ?)",
                       ("late-retry", self.month, "retry", 100, "2026-12-22T01:00:00+00:00"))
        with Ledger(self.path) as ledger:
            ledger.reconcile(self.month, "149.00")
            with self.assertRaisesRegex(SpendingUnavailable, "monthly_api_cutoff"):
                ledger.reserve("next", self.month, "1.00")

    def test_delayed_overrun_hold_survives_reopen_and_replay(self) -> None:
        with Ledger(self.path) as ledger:
            ledger.reconcile(self.month, "10.00")
            ledger.reserve("delayed", self.month, "0.50")
            ledger.settle("delayed", self.month, "retry", None)
            ledger.record_charge("delayed", self.month, "retry", "1.00")
        with Ledger(self.path) as ledger:
            ledger.record_charge("delayed", self.month, "retry", "1.00")
            with self.assertRaisesRegex(SpendingUnavailable, "spending_hold"):
                ledger.reserve("next", self.month, "0.10")
            ledger.reconcile(self.month, "10.00")
            with self.assertRaisesRegex(SpendingUnavailable, "spending_hold"):
                ledger.reserve("next", self.month, "0.10")
            ledger.reconcile(self.month, "11.00", ("delayed",))
            self.assertTrue(ledger.reserve("next", self.month, "0.10"))

    def test_old_unknown_settlement_without_ceiling_stays_on_hold(self) -> None:
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE charges (id TEXT PRIMARY KEY, month TEXT, category TEXT, "
                       "amount_cents INTEGER, recorded_at TEXT)")
            db.execute("INSERT INTO charges VALUES (?, ?, ?, ?, ?)",
                       ("old-unknown", self.month, "retry", None, "2026-12-22T01:00:00+00:00"))
        with Ledger(self.path) as ledger:
            ledger.reconcile(self.month, "10.00")
            ledger.record_charge("old-unknown", self.month, "retry", "1.00")
            with self.assertRaisesRegex(SpendingUnavailable, "spending_hold"):
                ledger.reserve("new", self.month, "0.10")
