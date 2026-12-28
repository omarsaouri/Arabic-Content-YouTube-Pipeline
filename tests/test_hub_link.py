"""The thin link to the hub, against a stand-in hub command."""
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import models
import scenes

HUB = '''#!/bin/sh
cd "$(dirname "$0")"
echo "$@" >> args; cat > prompt
[ -f stderr ] && { cat stderr >&2; exit "$(cat code)"; }
cat stdout
'''


class HubLink(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        hub = self.root / "hub"
        hub.write_text(HUB)
        hub.chmod(0o700)
        for p in (patch.object(models, "HUB", str(hub)), patch.object(models, "WORK", self.root),
                  patch.object(models, "invoke", side_effect=AssertionError("direct model call"))):
            p.start()
            self.addCleanup(p.stop)

    def say(self, stdout: str = "", stderr: str = "", code: int = 0) -> None:
        (self.root / "stdout").write_text(stdout)
        if code:
            (self.root / "stderr").write_text(stderr)
            (self.root / "code").write_text(str(code))

    def call(self, function, *args, **kwargs):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return function(*args, **kwargs)

    def test_voice_spending_uses_the_hub_ledger(self) -> None:
        code = "import synthesize_audio as s; l = s.Ledger(); print(l.path); l.close()"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HUB", "PIPELINE_"))}
        env.update(PYTHONPATH=str(Path("scripts").resolve()))
        for extra, expected in (({}, "state/model_usage.sqlite"),
                                ({"HUB": "x", "HUB_STATE": str(self.root), "HUB_PROJECT": "arabic"},
                                 f"{self.root}/spending/arabic.sqlite")):
            out = subprocess.run([sys.executable, "-c", code], cwd=self.root, env={**env, **extra},
                                 capture_output=True, text=True)
            self.assertEqual(out.stdout.strip(), expected, out.stderr)

    def test_answer_writer_and_judge(self) -> None:
        self.say('{"provider": "openai-api", "model": "m", "payload": {"ok": "نعم"}}')
        self.assertEqual(self.call(models.ask_json, "سؤال", research=True, record_writer=True), {"ok": "نعم"})
        self.assertEqual((self.root / "writer.txt").read_text(), "openai-api")
        self.call(models.ask_json, "x", exclude="claude")
        self.assertEqual((self.root / "args").read_text(), "ask --research\nask --exclude claude\n")

    def test_reasons_and_waiting_pass_through(self) -> None:
        for reason in ("limit", "auth", "subscription_model_attempts_exhausted"):
            self.say(stderr=f"model provider=codex attempt=1 failure=x\nmodel call failed: {reason}\n", code=1)
            with self.assertRaises(models.ModelError) as caught:
                self.call(models.ask_json, "x")
            self.assertEqual(str(caught.exception), reason)
        self.say(stderr="deferred: codex_limit\n", code=75)
        for function, args in ((models.ask_json, ("x",)), (models.make_images, (["x"], "s", self.root))):
            with self.assertRaises(SystemExit) as stopped:
                self.call(function, *args)
            self.assertEqual(stopped.exception.code, 75)

    def test_images_and_scenes(self) -> None:
        self.say('["/a/scene0.png", null]')
        self.assertEqual(self.call(models.make_images, ["one", "two"], "oil paint", self.root),
                         [Path("/a/scene0.png"), None])
        self.assertEqual((self.root / "prompt").read_text(), '["one", "two"]')
        self.say(stderr="deferred: codex_limit\n", code=75)
        with patch.object(scenes, "load_prompts", return_value={"sub0": ["p"]}):
            with self.assertRaises(SystemExit):  # not one of its bounded retries
                self.call(scenes.build, self.root, {}, {"sub0": 1}, scenes.Seen())
        self.assertEqual((self.root / "args").read_text().count("images"), 2)


if __name__ == "__main__":
    unittest.main()
