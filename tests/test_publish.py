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


if __name__ == "__main__":
    unittest.main()
