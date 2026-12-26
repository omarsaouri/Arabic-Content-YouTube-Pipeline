import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import publish
import upload_youtube


class Publish(unittest.TestCase):
    def test_only_a_finished_ledger_video_goes_public_and_keeps_its_settings(self):
        folder = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "uploads.json"
        path.write_text(json.dumps({"job": {"stage": "recorded", "topic": "t", "video_sha256": "a",
                                            "id": "abcdefghijk", "status": {"privacyStatus": "private"}}}))
        youtube = MagicMock()
        status = {"uploadStatus": "processed", "privacyStatus": "private", "embeddable": True,
                  "license": "youtube", "publicStatsViewable": True, "selfDeclaredMadeForKids": False}
        youtube.videos().list().execute.return_value = {"items": [{"status": status}]}
        youtube.videos().update().execute.return_value = {"status": {"privacyStatus": "public"}}
        youtube.videos().update.reset_mock()
        with patch.object(publish, "LEDGER", path), patch.object(upload_youtube, "LEDGER", path):
            with self.assertRaises(ValueError):
                publish.publish("not-in-list", youtube)
            youtube.videos().update.assert_not_called()
            publish.publish("abcdefghijk", youtube)
            sent = youtube.videos().update.call_args.kwargs["body"]["status"]
            self.assertEqual(sent, {"embeddable": True, "license": "youtube", "publicStatsViewable": True,
                                    "selfDeclaredMadeForKids": False, "privacyStatus": "public",
                                    "containsSyntheticMedia": True})
            self.assertTrue(upload_youtube.ledger()["job"]["published"])


if __name__ == "__main__":
    unittest.main()
