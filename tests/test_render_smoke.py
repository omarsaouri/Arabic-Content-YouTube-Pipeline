"""Actual 20-second media plus fail-closed synthetic private-test checks."""
import json
from pathlib import Path
import shutil
import unittest

import render_smoke


class RenderSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.original = render_smoke.ROOT / ".toolchain-bootstrap" / "test-smoke-source"
        cls.result = render_smoke.render(cls.original)

    def setUp(self) -> None:
        self.folder = render_smoke.ROOT / ".toolchain-bootstrap" / "test-smoke-copy"
        if self.folder.exists():
            shutil.rmtree(self.folder)
        shutil.copytree(self.original, self.folder)

    def tearDown(self) -> None:
        shutil.rmtree(self.folder)

    def test_actual_arabic_render(self) -> None:
        self.assertEqual(self.result["frames"], 500)
        self.assertAlmostEqual(render_smoke.verify(self.folder)["duration"], 20, delta=.1)

    def test_changed_video_rejected(self) -> None:
        with (self.folder / "arabic-20s.mp4").open("ab") as out:
            out.write(b"altered")
        with self.assertRaisesRegex(ValueError, "input changed"):
            render_smoke.verify(self.folder)

    def test_changed_captions_rejected(self) -> None:
        (self.folder / "captions.ass").write_text("caption changed")
        with self.assertRaisesRegex(ValueError, "input changed"):
            render_smoke.verify(self.folder)

    def test_nonprivate_attempt_rejected(self) -> None:
        manifest = self.folder / "manifest.json"
        data = json.loads(manifest.read_text())
        data["privacy"] = "public"
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "private synthetic test"):
            render_smoke.verify(self.folder)

    def test_implicit_test_rejected(self) -> None:
        manifest = self.folder / "manifest.json"
        data = json.loads(manifest.read_text())
        data["test_only"] = False
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "private synthetic test"):
            render_smoke.verify(self.folder)
