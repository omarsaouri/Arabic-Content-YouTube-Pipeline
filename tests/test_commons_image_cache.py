"""Commons image reuse keeps integrity checks and avoids repeat downloads."""
import io
import os
import pathlib
import tempfile
import time
import unittest

from PIL import Image

import fetch_licensed_visuals


class FakeResponse:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def raise_for_status(self) -> None:
        pass


class FakeSession:
    def __init__(self, content: bytes) -> None:
        self.content = content
        self.calls = 0

    def get(self, *args: object, **kwargs: object) -> FakeResponse:
        self.calls += 1
        return FakeResponse(self.content)


class CommonsImageCacheTest(unittest.TestCase):
    def test_reuse_and_tamper_refetch(self) -> None:
        buffer = io.BytesIO()
        Image.new("RGB", (1280, 720), "blue").save(buffer, "PNG")
        session = FakeSession(buffer.getvalue())
        with tempfile.TemporaryDirectory() as folder:
            cache = pathlib.Path(folder)
            url = "https://upload.wikimedia.org/example.png"
            revision = ("1" * 40, "2026-12-20T00:00:00Z")
            self.assertEqual(fetch_licensed_visuals.download(url, session, cache, revision=revision).size,
                             (1280, 720))
            self.assertEqual(fetch_licensed_visuals.download(url, session, cache, revision=revision).size,
                             (1280, 720))
            self.assertEqual(session.calls, 1)
            next(cache.glob("*.bin")).write_bytes(b"damaged")
            self.assertEqual(fetch_licensed_visuals.download(url, session, cache, revision=revision).size,
                             (1280, 720))
            self.assertEqual(session.calls, 2)
            old = time.time() - fetch_licensed_visuals.IMAGE_CACHE_TTL_SECONDS - 1
            metadata = next(cache.glob("*.json"))
            os.utime(metadata, (old, old))
            self.assertEqual(fetch_licensed_visuals.download(url, session, cache, revision=revision).size,
                             (1280, 720))
            self.assertEqual(session.calls, 3)

    def test_changed_revision_and_missing_revision_fetch_same_url_again(self) -> None:
        blue = io.BytesIO()
        red = io.BytesIO()
        Image.new("RGB", (1280, 720), "blue").save(blue, "PNG")
        Image.new("RGB", (1280, 720), "red").save(red, "PNG")
        session = FakeSession(blue.getvalue())
        with tempfile.TemporaryDirectory() as folder:
            cache = pathlib.Path(folder)
            url = "https://upload.wikimedia.org/example.png"
            original = ("1" * 40, "2026-12-20T00:00:00Z")
            replacement = ("2" * 40, "2026-12-21T00:00:00Z")
            fetch_licensed_visuals.download(url, session, cache, revision=original)
            session.content = red.getvalue()
            direct = fetch_licensed_visuals.download(url, session, cache)
            self.assertEqual(direct.getpixel((0, 0)), (255, 0, 0))
            self.assertEqual(len(list(cache.glob("*.bin"))), 1)
            updated = fetch_licensed_visuals.download(url, session, cache, revision=replacement)
            self.assertEqual(updated.getpixel((0, 0)), (255, 0, 0))
            fetch_licensed_visuals.download(url, session, cache, revision=replacement)
            self.assertEqual(session.calls, 3)


if __name__ == "__main__":
    unittest.main()
