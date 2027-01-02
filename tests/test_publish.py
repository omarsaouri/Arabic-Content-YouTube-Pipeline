from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import publish
import upload_youtube


class Publish(unittest.TestCase):
    def test_only_a_finished_ledger_video_is_scheduled_twice_a_week(self):
        folder = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "uploads.json"
        path.write_text(json.dumps({"job": {"stage": "recorded", "topic": "t", "video_sha256": "a",
                                            "id": "abcdefghijk", "status": {"privacyStatus": "private"}}}))
        youtube = MagicMock()
        status = {"uploadStatus": "processed", "privacyStatus": "private", "embeddable": True,
                  "license": "youtube", "publicStatsViewable": True, "selfDeclaredMadeForKids": False}
        youtube.videos().list().execute.return_value = {"items": [{"status": status}]}
        youtube.videos().update().execute.return_value = {"status": {"privacyStatus": "private", "publishAt": "x"}}
        youtube.videos().update.reset_mock()
        with patch.object(publish, "LEDGER", path), patch.object(upload_youtube, "LEDGER", path):
            with self.assertRaises(ValueError):
                publish.publish("not-in-list", youtube)
            youtube.videos().update.assert_not_called()
            publish.publish("abcdefghijk", youtube, datetime(2026, 12, 29, 17, 30, tzinfo=timezone.utc))
            # Tuesday 17:30 UTC is too late for that day's slot, so Friday 1 January is next.
            friday = publish.next_slot(datetime(2026, 12, 30, tzinfo=timezone.utc), set())
            self.assertTrue(friday.startswith("2027-01-01T"))
            sent = youtube.videos().update.call_args.kwargs["body"]["status"]
            self.assertEqual(sent, {"embeddable": True, "license": "youtube", "publicStatsViewable": True,
                                    "selfDeclaredMadeForKids": False, "privacyStatus": "private",
                                    "publishAt": friday, "containsSyntheticMedia": True})
            self.assertEqual(upload_youtube.ledger()["job"]["publish_at"], friday)
            following = publish.next_slot(datetime(2026, 12, 30, tzinfo=timezone.utc), {friday})
            self.assertTrue(following.startswith("2027-01-05T"))
            with self.assertRaisesRegex(ValueError, "already"):
                publish.publish("abcdefghijk", youtube)

    def test_auto_fills_one_slot_with_the_best_judged_private_video(self):
        folder = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        ok = {"uploadStatus": "processed", "privacyStatus": "private"}
        live, entries = {}, {}

        def add(job, score, watch=8, status=ok, **row):
            video = job.ljust(11, "x")
            entries[job] = {"stage": "recorded", "topic": job, "video_sha256": "a", "id": video,
                            "status": {"privacyStatus": "private"}, **row}
            if status:
                live[video] = dict(status)
            (root / job).mkdir()
            (root / job / "idea.json").write_text(json.dumps({"watchability_score": watch}))
            (root / job / "script_critique.json").write_text(json.dumps(
                {"passed": True, "round2": {"a": {"scores": {"fluency": score, "coherence": score}}}}))
            return video

        add("public", 5, status={**ok, "privacyStatus": "public"})
        add("deleted", 5, status=None)
        add("stopped", 5, publish_at="2026-12-01T18:00:00Z")
        add("low", 3)
        add("tie", 4, watch=7)
        best, second = add("best", 4, watch=9), "tie".ljust(11, "x")
        path = root / "uploads.json"
        path.write_text(json.dumps(entries))

        class Videos:
            def list(self, part, id):
                return MagicMock(execute=lambda: {"items": [
                    {"id": v, "status": live[v]} for v in id.split(",") if v in live]})

            def update(self, part, body):
                live[body["id"]].update(body["status"])
                return MagicMock(execute=lambda: {"status": body["status"]})

        youtube = MagicMock(videos=Videos)
        saturday = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
        with patch.object(publish, "LEDGER", path), patch.object(upload_youtube, "LEDGER", path), \
                patch.object(publish, "JOBS", root):
            self.assertEqual(publish.auto(youtube, saturday), best)
            self.assertTrue(live[best]["publishAt"].startswith("2027-01-05T"))
            self.assertIsNone(publish.auto(youtube, saturday))  # daily repeat changes nothing
            del live[best]["publishAt"]  # the owner stopped it in Studio: next best, same slot
            self.assertEqual(publish.auto(youtube, saturday), second)
            self.assertTrue(live[second]["publishAt"].startswith("2027-01-05T"))
            live[second] = {**ok, "privacyStatus": "public"}
            self.assertEqual(publish.auto(youtube, datetime(2027, 1, 6, tzinfo=timezone.utc)), "low".ljust(11, "x"))
            live["low".ljust(11, "x")]["privacyStatus"] = "public"
            self.assertIsNone(publish.auto(youtube, datetime(2027, 1, 9, tzinfo=timezone.utc)))


if __name__ == "__main__":
    unittest.main()
