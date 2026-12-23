"""Trend cache expires and never treats malformed data as a usable hit."""
import json
import os
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch

import fetch_trending


class TrendCacheTest(unittest.TestCase):
    def test_hit_expiry_and_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "trends.json"
            items = [{"title": "خبر", "source": "wikimedia"}]
            fetch_trending._save_trends(path, items)
            self.assertEqual(fetch_trending._cached_trends(path), items)
            old = time.time() - fetch_trending.TREND_TTL_SECONDS - 1
            os.utime(path, (old, old))
            self.assertIsNone(fetch_trending._cached_trends(path))
            path.write_text(json.dumps({"bad": True}), encoding="utf-8")
            self.assertIsNone(fetch_trending._cached_trends(path))

    def test_main_reuses_cached_sources(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            with (patch.object(fetch_trending, "CACHE_DIR", root / "cache"),
                  patch.object(fetch_trending, "WORK", root / "work"),
                  patch.object(fetch_trending, "TOKEN_PATH", root / "missing-token"),
                  patch.object(fetch_trending, "fetch_wikimedia_trending",
                               return_value=([{"title": "خبر", "source": "wikimedia"}], True)) as fetch):
                fetch_trending.main()
                fetch_trending.main()
                self.assertEqual(fetch.call_count, 1)

    def test_empty_and_partial_fetches_are_retried(self) -> None:
        items = [{"title": "خبر", "source": "wikimedia"}]
        for incomplete in ([], items):
            with self.subTest(incomplete=incomplete), tempfile.TemporaryDirectory() as folder:
                root = pathlib.Path(folder)
                with (patch.object(fetch_trending, "CACHE_DIR", root / "cache"),
                      patch.object(fetch_trending, "WORK", root / "work"),
                      patch.object(fetch_trending, "fetch_wikimedia_trending",
                                   return_value=([], False) if not incomplete else (items, True)) as wiki,
                      patch.object(fetch_trending, "fetch_youtube_trending",
                                   side_effect=[([], False), (items, True)]) as youtube):
                    fetch_trending.main()
                    output = root / "work" / "trending.json"
                    self.assertEqual(json.loads(output.read_text()), incomplete)
                    self.assertFalse((root / "cache").exists())
                    wiki.return_value = (items, True)
                    fetch_trending.main()
                    fetch_trending.main()
                    self.assertEqual(youtube.call_count, 2)

    def test_cache_path_conflict_preserves_advisory_output(self) -> None:
        items = [{"title": "خبر", "source": "wikimedia"}]
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            cache = root / "blocked"
            cache.write_text("file where directory should be")
            with (patch.object(fetch_trending, "CACHE_DIR", cache),
                  patch.object(fetch_trending, "WORK", root / "work"),
                  patch.object(fetch_trending, "TOKEN_PATH", root / "missing-token"),
                  patch.object(fetch_trending, "fetch_wikimedia_trending",
                               return_value=(items, True)),
                  patch("sys.stderr") as stderr):
                fetch_trending.main()
                self.assertEqual(json.loads((root / "work/trending.json").read_text()), items)
                stderr.write.assert_any_call("TRENDING: cache rejected: NotADirectoryError")
                stderr.write.assert_any_call("TRENDING: cache write skipped: FileExistsError")


if __name__ == "__main__":
    unittest.main()
