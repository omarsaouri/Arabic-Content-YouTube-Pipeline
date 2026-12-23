"""Run the actual stage shell in a fresh repo with local-only fixture stages."""
import os
import signal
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
        for f in ("jobs.py", "config.py", "stages.sh", "prepared_inputs.py", "toolchain.sh",
                  "command_path.sh"):
            shutil.copy(Path("scripts") / f, self.root / "scripts")
        for f in ("date", "seq", "openssl"):
            (self.root / "bin" / f).symlink_to(shutil.which(f))
        for f in ("curl", "ffmpeg", "caffeinate"):
            binary = self.root / "bin" / f
            binary.write_text('#!/bin/bash\necho "$0 $*" >> calls\n'
                              'if [[ "$0" == *ffmpeg && "${@: -1}" == *.mp3 ]]; then '
                              'printf audio > "${@: -1}"; fi\n')
            binary.chmod(0o700)
        # Stub every stage, including state. No inherited credentials or host tools.
        for f in Path("scripts").glob("*.py"):
            if f.name in ("jobs.py", "config.py", "prepared_inputs.py"):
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
name = Path(__file__).stem
if name == 'critique_script' and name != os.getenv('FAIL'):
    import hashlib, json
    hashes = {key + '_sha256': hashlib.sha256((WORK / (key + '.json')).read_bytes()).hexdigest()
              for key in ('idea', 'script')}
    (WORK / 'script_critique.json').write_text(json.dumps(
        dict(passed=True, failing_axes=[], **hashes)))
for stage, output, content in (
    ('generate_idea', 'idea.json', '{}'),
    ('generate_script', 'script.json', '{}'),
    ('synthesize_audio', 'timeline.json', '[]'),
):
    if name == stage and name != os.getenv('FAIL'):
        (WORK / output).write_text(content)
if Path(__file__).stem == os.getenv('PAUSE'):
    print('waiting', flush=True)
    sys.stdin.readline()
""")

    def launch(self, *args: str, **env: str) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, 'scripts/jobs.py', *args], cwd=self.root,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env={"PATH": str(self.root / "bin"), "PRIVACY_STATUS": "private", **env})

    def power_stubs(self, baseline: str = "0") -> None:
        (self.root / "sleep-state").write_text(baseline + "\n")
        pmset = self.root / "bin/pmset"
        pmset.write_text('''#!/bin/bash
printf 'read\\n' >> power_calls
if [ "${POWER_UNKNOWN:-0}" = 1 ]; then printf 'no baseline\\n'; exit 0; fi
IFS= read -r value < sleep-state
printf 'SleepDisabled %s\\n' "$value"
''')
        pmset.chmod(0o700)
        sudo = self.root / "bin/sudo"
        sudo.write_text('''#!/bin/bash
printf 'set%s\\n' "$5" >> power_calls
if [ "${SUDO_DENY:-0}" = 1 ]; then exit 1; fi
if [ "$5" = 0 ] && [ "${RESTORE_FAIL:-0}" = 1 ]; then exit 1; fi
printf '%s\\n' "$5" > sleep-state
''')
        sudo.chmod(0o700)
        caffeinate = self.root / "bin/caffeinate"
        caffeinate.write_text('''#!/bin/bash
printf 'caffeinate:start\\n' >> power_calls
trap 'printf "caffeinate:stop\\n" >> power_calls; exit 0' TERM
while :; do /bin/sleep .05; done
''')
        caffeinate.chmod(0o700)

    def power_calls(self) -> list[str]:
        return [line for line in (self.root / "power_calls").read_text().splitlines()
                if not line.startswith("caffeinate:")]

    def test_sleep_baseline_off_restored_once_without_resleep(self) -> None:
        self.power_stubs("0")
        with self.launch(SKIP_UPLOAD="1") as run:
            _, err = run.communicate(timeout=10)
            self.assertEqual(run.returncode, 0, err)
        self.assertEqual(self.power_calls(), ["read", "set1", "set0"])
        self.assertEqual((self.root / "sleep-state").read_text(), "0\n")
        self.assertIn("caffeinate:stop", (self.root / "power_calls").read_text())

    def test_sleep_baseline_on_or_unknown_is_untouched(self) -> None:
        for baseline, settings in (("1", {}), ("0", {"POWER_UNKNOWN": "1"})):
            self.power_stubs(baseline)
            (self.root / "power_calls").unlink(missing_ok=True)
            with self.launch(SKIP_UPLOAD="1", **settings) as run:
                _, err = run.communicate(timeout=10)
                self.assertEqual(run.returncode, 0, err)
            self.assertEqual(self.power_calls(), ["read"])
            self.assertEqual((self.root / "sleep-state").read_text(), baseline + "\n")

    def test_sleep_denial_and_restore_failure(self) -> None:
        self.power_stubs("0")
        with self.launch(SKIP_UPLOAD="1", SUDO_DENY="1") as run:
            _, err = run.communicate(timeout=10)
            self.assertEqual(run.returncode, 0, err)
            self.assertIn(b"lid open", err)
        self.assertEqual(self.power_calls(), ["read", "set1"])
        self.assertEqual((self.root / "sleep-state").read_text(), "0\n")
        (self.root / "power_calls").unlink()
        with self.launch(SKIP_UPLOAD="1", RESTORE_FAIL="1") as run:
            _, err = run.communicate(timeout=10)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(b"could not restore", err)
        self.assertEqual(self.power_calls(), ["read", "set1", "set0"])
        self.assertEqual((self.root / "sleep-state").read_text(), "1\n")

    def test_sleep_failure_and_term_restore_baseline(self) -> None:
        self.power_stubs("0")
        with self.launch(FAIL="critique_script", SKIP_UPLOAD="1") as run:
            _, err = run.communicate(timeout=10)
            self.assertEqual(run.returncode, 17, err)
        self.assertEqual(self.power_calls(), ["read", "set1", "set0"])
        self.assertEqual((self.root / "sleep-state").read_text(), "0\n")
        (self.root / "power_calls").unlink()
        with self.launch(FAIL="critique_script", RESTORE_FAIL="1", SKIP_UPLOAD="1") as run:
            _, err = run.communicate(timeout=10)
            self.assertEqual(run.returncode, 17, err)
            self.assertIn(b"could not restore", err)
        self.assertEqual(self.power_calls(), ["read", "set1", "set0"])
        (self.root / "sleep-state").write_text("0\n")
        (self.root / "power_calls").unlink()
        with self.launch(PAUSE="generate_script", SKIP_UPLOAD="1") as run:
            import time
            for _ in range(200):
                if any("waiting" in f.read_text() for f in self.root.glob("logs/*")):
                    break
                time.sleep(.025)
            else:
                self.fail("did not reach paused stage")
            run.send_signal(signal.SIGTERM)
            run.communicate(b"continue\n", timeout=10)
            self.assertEqual(run.returncode, 143)
        self.assertEqual(self.power_calls(), ["read", "set1", "set0"])
        self.assertEqual((self.root / "sleep-state").read_text(), "0\n")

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
        for settings in ({}, {"PRIVACY_STATUS": "public"}, {"SKIP_UPLOAD": "yes"},
                         {"PRIVATE_TEST_AUTO_REVIEW": "1", "PRIVATE_TEST_JOB": "invented",
                          "PRIVACY_STATUS": "private"}):
            result = subprocess.run([sys.executable, "scripts/jobs.py"], cwd=self.root,
                                    env={"PATH": str(self.root / "bin"), **settings},
                                    capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((self.root / "jobs").exists())
            self.assertFalse((self.root / "calls").exists())

    def test_empty_resume_never_starts_a_job(self) -> None:
        with self.launch("--resume", "") as p:
            _, err = p.communicate(timeout=5)
            self.assertNotEqual(p.returncode, 0, err)
        self.assertFalse((self.root / "jobs").exists())
        self.assertFalse((self.root / "calls").exists())

    def test_visual_continuation_reuses_prepared_job(self) -> None:
        with self.launch(FAIL="build_zoom_clips", SKIP_UPLOAD="1") as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 17, err)
        job, = (self.root / "jobs").iterdir()
        before = (job / "steps").read_text()
        with self.launch("--continue-visual", job.name, SKIP_UPLOAD="1") as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 0, err)
        after = (job / "steps").read_text()
        self.assertEqual(after.count("generate_idea"), 1)
        self.assertEqual(after.count("build_visual_plan"), 2)
        self.assertEqual(after.count("build_zoom_clips"), 2)
        self.assertTrue(after.endswith("studio\n"))
        with self.launch("--continue-visual", job.name, SKIP_UPLOAD="1") as p:
            _, err = p.communicate(timeout=10)
            self.assertNotEqual(p.returncode, 0, err)

    def test_prepare_only_and_bound_continuation(self) -> None:
        with self.launch("--prepare-only", PRIVACY_STATUS="") as p:
            output, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 0, err)
            self.assertIn(b"AWAITING VISUALS", output)
        job, = (self.root / "jobs").iterdir()
        self.assertTrue((job / "prepared_inputs.json").is_file())
        self.assertFalse((job / "studio").exists())
        self.assertFalse((self.root / "inserts").exists())
        before = (job / "steps").read_text()
        self.assertNotIn("build_visual_plan", before)
        with self.launch("--continue-visual", job.name, SKIP_UPLOAD="1") as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 0, err)
        after = (job / "steps").read_text()
        self.assertEqual(after.count("generate_script"), 1)
        self.assertEqual(after.count("synthesize_audio"), 1)
        self.assertEqual(after.count("build_visual_plan"), 1)

    def test_prepare_rejects_changed_and_missing_inputs(self) -> None:
        for target in ("idea.json", "script.json", "script_critique.json", "timeline.json", "voiceover.mp3", "prepared_inputs.json"):
            with self.launch("--prepare-only", SKIP_UPLOAD="1") as p:
                self.assertIn(b"AWAITING VISUALS", p.communicate(timeout=10)[0])
                self.assertEqual(p.returncode, 0)
            job = max((self.root / "jobs").iterdir(), key=lambda path: path.stat().st_mtime_ns)
            (job / target).write_bytes(b"changed")
            with self.launch("--continue-visual", job.name, SKIP_UPLOAD="1") as p:
                _, err = p.communicate(timeout=10)
                self.assertNotEqual(p.returncode, 0, err)
            self.assertNotIn("build_visual_plan", (job / "steps").read_text())

    def test_interrupted_preparation_cannot_continue(self) -> None:
        with self.launch("--prepare-only", SKIP_UPLOAD="1", FAIL="synthesize_audio") as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 17, err)
        job, = (self.root / "jobs").iterdir()
        self.assertFalse((job / "prepared_inputs.json").exists())
        with self.launch("--continue-visual", job.name, SKIP_UPLOAD="1") as p:
            _, err = p.communicate(timeout=10)
            self.assertNotEqual(p.returncode, 0, err)
        self.assertNotIn("build_visual_plan", (job / "steps").read_text())

    def test_change_during_visual_work_stops_before_render(self) -> None:
        import time
        with self.launch("--prepare-only") as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 0, err)
        job, = (self.root / "jobs").iterdir()
        with self.launch("--continue-visual", job.name, SKIP_UPLOAD="1", PAUSE="build_visual_plan") as p:
            try:
                for _ in range(200):
                    if any("waiting" in f.read_text() for f in self.root.glob("logs/*")):
                        break
                    time.sleep(.025)
                else:
                    self.fail("did not reach visual planning")
                (job / "script.json").write_text('{"changed":true}')
            finally:
                _, err = p.communicate(b"continue\n", timeout=10)
            self.assertNotEqual(p.returncode, 0, err)
        self.assertNotIn("render_final", (job / "steps").read_text())
        self.assertFalse((job / "studio").exists())

    def test_fifo_handoff_rejects_promptly_and_releases_lock(self) -> None:
        for target in ("prepared_inputs.json", "idea.json"):
            with self.launch("--prepare-only", SKIP_UPLOAD="1") as p:
                output, err = p.communicate(timeout=10)
                self.assertEqual(p.returncode, 0, err)
                self.assertIn(b"AWAITING VISUALS", output)
            job = max((self.root / "jobs").iterdir(), key=lambda path: path.stat().st_mtime_ns)
            before = (job / "steps").read_text()
            (job / target).unlink()
            os.mkfifo(job / target)
            p = self.launch("--continue-visual", job.name, SKIP_UPLOAD="1")
            try:
                try:
                    _, err = p.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.communicate(timeout=3)
                    self.fail(f"FIFO {target} blocked continuation")
                self.assertNotEqual(p.returncode, 0, err)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.communicate(timeout=3)
            self.assertEqual((job / "steps").read_text(), before)
            self.assertFalse((job / "studio").exists())
            self.assertFalse((job / "upload_result.json").exists())
            with self.launch("--prepare-only", SKIP_UPLOAD="1") as next_job:
                _, err = next_job.communicate(timeout=10)
                self.assertEqual(next_job.returncode, 0, err)

    def test_launcher_strips_keys_before_first_child_and_after_env(self) -> None:
        shutil.copy("run_pipeline.sh", self.root / "run_pipeline.sh")
        (self.root / ".env").write_text(
            "OPENAI_API_KEY=fixture-from-env\nANTHROPIC_API_KEY=fixture-from-env\n"
            "GEMINI_API_KEY=fixture-from-env\n")
        local_bin = self.root / ".local" / "bin"
        local_bin.mkdir(parents=True)
        toolchain_bin = self.root / ".toolchain" / "bin"
        toolchain_bin.mkdir(parents=True)
        guard = ("for key in OPENAI_API_KEY ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN "
                 "GEMINI_API_KEY GOOGLE_API_KEY; do\n"
                 "  if declare -p \"$key\" >/dev/null 2>&1; then exit 71; fi\n"
                 "done\n")
        for path, action in (
            (self.root / "bin" / "dirname", "printf '.\\n'"),
            (local_bin / "mkdir", '/bin/mkdir "$@"'),
            (toolchain_bin / "python", "true"),
        ):
            path.write_text("#!/bin/bash\n" + guard +
                            f"printf '{path.name}\\n' >> checks\n" + action + "\n")
            path.chmod(0o700)
        doctor = self.root / "scripts" / "doctor.sh"
        doctor.write_text("#!/bin/bash\n" + guard + "printf 'doctor\\n' >> checks\n")
        doctor.chmod(0o700)
        result = subprocess.run(
            ["/bin/bash", "run_pipeline.sh"], cwd=self.root,
            env={"HOME": str(self.root), "PATH": str(self.root / "bin") + ":/usr/bin:/bin",
                 "OPENAI_API_KEY": "fixture-inherited", "ANTHROPIC_AUTH_TOKEN": "fixture-inherited",
                 "GOOGLE_API_KEY": "fixture-inherited", "SKIP_UPLOAD": "1"},
            capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "checks").read_text(), "dirname\ndoctor\npython\n")

    def test_launcher_fails_without_project_toolchain(self) -> None:
        shutil.copy("run_pipeline.sh", self.root / "run_pipeline.sh")
        result = subprocess.run(
            ["/bin/bash", "run_pipeline.sh"], cwd=self.root,
            env={"HOME": str(self.root), "PATH": "/usr/bin:/bin", "SKIP_UPLOAD": "1"},
            capture_output=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"run scripts/setup.sh", result.stderr)
        self.assertFalse((self.root / "jobs").exists())

    def test_bad_path(self) -> None:
        for name in ("../work", "/tmp", ".", "a b"):
            with self.assertRaises(ValueError):
                jobs.checked_job(name)

    def test_composed_resume(self) -> None:
        import json
        from tests.test_upload import Upload, make_test_key, sign_fixture
        for name in ("studio", "visual_plan", "visual_query", "topics", "generate_script", "generate_idea", "critique_script",
                     "upload_youtube", "update_state", "review_gate", "export_checks"):
            shutil.copy(Path("scripts") / (name + ".py"), self.root / "scripts")
        # This fixture exercises signed review and resume; media and plan
        # validation have their own tests and require Pillow/ffmpeg.
        (self.root / "scripts/visual_plan.py").write_text("def validate(job, timeline): return {}\n")
        studio_fixture = self.root / "scripts/studio.py"
        studio_fixture.write_text(studio_fixture.read_text().replace(
            'if __name__ == "__main__":',
            "validate_visual_plan = lambda job, timeline: "
            "json.loads((job / 'visual_attribution.json').read_text())\n\n"
            'if __name__ == "__main__":'))
        # Composed fixture media is placeholder bytes. Keep the review control
        # real while substituting only its separate media measurement helper.
        with (self.root / "scripts/review_gate.py").open("a") as out:
            out.write("\ncheck_export = lambda job, info: None  # fixture media only\n")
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
        script_file = fixture / "script.json"
        prepared_script = json.loads(script_file.read_text())
        for sub in prepared_script["subtopics"]:
            sub["image_prompt_en"] = "fortress in Lisbon archive photograph"
            sub["visual_evidence"] = {"subject_en": "fortress", "place_en": "Lisbon",
                                      "event_year": None}
        script_file.write_text(json.dumps(prepared_script, ensure_ascii=False))
        (self.root / "scripts/render_final.py").write_text("""
import shutil
from config import WORK
for f in ("grid.png", "final_video.mp4", "visual_attribution.json", "timeline.json"):
    shutil.copyfile("fixture/" + f, WORK / f)
""")
        with self.launch("--prepare-only", SKIP_UPLOAD="1") as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 0, err or next(self.root.glob("logs/*")).read_text())
        self.assertFalse((self.root / "inserts").exists())
        job, = (self.root / "jobs").iterdir()
        self.assertTrue((job / "prepared_inputs.json").is_file())
        self.assertFalse((job / "studio").exists())
        with self.launch("--continue-visual", job.name, SKIP_UPLOAD="1") as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, 0, err or next(self.root.glob("logs/*")).read_text())
        steps = (job / "steps").read_text()
        for stage in ("synthesize_audio", "build_visual_plan"):
            self.assertEqual(steps.count(stage + "\n"), 1)
        self.assertTrue((job / "writer.txt").is_file())
        self.assertTrue((job / "studio/manifest.json").is_file())
        self.assertFalse((self.root / "inserts").exists())
        with self.launch("--resume", job.name) as p:
            _, err = p.communicate(timeout=10)
            self.assertNotEqual(p.returncode, 0, err)
        self.assertFalse((self.root / "inserts").exists())
        private, public = make_test_key(self.root)
        reviewer_dir = self.root / "reviewers"
        reviewer_dir.mkdir()
        shutil.copy(public, reviewer_dir / "quality_reviewer.pub.pem")
        sign_fixture(job, private)
        for _ in range(2):
            with self.launch("--resume", job.name) as p:
                _, err = p.communicate(timeout=10)
                self.assertEqual(p.returncode, 0, err or next(self.root.glob("logs/*")).read_text())
        self.assertEqual((self.root / "inserts").read_text(), "connect\n")
        self.assertEqual(json.loads(history.read_text())["topics"], ["Petra", "Suez Canal"])
        self.assertEqual(json.loads((self.root / "state/uploads.json").read_text())[job.name]["stage"],
                         "recorded")
