"""The voice cache must reuse exact inputs and reject damaged audio."""
import pathlib
import tempfile
import unittest
from unittest.mock import patch

import synthesize_audio


class VoiceCacheTest(unittest.TestCase):
    def test_exact_reuse_and_integrity(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            source, output = root / "source.mp3", root / "output.mp3"
            source.write_bytes(b"audio bytes")
            words = [{"text": "مرحبا", "start": 0.0, "end": 0.5}]
            with patch.object(synthesize_audio, "CACHE_DIR", root / "cache"):
                synthesize_audio.save_segment_cache("cedar", "مرحبا", source, words)
                self.assertEqual(synthesize_audio.cached_segment("cedar", "مرحبا", output), words)
                self.assertEqual(output.read_bytes(), source.read_bytes())
                self.assertIsNone(synthesize_audio.cached_segment("cedar", "different", root / "other.mp3"))
                self.assertIsNone(synthesize_audio.cached_segment("coral", "مرحبا", root / "other.mp3"))
                key = synthesize_audio.voice_cache_key("cedar", "مرحبا")
                (root / "cache" / f"{key}.mp3").write_bytes(b"tampered")
                self.assertIsNone(synthesize_audio.cached_segment("cedar", "مرحبا", output))


if __name__ == "__main__":
    unittest.main()
