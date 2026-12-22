"""Run the actual stage shell in a fresh repo with local-only fixture stages."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import jobs


class Jobs(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for d in ("scripts", "logs", "work", "bin"):
            (self.root / d).mkdir()
        for f in ("jobs.py", "config.py", "stages.sh"):
            shutil.copy(Path("scripts") / f, self.root / "scripts")
        for f in ("date", "seq"):
            (self.root / "bin" / f).symlink_to(shutil.which(f))
        for f in ("curl", "ffmpeg", "caffeinate"):
            binary = self.root / "bin" / f
            binary.write_text('#!/bin/bash\necho "$0 $*" >> calls\n')
            binary.chmod(0o700)
        # Stub every stage, including state. No inherited credentials or host tools.
        for f in Path("scripts").glob("*.py"):
            if f.name in ("jobs.py", "config.py"):
                continue
            (self.root / f).write_text("""
from config import WORK
from pathlib import Path
import os, sys
with (WORK / 'steps').open('a') as out:
    print(Path(__file__).stem, file=out)
if Path(__file__).stem == os.getenv('FAIL'):
    sys.exit(17)
if Path(__file__).stem == 'studio':
    (WORK / 'studio').mkdir(exist_ok=True)
if Path(__file__).stem == os.getenv('PAUSE'):
    print('waiting', flush=True)
    sys.stdin.readline()
""")

    def launch(self, *args: str, **env: str) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, 'scripts/jobs.py', *args], cwd=self.root,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=dict(PATH=str(self.root / "bin"), PRIVACY_STATUS="private", **env))

    def test_failure_and_restart(self) -> None:
        sentinel = self.root / "work" / "keep"
        sentinel.touch()
        with self.launch(FAIL="critique_script") as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 17, err)
        first, = (self.root / "jobs").iterdir()
        steps = (first / "steps").read_text()
        self.assertNotIn("synthesize_audio", steps)
        with self.launch(SKIP_UPLOAD="1") as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 0, err)
        second, = set((self.root / "jobs").iterdir()) - {first}
        self.assertTrue(sentinel.exists())
        self.assertEqual((first / "steps").read_text(), steps)
        self.assertTrue((second / "steps").read_text().endswith("studio\n"))
        self.assertIn("jobs/" + second.name + "/video_concat.txt", (self.root / "calls").read_text())
        with self.launch("--resume", second.name) as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 0, err)
        steps = (second / "steps").read_text()
        self.assertEqual(steps.count("generate_idea"), 1)
        self.assertTrue(steps.endswith("upload_youtube\nupdate_state\n"))

    def test_concurrent_state(self) -> None:
        import time
        with self.launch(PAUSE="update_state") as first:
            try:
                for _ in range(200):
                    if any("waiting" in f.read_text() for f in self.root.glob("logs/*")):
                        break
                    time.sleep(.025)
                else:
                    self.fail("did not reach state")
                with self.launch() as other:
                    _, err = other.communicate(timeout=5)
                    self.assertNotEqual(other.returncode, 0)
                    self.assertIn(b"busy", err)
                self.assertEqual(len(list((self.root / "jobs").iterdir())), 1)
            finally:
                first.communicate(b"continue\n", timeout=5)
            self.assertEqual(first.returncode, 0)

    def test_preflight(self) -> None:
        for settings in ({}, {"PRIVACY_STATUS": "public"}, {"SKIP_UPLOAD": "yes"}):
            result = subprocess.run([sys.executable, "scripts/jobs.py"], cwd=self.root,
                                    env={"PATH": str(self.root / "bin"), **settings},
                                    capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((self.root / "jobs").exists())
            self.assertFalse((self.root / "calls").exists())

    def test_bad_path(self) -> None:
        for name in ("../work", "/tmp", ".", "a b"):
            with self.assertRaises(ValueError):
                jobs.checked_job(name)

    def test_composed_resume(self) -> None:
        import json
        from test_upload import Upload
        for name in ("studio", "topics", "generate_script", "generate_idea", "critique_script",
                     "upload_youtube", "update_state"):
            shutil.copy(Path("scripts") / (name + ".py"), self.root / "scripts")
        # Substitute only the external adapter in the private fixture copy.
        adapter = self.root / "scripts/upload_youtube.py"
        code = adapter.read_text()
        adapter.write_text(code[:code.index("def connect")] + """
def connect():
    from unittest.mock import Mock
    with Path("inserts").open("a") as log:
        print("connect", file=log)
    channel = Mock()
    response = dict(id="fixture1234", status=dict(privacyStatus="private"))
    channel.videos.return_value.insert.return_value.next_chunk.return_value = None, response
    return channel, Mock()

""" + code[code.index("def ledger"):])
        (self.root / "state").mkdir()
        history = self.root / "state/topics_used.json"
        history.write_text('{"topics":["Petra"]}')
        # Real idea, script and critique stages with in-process model doubles.
        (self.root / "scripts/models.py").write_text("""
import json
from pathlib import Path
from config import WORK
def ask_json(prompt, research=False, record_writer=False, exclude=None):
    if research:
        candidate = json.loads(Path("fixture/idea.json").read_text())
        return {"candidates": [dict(candidate, specific_anchor="1869")] * 5}
    if record_writer:
        (WORK / "writer.txt").write_text("codex")
        return json.loads(Path("fixture/script.json").read_text())
    if exclude == "codex":
        return {"scores": json.loads(Path("fixture/script_critique.json").read_text())["medians"]}
    from topics import FLOORS
    return {"scored": [dict(FLOORS, overlap=False, index=i) for i in range(5)], "best_index": 0}
""")
        fixture = self.root / "fixture"
        Upload().fixture(fixture)
        (self.root / "scripts/render_final.py").write_text("""
import shutil
from config import WORK
for f in ("grid.png", "final_video.mp4"):
    shutil.copyfile("fixture/" + f, WORK / f)
""")
        with self.launch(SKIP_UPLOAD="1") as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 0, err or next(self.root.glob("logs/*")).read_text())
        self.assertFalse((self.root / "inserts").exists())
        job, = (self.root / "jobs").iterdir()
        for _ in range(2):
            with self.launch("--resume", job.name) as p:
                _, err = p.communicate(timeout=10)
                self.assertEqual(p.returncode, 0, err or next(self.root.glob("logs/*")).read_text())
        self.assertEqual((self.root / "inserts").read_text(), "connect\n")
        self.assertEqual(json.loads(history.read_text())["topics"], ["Petra", "Suez Canal"])
