"""Offline account accounting tests. No provider or network calls."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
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
            ledger.reconcile(self.month, "149.00")
            ledger.reserve("production-1", self.month, "0.50")
            ledger.reserve("production-1", self.month, "0.50")
            ledger.settle("production-1", self.month, "production", "0.40")
            ledger.reserve("retry-1", self.month, "0.50")
            ledger.settle("retry-1", self.month, "retry", "0.40")
            with self.assertRaisesRegex(SpendingUnavailable, "monthly_api_cutoff"):
                ledger.reserve("extra", self.month, "0.21")
            with self.assertRaises(ValueError):
                ledger.record_charge("setup-1", self.month, "setup", "2.00")

    def test_unknown_cost_and_missing_snapshot_fail_closed(self) -> None:
        with Ledger(self.path) as ledger:
            with self.assertRaisesRegex(SpendingUnavailable, "account_total_unverified"):
                ledger.reserve("call", self.month, "1.00")
            ledger.record_charge("unpriced", self.month, "setup", None)
            ledger.reconcile(self.month, "0.00")
            with self.assertRaisesRegex(SpendingUnavailable, "unknown_cost"):
                ledger.reserve("call", self.month, "1.00")
            ledger.record_charge("unpriced", self.month, "setup", "0.50")
            ledger.reserve("call", self.month, "1.00")
            ledger.settle("call", self.month, "production", None)
            with self.assertRaisesRegex(SpendingUnavailable, "unknown_cost"):
                ledger.reserve("next", self.month, "1.00")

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
            with self.assertRaisesRegex(SpendingUnavailable, "monthly_api_cutoff"):
                ledger.reserve("next", self.month, "0.01")
