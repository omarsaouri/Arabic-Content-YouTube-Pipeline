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


class Models(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        for p in (patch.object(models, "WORK", Path(tmp.name)), patch("models.time.sleep")):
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
