"""Offline contract, rejection and ffmpeg command tests for OMA-14."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import build_zoom_clips
import visual_plan


class VisualPlan(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(temp.cleanup)
        self.job = Path(temp.name)
        (self.job / "visual_assets").mkdir()
        self.asset = self.job / "visual_assets/archive.png"
        Image.new("RGB", (1280, 720), "navy").save(self.asset)
        self.sha = hashlib.sha256(self.asset.read_bytes()).hexdigest()
        self.source = dict(url="https://example.org/archive", title="Archive item",
                           creator="Archivist", credit="Archivist / Archive",
                           license="CC-BY-4.0", license_url="https://creativecommons.org/licenses/by/4.0/",
                           claim="This frame illustrates the sourced building")
        self.timeline = []
        segments = {}
        for i in range(8):
            start = i * 50.0
            self.timeline.append(dict(key=f"sub{i}", start=start, end=start + 50,
                                      duration=50.0, words=[dict(start=start + j, end=start + j + .5,
                                                                 text="كلمة") for j in range(50)]))
            segments[f"sub{i}"] = [dict(id=f"moment-{i}-{j}", word_index=j * 5,
                                         kind="text", text=f"الحكاية {i} {j}", source=self.source)
                                   for j in range(10)]
        segments["sub0"][0] = dict(id="archive-full", word_index=0, kind="image",
                                    asset="visual_assets/archive.png", sha256=self.sha, source=self.source)
        segments["sub0"][1] = dict(id="archive-detail", word_index=5, kind="detail",
                                    asset="visual_assets/archive.png", sha256=self.sha,
                                    crop=[100, 80, 640, 360], source=self.source)
        for i in range(1, 8):
            path = self.job / f"visual_assets/archive{i}.png"
            Image.new("RGB", (1280, 720), (i * 23, 40, 90)).save(path)
            segments[f"sub{i}"][0] = dict(id=f"archive-{i}", word_index=0,
                                             kind="image", asset=f"visual_assets/archive{i}.png",
                                             sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                             source=self.source)
        self.plan = dict(schema=1, segments=segments)
        (self.job / "bubble_positions.json").write_text(json.dumps({
            str(i): {"cx": [240, 720, 1200, 1680][i % 4],
                     "cy": [300, 760][i // 4]} for i in range(8)}))
        self.save()

    def save(self) -> None:
        (self.job / "visual_plan.json").write_text(json.dumps(self.plan, ensure_ascii=False))

    def test_valid_and_command_timing(self) -> None:
        record = visual_plan.validate(self.job, self.timeline)
        self.assertEqual(len(record["shots"]), 80)
        self.assertEqual(len(record["grid"]), 8)
        self.assertEqual(record["sources"]["visual_assets/archive.png"]["sha256"], self.sha)
        image = self.plan["segments"]["sub0"][0]
        detail = self.plan["segments"]["sub0"][1]
        command = build_zoom_clips.shot_command(detail, self.job, 150, self.job / "clip.mp4")
        self.assertIn("crop=640:360:100:80", command[command.index("-vf") + 1])
        self.assertEqual(command[command.index("-frames:v") + 1], "150")
        with patch.object(build_zoom_clips, "WORK", self.job), patch.object(
                build_zoom_clips, "CLIPS_DIR", self.job / "clips"), patch.object(
                build_zoom_clips, "_run") as run, patch.object(build_zoom_clips, "card_image"):
            (self.job / "clips").mkdir()
            build_zoom_clips.build_story_clip(self.timeline[0], self.plan["segments"]["sub0"])
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(len(commands), 11)
        self.assertEqual([int(c[c.index("-frames:v") + 1]) for c in commands[:10]], [150] * 10)
        self.assertIn("zoompan", commands[0][commands[0].index("-filter_complex") + 1])
        self.assertIn("zoompan", commands[9][commands[9].index("-filter_complex") + 1])
        self.assertIn("-vf", commands[1])
        self.assertEqual(commands[-1][commands[-1].index("-c") + 1], "copy")
        self.assertEqual(image["sha256"], self.sha)

    def test_invalid_plan_holds(self) -> None:
        mutations = [
            lambda: self.plan["segments"]["sub2"].pop(),
            lambda: self.plan["segments"]["sub0"][1].update(word_index=9),
            lambda: self.plan["segments"]["sub1"][1].update(id="archive-full"),
            lambda: self.plan["segments"]["sub0"][1].update(crop=[1100, 600, 640, 360]),
            lambda: self.plan["segments"]["sub0"][2].update(
                kind="detail", asset="visual_assets/archive.png", sha256=self.sha,
                crop=[120, 100, 640, 360]),
            lambda: self.plan["segments"]["sub0"][0].update(sha256="0" * 64),
            lambda: self.plan["segments"]["sub0"][0]["source"].update(license="unknown"),
            lambda: self.plan["segments"]["sub0"][0].update(asset="visual_assets/../../secret.png"),
        ]
        original = json.dumps(self.plan)
        for mutate in mutations:
            self.plan = json.loads(original)
            mutate()
            self.save()
            with self.assertRaises((ValueError, FileNotFoundError)):
                visual_plan.validate(self.job, self.timeline)

    def test_missing_plan_and_asset_hold(self) -> None:
        self.plan["segments"]["sub0"][0]["asset"] = "visual_assets/archive.png"
        self.save()
        (self.job / "visual_plan.json").unlink()
        with self.assertRaises(FileNotFoundError):
            visual_plan.validate(self.job, self.timeline)
        self.save()
        self.asset.unlink()
        with self.assertRaises(ValueError):
            visual_plan.validate(self.job, self.timeline)

    def test_frame_probe_rejects_truncated_clip(self) -> None:
        with patch.object(build_zoom_clips.subprocess, "run", return_value=Mock(stdout="149\n")):
            with self.assertRaisesRegex(RuntimeError, "149 frames, expected 150"):
                build_zoom_clips.assert_clip_frames(self.job / "clip.mp4", 150)


if __name__ == "__main__":
    unittest.main()
