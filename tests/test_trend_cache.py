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
                               return_value=[{"title": "خبر", "source": "wikimedia"}]) as fetch):
                fetch_trending.main()
                fetch_trending.main()
                self.assertEqual(fetch.call_count, 1)


if __name__ == "__main__":
    unittest.main()
