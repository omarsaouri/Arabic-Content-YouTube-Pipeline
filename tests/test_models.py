from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import models
import critique_script
from accounts import Ledger, month_now


class Models(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        for p in (patch.object(models, "WORK", Path(tmp.name)), patch("models.time.sleep"),
                  patch.object(models, "_DOTENV_PATH", Path(tmp.name) / ".env")):
            p.start()
            self.addCleanup(p.stop)
        self.calls = []
        self.errors = []
        self.auth = "claude.ai"

    def fake(self, cmd: list, **kw: object) -> subprocess.CompletedProcess:
        self.assertFalse(set(kw["env"]) & {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "NTFY_WEBHOOK_URL"})
        self.assertNotIn("fixture prompt", cmd)
        if "auth" in cmd:
            out = json.dumps(dict(authMethod=self.auth, loggedIn=True, subscriptionType="pro"))
        elif "login" in cmd:
            out = "Logged in using ChatGPT"
        else:
            self.calls.append(cmd[0])
            if self.errors:
                why = self.errors.pop(0)
                if why == "timeout":
                    raise subprocess.TimeoutExpired(cmd, 10)
                return subprocess.CompletedProcess(cmd, 1, "", why + " sensitive")
            out = json.dumps({"result": '```json\n{"ok":true}\n```'})
            if cmd[0] == "codex":
                Path(cmd[-2]).write_text('{"ok":true}')
        return subprocess.CompletedProcess(cmd, 0, out, "")

    @patch.dict(os.environ, OPENAI_API_KEY="fixture", ANTHROPIC_API_KEY="fixture", NTFY_WEBHOOK_URL="fixture")
    def test_route(self) -> None:
        with patch("models.subprocess.run", self.fake), redirect_stderr(io.StringIO()) as log:
            for self.errors, expected in [([], ["claude"]), (["network"], ["claude", "claude"]),
                                          (["429"], ["claude", "codex"]), (["401"], ["claude", "codex"])]:
                self.calls.clear()
                self.assertTrue(models.ask_json("fixture prompt", research=True)["ok"])
                self.assertEqual(self.calls, expected)
            self.errors = ["timeout"] * 4
            with self.assertRaises(models.ModelError):
                models.ask_json("fixture prompt")
            self.assertEqual(len(self.errors), 1)
            for reason in ("network", "auth", "limit", "timeout"):
                self.assertIn("failure=" + reason, log.getvalue())
            self.assertNotIn("sensitive", log.getvalue())

    def test_failure_evidence_is_kept_redacted_and_private(self) -> None:
        def fail(cmd: list, **kwargs: object) -> subprocess.CompletedProcess:
            if "auth" in cmd or "login" in cmd:
                return self.fake(cmd, **kwargs)
            return subprocess.CompletedProcess(
                cmd, 1, json.dumps({"result": "usage limit reached for a@b.com", "session_id": "x"}),
                "token " + "A" * 40)

        with patch("models.subprocess.run", side_effect=fail), redirect_stderr(io.StringIO()):
            with self.assertRaises(models.ModelError):
                models.ask_json("fixture prompt", exclude="codex")
        path = models.WORK / "model_failures.jsonl"
        row = json.loads(path.read_text().splitlines()[0])
        self.assertEqual((row["exit"], row["reason"], row["provider"]), (1, "limit", "claude"))
        self.assertIn("usage limit reached", row["stdout"])
        self.assertNotIn("a@b.com", path.read_text())
        self.assertNotIn("A" * 40, path.read_text())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_images_report_what_arrived(self) -> None:
        def draw(cmd: list, **kwargs: object) -> subprocess.CompletedProcess:
            self.assertFalse(set(kwargs["env"]) & {"OPENAI_API_KEY"})
            if "login" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "Logged in using ChatGPT", "")
            Path(cmd[cmd.index("-C") + 1], "scene0.png").write_bytes(b"x")
            return subprocess.CompletedProcess(cmd, 0, "done", "")

        with patch("models.subprocess.run", side_effect=draw):
            paths = models.make_images(["one", "two"], "style", models.WORK)
        self.assertEqual([p is not None for p in paths], [True, False])

    def test_failed_status_and_empty_output(self) -> None:
        def empty(cmd: list, **kwargs: object) -> subprocess.CompletedProcess:
            if "auth" in cmd:
                return self.fake(cmd, **kwargs)
            if "login" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "", "Logged in using an API key: sensitive")
            self.assertEqual(cmd[0], "claude")
            return subprocess.CompletedProcess(cmd, 0, "", "sensitive")

        with patch("models.subprocess.run", side_effect=empty) as cli, redirect_stderr(io.StringIO()) as log:
            with self.assertRaises(models.ModelError):
                models.ask_json("fixture prompt")
            self.assertEqual(cli.call_count, 5)
            self.assertEqual(log.getvalue().count("failure=empty"), 2)
            self.assertIn("failure=auth", log.getvalue())
            self.assertNotIn("sensitive", log.getvalue())

    def test_spend_refusal(self) -> None:
        with patch("models.subprocess.run", self.fake):
            self.auth = "api_key"
            with self.assertRaises(models.ModelError):
                models.ask_json("fixture prompt", exclude="codex")
            with patch.object(models, "SUBSCRIPTIONS", ("openai-api",)):
                with self.assertRaises(models.ModelError):
                    models.ask_json("fixture prompt")
            self.assertFalse(self.calls)

    def test_subscription_reset_returns_to_primary_on_next_call(self) -> None:
        with patch("models.subprocess.run", self.fake):
            self.errors = ["429"]
            models.ask_json("fixture prompt")
            self.assertEqual(self.calls, ["claude", "codex"])
            self.calls.clear()
            models.ask_json("fixture prompt")
            self.assertEqual(self.calls, ["claude"])

    def test_two_limits_use_fake_metered_adapter_then_reset_to_subscription(self) -> None:
        class FakeMetered:
            verified = True
            maximum_usd = "1.00"
            calls = 0

            def invoke(self, prompt: str, *, research: bool) -> dict:
                self.calls += 1
                return {"payload": {"paid": True}, "actual_usd": "1.00"}

        adapter = FakeMetered()
        ledger_path = models.WORK / "usage.sqlite"
        with Ledger(ledger_path) as ledger:
            ledger.reconcile(month_now(), "149.00")
        with (patch("models.subprocess.run", self.fake),
              patch.object(models, "_METERED_ADAPTER", adapter),
              patch.object(models, "_LEDGER_PATH", ledger_path)):
            self.errors = ["429", "429"]
            self.assertEqual(models.ask_json("fixture prompt", record_writer=True), {"paid": True})
            self.assertEqual(adapter.calls, 1)
            self.assertEqual((models.WORK / "writer.txt").read_text(), "openai-api")
            self.calls.clear()
            self.errors = ["429"]
            with self.assertRaisesRegex(models.ModelError, "subscription_model_attempts_exhausted"):
                models.ask_json("fixture prompt", exclude="openai-api")
            self.assertEqual(self.calls, ["claude"])
            self.calls.clear()
            self.assertEqual(models.ask_json("fixture prompt"), {"ok": True})
            self.assertEqual(self.calls, ["claude"])
            self.errors = ["429", "429"]
            with self.assertRaisesRegex(models.ModelError, "monthly_api_cutoff"):
                models.ask_json("fixture prompt")
            self.assertEqual(adapter.calls, 1)

    def test_fake_metered_overrun_persists_and_unverified_adapter_never_calls(self) -> None:
        class FakeMetered:
            verified = True
            maximum_usd = "0.50"
            calls = 0

            def invoke(self, prompt: str, *, research: bool) -> dict:
                self.calls += 1
                return {"payload": {"paid": True}, "actual_usd": "1.00"}

        adapter = FakeMetered()
        ledger_path = models.WORK / "usage.sqlite"
        with Ledger(ledger_path) as ledger:
            ledger.reconcile(month_now(), "10.00")
        with (patch("models.subprocess.run", self.fake),
              patch.object(models, "_METERED_ADAPTER", adapter),
              patch.object(models, "_LEDGER_PATH", ledger_path)):
            self.errors = ["429", "429"]
            with self.assertRaisesRegex(models.ModelError, "actual_exceeded_ceiling"):
                models.ask_json("fixture prompt")
            self.errors = ["429", "429"]
            with self.assertRaisesRegex(models.ModelError, "spending_hold"):
                models.ask_json("fixture prompt")
            self.assertEqual(adapter.calls, 1)
            adapter.verified = False
            self.errors = ["429", "429"]
            with self.assertRaisesRegex(models.ModelError, "paid_api_adapter_unverified"):
                models.ask_json("fixture prompt")
            self.assertEqual(adapter.calls, 1)

    def test_two_limits_without_registered_adapter_fail_closed(self) -> None:
        with patch("models.subprocess.run", self.fake):
            self.errors = ["429", "429"]
            with self.assertRaisesRegex(models.ModelError, "paid_api_adapter_unverified"):
                models.ask_json("fixture prompt")
            self.assertEqual(self.calls, ["claude", "codex"])

    def test_fake_metered_unpriced_response_blocks_next_attempt(self) -> None:
        class FakeMetered:
            verified = True
            maximum_usd = "1.00"

            def invoke(self, prompt: str, *, research: bool) -> dict:
                return {"payload": {"paid": True}, "actual_usd": "0.001"}

        ledger_path = models.WORK / "usage.sqlite"
        with Ledger(ledger_path) as ledger:
            ledger.reconcile(month_now(), "10.00")
        with (patch("models.subprocess.run", self.fake),
              patch.object(models, "_METERED_ADAPTER", FakeMetered()),
              patch.object(models, "_LEDGER_PATH", ledger_path)):
            self.errors = ["429", "429"]
            with self.assertRaisesRegex(models.ModelError, "paid_api_cost_unknown"):
                models.ask_json("fixture prompt")
            self.errors = ["429", "429"]
            with self.assertRaisesRegex(models.ModelError, "paid_api_cost_unknown"):
                models.ask_json("fixture prompt")
            with Ledger(ledger_path) as ledger:
                with self.assertRaisesRegex(models.SpendingUnavailable, "monthly_api_cutoff"):
                    ledger.reserve("next", month_now(), "138.01")

    def test_actual_judge_entry_after_fake_api_writer(self) -> None:
        class FakeMetered:
            verified = True
            maximum_usd = "1.00"

            def invoke(self, prompt: str, *, research: bool) -> dict:
                return {"payload": {"script": True}, "actual_usd": "0.50"}

        ledger_path = models.WORK / "usage.sqlite"
        with Ledger(ledger_path) as ledger:
            ledger.reconcile(month_now(), "10.00")
        with (patch("models.subprocess.run", self.fake),
              patch.object(models, "_METERED_ADAPTER", FakeMetered()),
              patch.object(models, "_LEDGER_PATH", ledger_path),
              patch.object(critique_script, "WORK", models.WORK)):
            self.errors = ["429", "429"]
            self.assertEqual(models.ask_json("fixture prompt", record_writer=True), {"script": True})
            self.calls.clear()
            self.assertEqual(critique_script.judge("fixture prompt"), {"ok": True})
            self.assertEqual(self.calls, ["claude"])
            self.calls.clear()
            self.errors = ["429"]
            with self.assertRaisesRegex(models.ModelError, "subscription_model_attempts_exhausted"):
                critique_script.judge("fixture prompt")
            self.assertEqual(self.calls, ["claude"])
