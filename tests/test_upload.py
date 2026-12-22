import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import studio
import topics
import update_state
import upload_youtube as yt


class Upload(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.history = root / "topics_used.json"
        self.history.write_text('{"topics":["Petra"], "version":1}')
        self.ledger = root / "uploads.json"
        self.youtube = Mock()
        self.request = self.youtube.videos.return_value.insert.return_value
        self.request.next_chunk.return_value = None, dict(id="fixture1234", status=dict(privacyStatus="private"))
        for p in (patch.object(yt, "LEDGER", self.ledger), patch.object(update_state, "LEDGER", self.ledger),
                  patch.object(topics, "STATE", self.history), patch.object(update_state, "STATE", self.history),
                  patch.dict(os.environ, {"PRIVACY_STATUS": "private", "SKIP_UPLOAD": "0"}),
                  patch.object(yt, "connect", return_value=(self.youtube, Mock()))):
            p.start()
            self.addCleanup(p.stop)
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
        self.request.next_chunk.return_value = None, dict(id="fixture1234", status=dict(privacyStatus="public"))
        with self.assertRaises(RuntimeError):
            yt.upload(self.job)
        self.assertEqual(yt.ledger()["first"]["stage"], "pending")
        self.youtube.thumbnails.assert_not_called()

    def test_restart(self) -> None:
        studio.export(self.job)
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
