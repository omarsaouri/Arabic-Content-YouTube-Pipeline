"""Commons transport is mocked; image decoding, hashes and plan validation are real."""
import io
import json
from pathlib import Path
import tempfile
import unittest
import subprocess

from PIL import Image

import fetch_licensed_visuals as visuals
from build_zoom_clips import shot_command


class Response:
    def __init__(self, payload=None, content=b""):
        self.payload, self.content = payload, content

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class Commons:
    def __init__(self, bad_license=False, missing=False):
        self.searches = 0
        self.bad_license, self.missing = bad_license, missing
        self.images = {}

    def get(self, url, **kwargs):
        if url == visuals.API:
            segment = self.searches
            self.searches += 1
            pages = {}
            for n in range(3 if self.missing else 4):
                title = f"File:fortress Place{segment} landmark image{n}.jpg"
                image_url = f"https://upload.wikimedia.org/wikipedia/commons/{segment}/{n}.jpg"
                picture = Image.new("RGB", (1280, 720), (20 + segment * 6, 40 + n * 9, 80))
                picture.paste((170 + n * 15, 190 - segment * 8, 210), (640, 0, 1280, 720))
                data = io.BytesIO()
                picture.save(data, format="JPEG")
                self.images[image_url] = data.getvalue()
                fields = {"LicenseShortName": "CC BY 4.0" if not self.bad_license else "All rights reserved",
                          "LicenseUrl": "https://creativecommons.org/licenses/by/4.0/",
                          "Artist": "Archive Photographer", "Credit": "Archive Photographer / Commons",
                          "ImageDescription": f"fortress Place{segment} landmark exterior view {n}"}
                pages[str(n)] = {"title": title, "imageinfo": [{"mime": "image/jpeg",
                    "descriptionurl": "https://commons.wikimedia.org/wiki/" + title.replace(" ", "_"),
                    "thumburl": image_url,
                    "extmetadata": {k: {"value": v} for k, v in fields.items()}}]}
            return Response({"query": {"pages": pages}})
        return Response(content=self.images[url])


class LicensedVisuals(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(folder.cleanup)
        self.job = Path(folder.name)
        script = {"subtopics": [{"image_prompt_en": f"fortress Place{i} landmark"} for i in range(8)]}
        self.job.joinpath("script.json").write_text(json.dumps(script))
        timeline = []
        for i in range(8):
            start = i * 50.0
            timeline.append({"key": f"sub{i}", "start": start, "end": start + 50,
                "duration": 50, "words": [{"text": f"كلمة{i}_{n}", "start": start + n,
                                           "end": start + n + .5} for n in range(50)]})
        self.job.joinpath("timeline.json").write_text(json.dumps(timeline, ensure_ascii=False))

    def test_full_plan_and_safe_rerun(self):
        result = visuals.build(self.job, Commons())
        self.assertEqual(len(result["shots"]), 80)
        self.assertEqual(len(result["sources"]), 32)
        self.assertEqual(result["shots"][9]["word_index"], 45)
        self.assertEqual(len(list((self.job / "visual_assets").glob("*.jpg"))), 32)
        from visual_plan import validate
        timeline = json.loads((self.job / "timeline.json").read_text())
        (self.job / "script.json").write_text('{"changed": true}')
        with self.assertRaisesRegex(ValueError, "no longer matches"):
            validate(self.job, timeline)

    def test_real_detail_render(self):
        visuals.build(self.job, Commons())
        shot = json.loads((self.job / "visual_plan.json").read_text())["segments"]["sub0"][1]
        output = self.job / "detail.mp4"
        subprocess.run(shot_command(shot, self.job, 30, output),
                       capture_output=True, check=True, timeout=90)
        probe = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                                "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(output)],
                               capture_output=True, text=True, check=True, timeout=20)
        self.assertEqual(probe.stdout.strip(), "30")
        with self.assertRaisesRegex(ValueError, "already exists"):
            visuals.build(self.job, Commons())
        self.assertEqual(len(list((self.job / "visual_assets").glob("*.jpg"))), 32)

    def test_missing_rights_or_images_never_publish(self):
        for client in (Commons(bad_license=True), Commons(missing=True)):
            with self.subTest(client=client.__dict__):
                with self.assertRaisesRegex(ValueError, "fewer than four"):
                    visuals.build(self.job, client)
                self.assertFalse((self.job / "visual_plan.json").exists())
                self.assertFalse((self.job / "visual_assets").exists())

    def test_reject_metadata_and_unsafe_subject(self):
        client = Commons()
        page = next(iter(client.get(visuals.API).json()["query"]["pages"].values()))
        self.assertIsNotNone(visuals.candidate(page, ["fortress", "place0"], ["place0"], set()))
        page["imageinfo"][0]["extmetadata"]["LicenseShortName"]["value"] = "CC BY-NC 4.0"
        self.assertIsNone(visuals.candidate(page, ["fortress", "place0"], ["place0"], set()))
        page["imageinfo"][0]["extmetadata"]["LicenseShortName"]["value"] = "CC BY 4.0"
        page["title"] += " prophet"
        self.assertIsNone(visuals.candidate(page, ["fortress", "place0"], ["place0"], set()))

    def test_london_2021_rejected_for_jeddah_2009(self):
        client = Commons()
        page = next(iter(client.get(visuals.API).json()["query"]["pages"].values()))
        page["title"] = "File:Flooded street in London 2021.jpg"
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = (
            "Flooded street in London during the 2021 flood")
        prompt = "flooded street in Jeddah 2009 aerial photo"
        self.assertIsNone(visuals.candidate(page, visuals.terms(prompt),
                                           *visuals.named_evidence(prompt)))
        page["title"] = "File:Flooded street in Jeddah 2009.jpg"
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = (
            "Flooded street in Jeddah during the 2009 flood")
        self.assertIsNotNone(visuals.candidate(page, visuals.terms(prompt),
                                              *visuals.named_evidence(prompt)))
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] += " London 2021"
        self.assertIsNone(visuals.candidate(page, visuals.terms(prompt),
                                           *visuals.named_evidence(prompt)))
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = (
            "Flooded street in london during the 2009 flood in Jeddah")
        self.assertIsNone(visuals.candidate(page, visuals.terms(prompt),
                                           *visuals.named_evidence(prompt)))


if __name__ == "__main__":
    unittest.main()
