from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import critique_script
import models
import openai_metered
from accounts import Ledger, month_now
from config import OPENAI_MAX_OUTPUT_TOKENS, OPENAI_MODEL


KEY = "sk-fixture-secret"


class MeteredResponses(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.env = self.work / ".env"
        self.env.write_text(f"export OPENAI_API_KEY='{KEY}' # fixture only\n")
        self.ledger_path = self.work / "usage.sqlite"
        self.month = month_now()
        self.requests = []
        self.subscriptions = []
        self.model_info = {"id": OPENAI_MODEL, "object": "model"}
        self.http_status = 200
        self.response = {
            "model": OPENAI_MODEL,
            "status": "completed",
            "service_tier": "default",
            "usage": {"input_tokens": 1000, "output_tokens": 100,
                      "input_tokens_details": {"cached_tokens": 500}, "total_tokens": 1100},
            "output": [{"type": "message", "content": [{"type": "output_text", "text": '{"ok":true}'}]}],
        }
        for fixture in (
            patch.object(models, "WORK", self.work),
            patch.object(critique_script, "WORK", self.work),
            patch.object(models, "_DOTENV_PATH", self.env),
            patch.object(models, "_LEDGER_PATH", self.ledger_path),
            patch.object(models, "attempt", side_effect=self.limited),
            patch.object(openai_metered, "HTTPSConnection", side_effect=self.connection),
            patch.dict(os.environ, OPENAI_API_KEY="sk-inherited-fixture"),
        ):
            fixture.start()
            self.addCleanup(fixture.stop)

    def limited(self, provider, *args):
        self.subscriptions.append(provider)
        raise models.ModelError("limit")

    def connection(self, host, *, timeout):
        self.assertEqual(host, "api.openai.com")
        self.assertGreater(timeout, 0)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def request(self, method, path, body, headers):
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertNotIn(KEY, os.environ.values())
        self.requests.append(method)
        if method == "GET":
            self.assertIsNone(body)
            self.assertEqual(path, f"/v1/models/{OPENAI_MODEL}")
            self.next_response = self.model_info
            return
        self.assertEqual((method, path), ("POST", "/v1/responses"))
        request = json.loads(body)
        self.assertEqual(request["model"], OPENAI_MODEL)
        self.assertEqual(request["max_output_tokens"], OPENAI_MAX_OUTPUT_TOKENS)
        self.assertEqual(request["text"], {"format": {"type": "json_object"}})
        self.assertFalse(request["store"])
        self.assertNotIn(KEY, body)
        with Ledger(self.ledger_path) as ledger:
            self.assertEqual(ledger.db.execute("SELECT ceiling_cents FROM reservations").fetchall(), [(81,)])
        self.next_response = self.response

    @property
    def status(self):
        return self.http_status

    def getresponse(self):
        return self

    def read(self):
        if isinstance(self.next_response, Exception):
            raise self.next_response
        return json.dumps(self.next_response).encode()

    def fund(self, total="10.00"):
        with Ledger(self.ledger_path) as ledger:
            ledger.reconcile(self.month, total)

    def charges(self):
        with Ledger(self.ledger_path) as ledger:
            self.assertEqual(ledger.db.execute("SELECT COUNT(*) FROM reservations").fetchone(), (0,))
            return ledger.db.execute("SELECT category, amount_cents, exact_usd FROM charges").fetchall()

    def test_claude_writer_routes_only_limited_codex_to_metered_judge(self):
        self.fund()
        (self.work / "writer.txt").write_text("claude")
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(critique_script.judge("fixture prompt"), {"ok": True})
        self.assertIn("provider=openai-api", output.getvalue())
        self.assertNotIn(KEY, output.getvalue())
        self.assertEqual(self.subscriptions, ["codex"])
        self.assertEqual(self.requests, ["GET", "POST"])
        self.assertEqual(self.charges(), [("production", 1, "0.002875")])
        # A true account snapshot can cover the precise amount of this charge.
        with Ledger(self.ledger_path) as ledger:
            event_id, = ledger.db.execute("SELECT id FROM charges").fetchone()
            ledger.reconcile(self.month, "10.01", (event_id,))

    def test_paid_route_never_judges_an_openai_writer(self):
        for writer, eligible in (("codex", "claude"), ("openai-api", "claude")):
            with self.subTest(writer=writer):
                self.subscriptions.clear()
                (self.work / "writer.txt").write_text(writer)
                with self.assertRaisesRegex(models.ModelError, "subscription_model_attempts_exhausted"):
                    critique_script.judge("fixture prompt")
                self.assertEqual(self.subscriptions, [eligible])
        self.assertEqual(self.requests, [])

    def test_cap_refuses_generation(self):
        self.fund("149.20")
        with self.assertRaisesRegex(models.ModelError, "monthly_api_cutoff"):
            models.ask_json("fixture prompt")
        self.assertEqual(self.requests, ["GET"])
        self.assertEqual(self.charges(), [])

    def test_verification_requires_the_pinned_model(self):
        self.fund()
        self.model_info["id"] = "unexpected-model"
        with self.assertRaisesRegex(models.ModelError, "paid_api_adapter_unverified"):
            models.ask_json("fixture prompt")
        self.assertEqual(self.requests, ["GET"])
        self.assertEqual(self.charges(), [])

    def test_inherited_key_does_not_activate_route(self):
        self.env.unlink()
        with self.assertRaisesRegex(models.ModelError, "paid_api_adapter_unverified"):
            models.ask_json("fixture prompt")
        self.assertEqual(self.requests, [])

    def test_access_check_uses_only_model_metadata(self):
        with redirect_stdout(io.StringIO()) as log:
            self.assertEqual(openai_metered.check_model_access(self.env), 0)
        self.assertIn(f"PASS: OpenAI model access ({OPENAI_MODEL})", log.getvalue())
        self.assertEqual(self.requests, ["GET"])
        self.assertFalse(self.ledger_path.exists())

    def test_access_check_reports_sanitized_failures(self):
        for status, expected in (
            (401, "OpenAI rejected the key"),
            (403, "pinned model is not accessible"),
            (404, "pinned model is not accessible"),
            (503, "OpenAI model lookup failed"),
            (200, "network or TLS failure"),
        ):
            with self.subTest(status=status), redirect_stdout(io.StringIO()) as log:
                self.http_status = status
                self.model_info = OSError(KEY)
                self.assertEqual(openai_metered.check_model_access(self.env), 1)
                self.assertIn(expected, log.getvalue())
                self.assertNotIn(KEY, log.getvalue())
        self.assertEqual(self.requests, ["GET"] * 5)
        self.env.unlink()
        with redirect_stdout(io.StringIO()) as log:
            self.assertEqual(openai_metered.check_model_access(self.env), 1)
        self.assertIn("missing or invalid OPENAI_API_KEY", log.getvalue())
        self.assertEqual(self.requests, ["GET"] * 5)

    def test_judge_cli_exits_with_snapshot_fix_without_generation(self):
        (self.work / "writer.txt").write_text("claude")
        for filename in ("script.json", "idea.json"):
            (self.work / filename).write_text("{}")
        with patch.object(critique_script.sys, "argv", ["critique_script.py"]):
            with self.assertRaises(SystemExit) as exit_result:
                critique_script.cli()
        self.assertEqual(exit_result.exception.code,
                         "FAIL: account_total_unverified: record this month's OpenAI total")
        self.assertEqual(self.requests, ["GET"])
        self.assertEqual(self.charges(), [])
        self.assertFalse((self.work / "script_critique.json").exists())

    def test_research_fails_closed_without_a_priced_tool_route(self):
        with self.assertRaisesRegex(models.ModelError, "paid_api_research_unmetered"):
            models.ask_json("fixture prompt", research=True)
        self.assertEqual(self.requests, [])

    def test_missing_usage_blocks_repeat_generation(self):
        self.fund()
        self.response.pop("usage")
        with self.assertRaisesRegex(models.ModelError, "paid_api_cost_unknown"):
            models.ask_json("fixture prompt")
        with self.assertRaisesRegex(models.ModelError, "^unknown_cost$"):
            models.ask_json("fixture prompt")
        self.assertEqual(self.requests.count("POST"), 1)
        self.assertEqual(self.charges(), [("production", None, None)])

    def test_ambiguous_transport_error_is_sanitized_and_counted_once(self):
        self.fund()
        self.response = OSError(KEY)
        with redirect_stderr(io.StringIO()) as log, patch("models.subprocess.run") as subprocess_run:
            with self.assertRaisesRegex(models.ModelError, "paid_api_attempt_unknown_cost") as error:
                models.ask_json("fixture prompt")
        subprocess_run.assert_not_called()
        self.assertNotIn(KEY, log.getvalue() + str(error.exception))
        self.assertEqual(self.requests.count("POST"), 1)
        self.assertEqual(self.charges(), [("production", None, None)])

    def test_invalid_output_is_charged_without_returning_content(self):
        self.fund()
        self.response["output"][0]["content"][0]["text"] = json.dumps({"bad": KEY})
        with self.assertRaisesRegex(models.ModelError, "invalid_paid_api_payload") as error:
            models.ask_json("fixture prompt")
        self.assertNotIn(KEY, str(error.exception))
        self.assertEqual(self.charges(), [("production", 1, "0.002875")])
