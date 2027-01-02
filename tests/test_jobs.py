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
        for d in ("logs", "work", "bin"):
            (self.root / d).mkdir()
        shutil.copytree("scripts", self.root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        folders = ("core", "write", "voice", "images", "video", "release")
        self.pythonpath = ":".join(str(self.root / "scripts" / f) for f in folders)
        for f in ("date", "seq", "openssl"):
            (self.root / "bin" / f).symlink_to(shutil.which(f))
        for f in ("curl", "ffmpeg", "caffeinate"):
            binary = self.root / "bin" / f
            binary.write_text('#!/bin/bash\necho "$0 $*" >> calls\n'
                              'if [[ "$0" == *ffmpeg && "${@: -1}" == *.mp3 ]]; then '
                              'printf audio > "${@: -1}"; fi\n')
            binary.chmod(0o700)
        # Stub every stage, including state. No inherited credentials or host tools.
        for f in Path("scripts").glob("*/*.py"):
            if f.name in ("jobs.py", "config.py", "prepared_inputs.py", "sleep_guard.py"):
                continue
            (self.root / f).write_text("""
from config import WORK
from pathlib import Path
import os, sys
with (WORK / 'steps').open('a') as out:
    print(Path(__file__).stem, file=out)
if Path(__file__).stem == os.getenv('PAUSE'):
    print('waiting', flush=True)
    sys.stdin.readline()
if Path(__file__).stem == os.getenv('FAIL'):
    sys.exit(int(os.getenv('FAIL_CODE', '17')))
if Path(__file__).stem == 'studio':
    (WORK / 'studio').mkdir(exist_ok=True)
name = Path(__file__).stem
if name == 'generate_script':
    print('script diagnostic fixture', file=sys.stderr)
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
""")

    def launch(self, *args: str, **env: str) -> subprocess.Popen:
        return subprocess.Popen([sys.executable, 'scripts/core/jobs.py', *args], cwd=self.root,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                start_new_session=True,
                                env={"PATH": str(self.root / "bin"), "PYTHONPATH": self.pythonpath, "PRIVACY_STATUS": "private", **env})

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

    def test_prepare_launcher_shows_progress_with_stage_output_logged(self) -> None:
        shutil.copy("run_pipeline.sh", self.root / "run_pipeline.sh")
        bin_path = self.root / ".toolchain/bin"
        bin_path.mkdir(parents=True)
        (bin_path / "python").symlink_to(sys.executable)
        for name in ("curl", "ffmpeg", "caffeinate"):
            (bin_path / name).symlink_to(self.root / "bin" / name)
        for binary in (bin_path / "pmset", self.root / "scripts/doctor.sh"):
            binary.write_text("#!/bin/bash\nexit 0\n")
            binary.chmod(0o700)
        result = subprocess.run(
            ["/bin/bash", "run_pipeline.sh", "--prepare-only"], cwd=self.root,
            env={"PATH": "/usr/bin:/bin", "HOME": str(self.root),
                 "SKIP_UPLOAD": "1", "PRIVACY_STATUS": "private"},
            capture_output=True, timeout=10)
        log = next(self.root.glob("logs/*")).read_bytes()
        self.assertEqual(result.returncode, 0, log)
        self.assertIn(b"AWAITING VISUALS", result.stdout)
        for message in (b"START: generate_idea.py", b"DONE: generate_idea.py",
                        b"script diagnostic fixture"):
            self.assertEqual(result.stderr.count(message), 1)
            self.assertEqual(log.count(message), 1)

    def test_private_recovery_protects_receipts(self) -> None:
        import json
        name = "private-" + "a" * 32
        job = self.root / "jobs" / name
        job.mkdir(parents=True)
        (self.root / "state").mkdir()
        ledger = self.root / "state/uploads.json"
        for artifact in (job / "studio", job / "upload_result.json", ledger):
            payload = json.dumps({name: {"stage": "pending"}})
            artifact.write_text(payload)
            with self.launch("--fresh-job", name, "--recover-private-job", SKIP_UPLOAD="1") as run:
                run.communicate(timeout=10)
                self.assertNotEqual(run.returncode, 0)
            self.assertEqual(artifact.read_text(), payload)
            self.assertFalse((self.root / "state/abandoned").exists())
            artifact.unlink()

    def test_private_recovery_preserves_script_and_progress(self) -> None:
        name = "private-" + "b" * 32
        job = self.root / "jobs" / name
        args = ("--fresh-job", name, "--recover-private-job")
        with self.launch(*args, FAIL="build_grid", SKIP_UPLOAD="1") as first:
            _, err = first.communicate(timeout=10)
            self.assertEqual(first.returncode, 17, err)
            self.assertIn(b"START: generate_idea.py", err)
            self.assertIn(b"this step can take several minutes, do not press Ctrl-C", err)
            self.assertIn(b"DONE: generate_idea.py", err)
            self.assertNotIn(b"DONE: build_grid.py", err)
        log = next(self.root.glob("logs/*")).read_bytes()
        self.assertIn(b"START: generate_idea.py", log)
        self.assertIn(b"DONE: generate_idea.py", log)
        with self.launch(*args, SKIP_UPLOAD="1") as second:
            _, err = second.communicate(timeout=10)
            self.assertEqual(second.returncode, 0, err)
        steps = (job / "steps").read_text().splitlines()
        for stage in ("generate_idea", "generate_script", "critique_script",
                      "synthesize_audio", "build_visual_plan"):
            self.assertEqual(steps.count(stage), 1, steps)
        self.assertEqual(steps.count("build_grid"), 2)
        self.assertTrue((job / "studio").is_dir())

    def test_private_recovery_after_sigint_during_idea(self) -> None:
        import time

        name = "private-" + "d" * 32
        args = ("--fresh-job", name, "--recover-private-job")
        with self.launch(*args, PAUSE="generate_idea", SKIP_UPLOAD="1") as first:
            try:
                for _ in range(200):
                    if any("waiting" in f.read_text() for f in self.root.glob("logs/*")):
                        break
                    time.sleep(.025)
                else:
                    self.fail("did not reach paused idea stage")
            finally:
                os.killpg(first.pid, signal.SIGINT)
                # Keep stdin open until the process handles SIGINT.
                first.wait(timeout=10)
            self.assertNotEqual(first.returncode, 0)
        with self.launch(*args, SKIP_UPLOAD="1") as retry:
            _, err = retry.communicate(timeout=10)
            self.assertEqual(retry.returncode, 0, err)
        archive, = (self.root / "state/abandoned").glob(f"{name}-interrupted-*Z")
        self.assertFalse((archive / "idea.json").exists())
        self.assertTrue((self.root / "jobs" / name / "studio").is_dir())

    def test_private_recovery_with_script_and_no_critique(self) -> None:
        name = "private-" + "c" * 32
        args = ("--fresh-job", name, "--recover-private-job")
        with self.launch(*args, FAIL="critique_script", SKIP_UPLOAD="1") as first:
            _, err = first.communicate(timeout=10)
            self.assertEqual(first.returncode, 17, err)
        with self.launch(*args, SKIP_UPLOAD="1") as second:
            _, err = second.communicate(timeout=10)
            self.assertEqual(second.returncode, 0, err)
        steps = (self.root / "jobs" / name / "steps").read_text().splitlines()
        self.assertEqual(steps.count("generate_script"), 1)
        self.assertEqual(steps.count("critique_script"), 2)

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
            result = subprocess.run([sys.executable, "scripts/core/jobs.py"], cwd=self.root,
                                    env={"PATH": str(self.root / "bin"), "PYTHONPATH": self.pythonpath, **settings},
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

    def hub(self, stage: str, code: int = 0, **env: str) -> list[str]:
        """One hub stage of the night r1. Returns the stage scripts this call ran."""
        log = self.root / "jobs/hub-r1/steps"
        before = log.read_text().split() if log.exists() else []
        with self.launch("--until", stage, HUB_RUN="r1", **env) as p:
            _, err = p.communicate(timeout=10)
            self.assertEqual(p.returncode, code, err)
        return log.read_text().split()[len(before):]

    def test_hub_night_runs_every_step_once_in_one_job(self) -> None:
        ran = [self.hub(stage) for stage in jobs.HUB_STAGES]
        self.assertEqual(ran, [
            ["fetch_trending"], ["generate_idea"], ["generate_script"], ["critique_script"],
            ["synthesize_audio"], ["build_visual_plan"], ["thumbnail"], ["build_grid", "build_zoom_clips"],
            ["build_captions"], ["render_final"], ["studio"], ["studio", "upload_youtube"],
            ["studio", "upload_youtube", "update_state"]])  # studio and upload are safe to repeat
        self.assertEqual([p.name for p in (self.root / "jobs").iterdir()], ["hub-r1"])

    def test_hub_stage_failure_repeats_only_unfinished_work(self) -> None:
        for stage in jobs.HUB_STAGES[:7]:
            self.hub(stage)
        self.assertEqual(self.hub("clips", 17, FAIL="build_zoom_clips"), ["build_grid", "build_zoom_clips"])
        self.assertEqual(self.hub("clips"), ["build_zoom_clips"])

    def test_hub_wait_stops_even_the_optional_step(self) -> None:
        for stage in jobs.HUB_STAGES[:6]:
            self.hub(stage)
        self.assertEqual(self.hub("thumbnail", 75, FAIL="thumbnail", FAIL_CODE="75"), ["thumbnail"])
        self.assertEqual(self.hub("thumbnail", FAIL="thumbnail"), ["thumbnail"])  # a real failure is skipped
        self.assertEqual(self.hub("clips"), ["build_grid", "build_zoom_clips"])

    def test_hub_retry_never_judges_a_rejected_script_again(self) -> None:
        for stage in jobs.HUB_STAGES[:3]:
            self.hub(stage)
        (self.root / "jobs/hub-r1/script_critique.json").write_text('{"passed": false, "failing_axes": ["hook"]}')
        self.assertEqual(self.hub("critique", 1), [])

    def test_hub_stage_needs_a_run_and_a_known_name(self) -> None:
        for args, env in ((("--until", "idea"), {}), (("--until", "publish"), {"HUB_RUN": "r1"}),
                          (("--until", "idea"), {"HUB_RUN": "../x"})):
            with self.launch(*args, **env) as p:
                p.communicate(timeout=10)
                self.assertNotEqual(p.returncode, 0)
            self.assertFalse(list(self.root.glob("jobs/*")))

    def test_hub_holds_sleep_protection_between_stages(self) -> None:
        import time
        self.power_stubs("0")
        worker = subprocess.Popen(
            ["/bin/sh", "-c", f"'{sys.executable}' scripts/core/jobs.py --until setup; read x; "
                              f"'{sys.executable}' scripts/core/jobs.py --until idea; read x"],
            cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            env={"PATH": str(self.root / "bin"), "PYTHONPATH": self.pythonpath, "PRIVACY_STATUS": "private", "HUB_RUN": "r1"})

        def wait(ready) -> None:
            for _ in range(200):
                if ready():
                    return
                time.sleep(.05)
            self.fail(self.power_calls())

        wait(lambda: (self.root / "jobs/hub-r1/.done-fetch_trending.py").exists())
        self.assertEqual((self.root / "sleep-state").read_text(), "1\n")
        worker.stdin.write("\n")
        worker.stdin.flush()
        wait(lambda: (self.root / "jobs/hub-r1/idea.json").exists())
        self.assertEqual((self.root / "sleep-state").read_text(), "1\n")
        worker.kill()  # a crash restores it as well
        worker.communicate()
        wait(lambda: (self.root / "sleep-state").read_text() == "0\n")
        self.assertEqual(self.power_calls(), ["read", "set1", "read", "set0"])

    def test_bad_path(self) -> None:
        for name in ("../work", "/tmp", ".", "a b"):
            with self.assertRaises(ValueError):
                jobs.checked_job(name)

    def test_composed_resume(self) -> None:
        import json
        from tests.test_upload import Upload, make_test_key, sign_fixture
        for name in ("studio", "formats", "visual_plan", "visual_query", "topics", "generate_script", "generate_idea", "critique_script",
                     "upload_youtube", "update_state", "review_gate", "export_checks"):
            source, = Path("scripts").glob(f"*/{name}.py")
            shutil.copy(source, self.root / source)
        # This fixture exercises signed review and resume; media and plan
        # validation have their own tests and require Pillow/ffmpeg.
        (self.root / "scripts/images/visual_plan.py").write_text("def validate(job, timeline): return {}\n")
        studio_fixture = self.root / "scripts/release/studio.py"
        studio_fixture.write_text(studio_fixture.read_text().replace(
            'if __name__ == "__main__":',
            "validate_visual_plan = lambda job, timeline: "
            "json.loads((job / 'visual_attribution.json').read_text())\n\n"
            'if __name__ == "__main__":'))
        # Composed fixture media is placeholder bytes. Keep the review control
        # real while substituting only its separate media measurement helper.
        with (self.root / "scripts/release/review_gate.py").open("a") as out:
            out.write("""
def check_export(job, info):  # fixture media only
    if Path("reject-export").exists():
        raise ValueError("fixture measurement failed")
""")
        # Substitute only the external adapter in the private fixture copy.
        adapter = self.root / "scripts/release/upload_youtube.py"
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
        (self.root / "scripts/core/models.py").write_text("""
import json
from pathlib import Path
from config import WORK
class ModelError(RuntimeError):
    pass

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
            sub["narration"] = " ".join([sub["narration"]] * 8)  # realistic length
            sub["visual_evidence"] = {"subject_en": "fortress", "place_en": "Lisbon",
                                      "event_year": None}
        script_file.write_text(json.dumps(prepared_script, ensure_ascii=False))
        (self.root / "scripts/video/render_final.py").write_text("""
import shutil
from config import WORK
for f in ("grid.png", "final_video.mp4", "visual_attribution.json", "timeline.json"):
    shutil.copyfile("fixture/" + f, WORK / f)
""")
        with self.launch("--prepare-only", SKIP_UPLOAD="1", VIDEO_FORMAT="object") as p:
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
        (self.root / "reject-export").touch()
        with self.launch("--resume", job.name) as p:
            _, err = p.communicate(timeout=10)
            self.assertNotEqual(p.returncode, 0, err)
        self.assertFalse((self.root / "inserts").exists())
        (self.root / "reject-export").unlink()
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
