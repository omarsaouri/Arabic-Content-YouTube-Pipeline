import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import studio
import review_gate
import export_checks
import topics
import update_state
import upload_youtube as yt


def make_test_key(root: Path) -> tuple[Path, Path]:
    """Disposable offline fixture key, never a production reviewer identity."""
    private, public = root / "fixture-private.pem", root / "fixture-public.pem"
    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt",
                    "rsa_keygen_bits:2048", "-out", str(private)],
                   capture_output=True, check=True)
    subprocess.run(["openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)],
                   capture_output=True, check=True)
    return private, public


def sign_fixture(job: Path, private: Path, moment_count: int = 10) -> None:
    review = job / "review"
    review.mkdir(exist_ok=True)
    manifest = studio.digest(job / "studio/manifest.json")
    checks = {}
    for name in review_gate.CHECKS:
        report = review / (name + ".json")
        data = dict(check=name, status="pass", observations="offline fixture only",
                    manifest_sha256=manifest)
        if name == "visual_moments":
            data["segments"] = {f"sub{i}": [f"fixture-{i}-{j}" for j in range(moment_count)]
                                for i in range(8)}
        report.write_text(json.dumps(data))
        checks[name] = dict(status="pass", method="offline fixture",
                            sha256=studio.digest(report))
    payload = dict(schema=1, reviewer=review_gate.REVIEWER, job=job.name,
                   manifest_sha256=manifest, checks=checks)
    (review / "evidence.json").write_text(json.dumps(payload))
    subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(private),
                    "-out", str(review / "signature.bin")],
                   input=review_gate.canonical(payload), capture_output=True, check=True)


class Upload(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.history = root / "topics_used.json"
        self.history.write_text('{"topics":["Petra"], "version":1}')
        self.ledger = root / "uploads.json"
        self.private_key, public_key = make_test_key(root)
        self.youtube = Mock()
        self.request = self.youtube.videos.return_value.insert.return_value
        self.request.next_chunk.return_value = None, dict(id="fixture1234", status=dict(privacyStatus="private"))
        for p in (patch.object(yt, "LEDGER", self.ledger), patch.object(update_state, "LEDGER", self.ledger),
                  patch.object(topics, "STATE", self.history), patch.object(update_state, "STATE", self.history),
                  patch.dict(os.environ, {"PRIVACY_STATUS": "private", "SKIP_UPLOAD": "0"}),
                  patch.object(yt, "connect", return_value=(self.youtube, Mock()))):
            p.start()
            self.addCleanup(p.stop)
        key_patch = patch.object(review_gate, "TRUSTED_KEY", public_key)
        key_patch.start()
        self.addCleanup(key_patch.stop)
        # Byte fixtures are not decodable media; the real checker is covered below.
        media_patch = patch.object(review_gate, "check_export", return_value=None)
        media_patch.start()
        self.addCleanup(media_patch.stop)
        visual_patch = patch.object(studio, "validate_visual_plan", return_value={
            "plan_sha256": "0" * 64, "shots": [{"source": {"credit": "Fixture",
                "license": "CC0-1.0", "url": "https://example.org/fixture"}}]})
        visual_patch.start()
        self.addCleanup(visual_patch.stop)
        self.job = root / "first"
        self.fixture(self.job)

    def fixture(self, job: Path, topic: str = "Suez Canal") -> None:
        job.mkdir()
        text = "هذا خبر قصير. لكن ما حدث بعده غيّر كل شيء بشكل جذري ومفاجئ للجميع. لماذا؟"
        script = dict(video_title="عنوان", description="وصف", intro=text, outro=text,
                      subtopics=[dict(bubble_title="خبر", image_prompt_en="x", narration=text)] * 8)
        idea = dict(topic=topic, country="Egypt", category="history", recognition_score=7,
                    fresh_angle_score=6, watchability_score=7)
        critique = dict(passed=True, failing_axes=[], medians=dict.fromkeys(studio.AXES, 4))
        for name, data in (("script", script), ("idea", idea), ("script_critique", critique)):
            (job / (name + ".json")).write_text(json.dumps(data))
        (job / "final_video.mp4").write_bytes(b"movie")
        (job / "grid.png").write_bytes(b"thumb")
        (job / "timeline.json").write_text("[]")
        (job / "visual_attribution.json").write_text(json.dumps({
            "plan_sha256": "0" * 64, "shots": [{"source": {"credit": "Fixture",
                "license": "CC0-1.0", "url": "https://example.org/fixture"}}]}))

    def test_atomic_bundle(self) -> None:
        with patch("studio.shutil.copyfile", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                studio.export(self.job)
        self.assertEqual(list(self.job.glob("*studio*")), [])
        self.assertEqual(studio.export(self.job), studio.export(self.job))
        target = self.job / "studio"
        self.assertEqual((target / "title.txt").read_text(), "عنوان")
        (target / "video.mp4").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            yt.upload(self.job)
        yt.connect.assert_not_called()

    def test_visual_attribution_is_bound_to_export(self) -> None:
        info = studio.export(self.job)
        record = self.job / "studio/visual_attribution.json"
        self.assertEqual(studio.digest(record), info["visual_attribution_sha256"])
        record.write_text("{}")
        with self.assertRaises(ValueError):
            yt.upload(self.job)
        yt.connect.assert_not_called()

    def test_private_only(self) -> None:
        studio.export(self.job)
        for flag in ("unlisted", "PUBLIC", "public", "", None):
            os.environ.pop("PRIVACY_STATUS", None)
            if flag is not None:
                os.environ["PRIVACY_STATUS"] = flag
            with self.assertRaises(ValueError):
                yt.upload(self.job)
        yt.connect.assert_not_called()

    def test_unconfirmed(self) -> None:
        studio.export(self.job)
        sign_fixture(self.job, self.private_key)
        self.request.next_chunk.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            yt.upload(self.job)
        self.assertEqual(yt.ledger()["first"]["stage"], "pending")
        with self.assertRaises(RuntimeError):
            yt.upload(self.job)
        with self.assertRaises(RuntimeError):
            update_state.record(self.job)
        second = self.job.parent / "second"
        self.fixture(second)
        studio.export(second)
        with self.assertRaises(RuntimeError):
            yt.upload(second)
        self.request.next_chunk.assert_called_once_with(num_retries=0)
        self.assertEqual(topics.load_history()["topics"], ["Petra"])

    def test_wrong_privacy_response(self) -> None:
        studio.export(self.job)
        sign_fixture(self.job, self.private_key)
        self.request.next_chunk.return_value = None, dict(id="fixture1234", status=dict(privacyStatus="public"))
        with self.assertRaises(RuntimeError):
            yt.upload(self.job)
        self.assertEqual(yt.ledger()["first"]["stage"], "pending")
        self.youtube.thumbnails.assert_not_called()

    def test_restart(self) -> None:
        studio.export(self.job)
        sign_fixture(self.job, self.private_key)
        yt.upload(self.job)
        status = self.youtube.videos.return_value.insert.call_args.kwargs["body"]["status"]
        self.assertEqual(status["privacyStatus"], "private")
        self.assertTrue(status["containsSyntheticMedia"])
        (self.job / "upload_result.json").unlink()
        yt.upload(self.job)
        self.assertTrue((self.job / "upload_result.json").exists())
        def fail_after_state(path: Path, payload: dict) -> None:
            if path == self.ledger:
                raise OSError("full")
            studio.write_atomic(path, payload)

        with patch("update_state.write_atomic", side_effect=fail_after_state):
            with self.assertRaises(OSError):
                update_state.record(self.job)
        self.assertEqual(yt.ledger()["first"]["stage"], "confirmed")
        self.assertIn("Suez Canal", topics.load_history()["topics"])
        update_state.record(self.job)
        yt.upload(self.job)
        update_state.record(self.job)
        self.assertEqual(topics.load_history(), dict(topics=["Petra", "Suez Canal"], version=1))
        second = self.job.parent / "second"
        self.fixture(second, "Other")
        studio.export(second)
        with self.assertRaises(RuntimeError):
            yt.upload(second)
        self.request.next_chunk.assert_called_once_with(num_retries=0)
        self.youtube.thumbnails.assert_called_once()

    def test_existing_topic_and_invalid_state(self) -> None:
        studio.export(self.job)
        for data in ('{"topics":["The Canal of Suez"]}', '', '{"topics":[1]}'):
            self.history.write_text(data)
            with self.assertRaises((RuntimeError, ValueError)):
                yt.upload(self.job)
        yt.connect.assert_not_called()

    def test_failed_critique(self) -> None:
        (self.job / "script_critique.json").write_text('{"passed":false}')
        with self.assertRaises(ValueError):
            studio.export(self.job)
        self.assertFalse((self.job / "studio").exists())

    def test_review_absent_failed_stale_and_tampered(self) -> None:
        studio.export(self.job)
        with self.assertRaises(RuntimeError):
            yt.upload(self.job)
        self.assertFalse(self.ledger.exists())
        sign_fixture(self.job, self.private_key)
        review = self.job / "review"
        evidence = review / "evidence.json"
        original = evidence.read_text()
        failed = json.loads(original)
        failed["checks"]["visual_moments"]["status"] = "fail"
        evidence.write_text(json.dumps(failed))
        with self.assertRaises(ValueError):
            yt.upload(self.job)
        evidence.write_text(original)
        report = review / "arabic.json"
        report.write_text('{"changed":true}')
        with self.assertRaises(ValueError):
            yt.upload(self.job)
        sign_fixture(self.job, self.private_key)
        changed = json.loads(original)
        changed["manifest_sha256"] = "0" * 64
        evidence.write_text(json.dumps(changed))
        with self.assertRaises(ValueError):
            yt.upload(self.job)
        evidence.write_text(original)
        signature = review / "signature.bin"
        valid_signature = signature.read_bytes()
        signature.write_bytes(b"tampered" + valid_signature)
        with self.assertRaises(ValueError):
            yt.upload(self.job)
        signature.write_bytes(valid_signature)
        signed_change = json.loads(original)
        signed_change["reviewer"] = "producer"
        evidence.write_text(json.dumps(signed_change))
        with self.assertRaises(ValueError):
            yt.upload(self.job)
        self.assertFalse(self.ledger.exists())
        yt.connect.assert_not_called()

    def test_review_success_and_confirmed_recovery_without_review_file(self) -> None:
        studio.export(self.job)
        sign_fixture(self.job, self.private_key)
        yt.upload(self.job)
        for p in (self.job / "review").iterdir():
            p.unlink()
        (self.job / "upload_result.json").unlink()
        yt.upload(self.job)
        self.assertTrue((self.job / "upload_result.json").exists())
        self.request.next_chunk.assert_called_once_with(num_retries=0)

    def test_signed_but_insufficient_moments_still_holds(self) -> None:
        studio.export(self.job)
        sign_fixture(self.job, self.private_key, moment_count=9)
        with self.assertRaises(ValueError):
            yt.upload(self.job)
        self.assertFalse(self.ledger.exists())
        yt.connect.assert_not_called()

    def test_explicit_private_test_uses_actual_export_checker(self) -> None:
        studio.export(self.job)
        with patch.dict(os.environ, {"PRIVATE_TEST_AUTO_REVIEW": "1", "PRIVATE_TEST_JOB": self.job.name}), \
             patch.object(review_gate, "check_export") as check:
            yt.upload(self.job)
            check.assert_called_once()
        self.request.next_chunk.assert_called_once_with(num_retries=0)
        self.assertEqual(yt.ledger()["first"]["stage"], "confirmed")

    def test_private_test_rejects_wrong_job_and_failed_measurement(self) -> None:
        studio.export(self.job)
        with patch.dict(os.environ, {"PRIVATE_TEST_AUTO_REVIEW": "1", "PRIVATE_TEST_JOB": "other"}):
            with self.assertRaisesRegex(ValueError, "exact job"):
                yt.upload(self.job)
        with patch.dict(os.environ, {"PRIVATE_TEST_AUTO_REVIEW": "1", "PRIVATE_TEST_JOB": self.job.name}), \
             patch.object(review_gate, "check_export", side_effect=ValueError("bad frames")):
            with self.assertRaisesRegex(ValueError, "bad frames"):
                yt.upload(self.job)
        self.assertFalse(self.ledger.exists())
        yt.connect.assert_not_called()

    def test_private_test_rejects_public_and_tampered_export(self) -> None:
        studio.export(self.job)
        with patch.dict(os.environ, {"PRIVATE_TEST_AUTO_REVIEW": "1", "PRIVATE_TEST_JOB": self.job.name,
                                  "PRIVACY_STATUS": "public"}):
            with self.assertRaises(ValueError):
                yt.upload(self.job)
        with patch.dict(os.environ, {"PRIVATE_TEST_AUTO_REVIEW": "1", "PRIVATE_TEST_JOB": self.job.name}):
            (self.job / "studio/video.mp4").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                yt.upload(self.job)
        self.assertFalse(self.ledger.exists())
        yt.connect.assert_not_called()


class DeterministicChecks(unittest.TestCase):
    def test_full_media_check_requires_measured_output(self) -> None:
        with tempfile.TemporaryDirectory(dir=".") as folder:
            job = Path(folder)
            bundle = job / "studio"
            bundle.mkdir()
            (bundle / "video.mp4").write_bytes(b"fixture")
            (bundle / "title.txt").write_text("عنوان عربي")
            (bundle / "description.txt").write_text("وصف عربي")
            timeline = []
            cursor = 0
            for key, duration in [("intro", 20)] + [(f"sub{i}", 55) for i in range(8)] + [("outro", 20)]:
                timeline.append(dict(key=key, start=cursor, duration=duration,
                                     end=cursor + duration, words=[] if key == "intro" else
                                     [dict(start=cursor + 1)]))
                cursor += duration
            (job / "timeline.json").write_text(json.dumps(timeline))
            def fmt(t: float) -> str:
                m, sec = divmod(t, 60)
                return f"0:{int(m):02d}:{sec:05.2f}"
            (job / "captions.ass").write_text("".join(
                f"Dialogue: 1,{fmt(e['start'] + 1)},{fmt(e['start'] + 2)},Highlight,,0,0,0,,x\n"
                for e in timeline if e["key"] != "intro"))
            probe = dict(streams=[dict(codec_type="video", width=1920, height=1080,
                                       nb_read_frames="14400", avg_frame_rate="30/1"),
                                  dict(codec_type="audio")], format=dict(duration="480"))
            raw = b"".join(bytes([n * 10]) * export_checks.FRAME_SIZE for n in range(10))
            def fake(args: list[str]) -> Mock:
                if args[0] == "ffprobe":
                    return Mock(stdout=json.dumps(probe).encode())
                if "volumedetect" in args:
                    return Mock(stderr=b"mean_volume: -20.0 dB\nmax_volume: -2.0 dB")
                if "rawvideo" in args:
                    return Mock(stdout=raw)
                return Mock()
            with patch.object(export_checks, "command", side_effect=fake) as commands:
                export_checks.check_export(job, dict(video_title="عنوان عربي"))
                self.assertEqual(commands.call_count, 11)
            probe["streams"][0]["nb_read_frames"] = "100"
            with patch.object(export_checks, "command", side_effect=fake):
                with self.assertRaises(ValueError):
                    export_checks.check_export(job, dict(video_title="عنوان عربي"))

    def test_frames_reject_still_and_near_duplicate(self) -> None:
        size = export_checks.FRAME_SIZE
        with self.assertRaises(ValueError):
            export_checks.distinct_frames(bytes(size * 10))
        with self.assertRaises(ValueError):
            export_checks.distinct_frames(b"".join(bytes([n]) * size for n in range(10)))
        export_checks.distinct_frames(b"".join(bytes([n * 10]) * size for n in range(10)))

    def test_caption_word_timing(self) -> None:
        with tempfile.TemporaryDirectory(dir=".") as folder:
            job = Path(folder)
            (job / "captions.ass").write_text(
                "Dialogue: 1,0:00:01.20,0:00:02.00,Highlight,,0,0,0,,x\n")
            timeline = [dict(key="intro", words=[]),
                        dict(key="sub0", words=[dict(start=1.2)])]
            export_checks.captions_match(job, timeline)
            timeline[1]["words"][0]["start"] = 1.5
            with self.assertRaises(ValueError):
                export_checks.captions_match(job, timeline)
