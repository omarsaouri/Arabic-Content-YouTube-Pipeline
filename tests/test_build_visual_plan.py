"""Offline package alignment, rejection and retry checks."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

import build_visual_plan


class ReviewedPackage(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.job = root / "job"
        self.job.mkdir()
        self.packages = root / "packages"
        script = self.job / "script.json"
        script.write_text('{"intro":"fixture","subtopics":[]}', encoding="utf-8")
        self.script_sha = hashlib.sha256(script.read_bytes()).hexdigest()
        self.package_dir = self.packages / self.script_sha
        (self.package_dir / "visual_assets").mkdir(parents=True)
        source = {"url": "https://example.org/archive", "title": "Archive",
                  "creator": "Archivist", "credit": "Archivist / Archive",
                  "license": "CC-BY-4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
                  "claim": "Reviewed illustration of the narrated place"}
        timeline = []
        segments = {}
        for i in range(8):
            start = i * 50.0
            words = [{"text": f"كلمة{i}_{j}", "start": start + j, "end": start + j + .5}
                     for j in range(50)]
            timeline.append({"key": f"sub{i}", "start": start, "end": start + 50,
                             "duration": 50, "words": words})
            image = self.package_dir / f"visual_assets/image{i}.png"
            Image.new("RGB", (1280, 720), (i * 20, 30, 80)).save(image)
            segments[f"sub{i}"] = [{"id": f"moment-{i}-{j}", "anchor": words[j * 5]["text"],
                                      "kind": "text", "text": f"حكاية مختلفة {i} {j}",
                                      "source": source} for j in range(10)]
            segments[f"sub{i}"][0] = {"id": f"image-{i}", "anchor": words[0]["text"],
                                      "kind": "image", "asset": f"visual_assets/image{i}.png",
                                      "sha256": hashlib.sha256(image.read_bytes()).hexdigest(),
                                      "source": source}
        (self.job / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False))
        self.package = {"schema": 1, "script_sha256": self.script_sha,
                        "review": {"script_sha256": self.script_sha, "reviewer": "Fixture reviewer",
                                   "reviewed_at": "2026-12-22T20:00:00Z", "rights_checked": True,
                                   "safety_checked": True}, "segments": segments}
        self.save()

    def save(self) -> None:
        (self.package_dir / "package.json").write_text(json.dumps(self.package, ensure_ascii=False))

    def test_valid_build_and_safe_retry(self) -> None:
        result = build_visual_plan.build(self.job, self.packages)
        self.assertEqual(len(result["shots"]), 80)
        self.assertEqual(result["shots"][11]["word_index"], 5)
        before = (self.job / "visual_plan.json").read_bytes()
        self.assertEqual(build_visual_plan.build(self.job, self.packages)["plan_sha256"], result["plan_sha256"])
        self.assertEqual((self.job / "visual_plan.json").read_bytes(), before)
        self.package["segments"]["sub0"][1]["text"] = "تغيير لاحق"
        self.save()
        with self.assertRaisesRegex(ValueError, "package changed"):
            build_visual_plan.build(self.job, self.packages)
        self.assertEqual((self.job / "visual_plan.json").read_bytes(), before)
        self.package["segments"]["sub0"][1]["text"] = "حكاية مختلفة 0 1"
        self.save()
        self.assertEqual(build_visual_plan.build(self.job, self.packages)["plan_sha256"], result["plan_sha256"])
        (self.package_dir / "package.json").unlink()
        with self.assertRaisesRegex(ValueError, "package changed"):
            build_visual_plan.build(self.job, self.packages)
        self.assertEqual((self.job / "visual_plan.json").read_bytes(), before)

    def test_mismatch_missing_and_review_hold(self) -> None:
        cases = [lambda: self.package.update(script_sha256="0" * 64),
                 lambda: self.package["review"].update(rights_checked=False),
                 lambda: self.package["segments"]["sub0"][1].update(anchor="غير موجود"),
                 lambda: self.package["segments"]["sub0"][1].update(anchor="كلمة0_49"),
                 lambda: self.package["segments"]["sub0"][1].update(word_index=5),
                 lambda: self.package["segments"]["sub0"][0].update(sha256="0" * 64),
                 lambda: self.package["segments"]["sub0"][0]["source"].update(license="unknown")]
        pristine = json.dumps(self.package)
        for change in cases:
            self.package = json.loads(pristine)
            change()
            self.save()
            with self.assertRaises((ValueError, FileNotFoundError)):
                build_visual_plan.build(self.job, self.packages)
            self.assertFalse((self.job / "visual_plan.json").exists())
        self.package = json.loads(pristine)
        self.save()
        (self.package_dir / "visual_assets/image0.png").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            build_visual_plan.build(self.job, self.packages)

    def test_ambiguous_anchor_and_existing_assets_hold(self) -> None:
        timeline_path = self.job / "timeline.json"
        timeline = json.loads(timeline_path.read_text())
        timeline[0]["words"][6]["text"] = timeline[0]["words"][5]["text"]
        timeline[0]["words"][6]["start"] = timeline[0]["words"][5]["start"] + .1
        timeline_path.write_text(json.dumps(timeline, ensure_ascii=False))
        with self.assertRaisesRegex(ValueError, "2 matches"):
            build_visual_plan.build(self.job, self.packages)
        timeline[0]["words"][6]["text"] = "مختلفة"
        timeline_path.write_text(json.dumps(timeline, ensure_ascii=False))
        (self.job / "visual_assets").mkdir()
        (self.job / "visual_assets/other.png").write_bytes(b"not reviewed")
        with self.assertRaisesRegex(ValueError, "differ"):
            build_visual_plan.build(self.job, self.packages)

    def test_missing_package_and_unreviewed_extra_asset_hold(self) -> None:
        with self.assertRaises(FileNotFoundError):
            build_visual_plan.build(self.job, self.job / "absent")
        extra = self.package_dir / "visual_assets/unreviewed.png"
        extra.write_bytes(b"unreviewed")
        with self.assertRaisesRegex(ValueError, "inventory"):
            build_visual_plan.build(self.job, self.packages)
        self.assertFalse((self.job / "visual_plan.json").exists())

    def test_generated_plan_binds_script_and_manual_plan_remains_authoritative(self) -> None:
        build_visual_plan.build(self.job, self.packages)
        script = self.job / "script.json"
        script.write_text('{"intro":"changed","subtopics":[]}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Script changed"):
            build_visual_plan.build(self.job, self.packages)
        plan_path = self.job / "visual_plan.json"
        manual = json.loads(plan_path.read_text())
        del manual["package_sha256"]
        del manual["script_sha256"]
        del manual["review"]
        plan_path.write_text(json.dumps(manual, ensure_ascii=False))
        before = plan_path.read_bytes()
        self.assertEqual(len(build_visual_plan.build(self.job, self.job / "absent")["shots"]), 80)
        self.assertEqual(plan_path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
