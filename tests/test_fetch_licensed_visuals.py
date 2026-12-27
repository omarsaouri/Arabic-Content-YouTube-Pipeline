"""Commons transport is mocked; image decoding, hashes and plan validation are real."""
from contextlib import redirect_stderr
from copy import deepcopy
import io
import json
from pathlib import Path
import random
import tempfile
import unittest
import subprocess
from unittest.mock import patch

from PIL import Image

import fetch_licensed_visuals as visuals
import scenes
import generate_script
import studio
from build_zoom_clips import shot_command
from critique_script import AXES
from generate_script import validate_script
from topics import FLOORS
import visual_query


class Response:
    def __init__(self, payload=None, content=b""):
        self.payload, self.content = payload, content

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class Commons:
    def __init__(self, bad_license=False, missing=False, bad_place=None,
                 bad_subject=None, bad_year=None, missing_credit=False):
        self.searches = 0
        self.bad_license, self.missing = bad_license, missing
        self.bad_place, self.bad_subject, self.bad_year = bad_place, bad_subject, bad_year
        self.missing_credit = missing_credit
        self.images = {}

    def get(self, url, **kwargs):
        if url == visuals.API:
            segment = self.searches
            self.searches += 1
            parts = kwargs.get("params", {}).get("gsrsearch", "fortress Lisbon").split()
            parts = [part for part in parts if part != "filetype:bitmap"]
            year = parts.pop() if parts[-1].isdigit() else ""
            subject, place = parts[0], " ".join(parts[1:])
            subject = self.bad_subject or subject
            place = self.bad_place or place
            year = str(self.bad_year) if self.bad_year is not None else year
            pages = {}
            for n in range(3 if self.missing else 4):
                title = f"File:{subject} in {place} {year} image{segment}-{n}.jpg"
                image_url = f"https://upload.wikimedia.org/wikipedia/commons/{segment}/{n}.jpg"
                picture = Image.new("RGB", (1280, 720), (20 + segment * 6, 40 + n * 9, 80))
                picture.paste((170 + n * 15, 190 - segment * 8, 210), (640, 0, 1280, 720))
                data = io.BytesIO()
                picture.save(data, format="JPEG")
                self.images[image_url] = data.getvalue()
                fields = {"LicenseShortName": "CC BY 4.0" if not self.bad_license else "All rights reserved",
                          "LicenseUrl": "https://creativecommons.org/licenses/by/4.0/",
                          "Artist": "Archive Photographer", "Credit": "Archive Photographer / Commons",
                          "ImageDescription": f"{subject} in {place} {year} view {segment}-{n}"}
                if self.missing_credit:
                    del fields["Credit"]
                pages[str(n)] = {"title": title, "imageinfo": [{"mime": "image/jpeg",
                    "descriptionurl": "https://commons.wikimedia.org/wiki/" + title.replace(" ", "_"),
                    "thumburl": image_url,
                    "extmetadata": {k: {"value": v} for k, v in fields.items()}}]}
            return Response({"query": {"pages": pages}})
        return Response(content=self.images[url])


class LicensedVisuals(unittest.TestCase):
    PLACES = ("Lisbon", "Jeddah", "Marrakesh", "Cairo", "Fez", "Tunis", "Rabat", "Aleppo")

    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(folder.cleanup)
        self.job = Path(folder.name)
        script = {"subtopics": [{"image_prompt_en": f"fortress in {place} archival photograph",
                 "narration": f"story about {place}",
                 "visual_evidence": {"subject_en": "fortress", "place_en": place,
                                     "event_year": None}} for place in self.PLACES]}
        self.job.joinpath("script.json").write_text(json.dumps(script))
        timeline = []
        for i in range(8):
            start = i * 50.0
            timeline.append({"key": f"sub{i}", "start": start, "end": start + 50,
                "duration": 50, "words": [{"text": f"كلمة{i}_{n}", "start": start + n,
                                           "end": start + n + .5} for n in range(50)]})
        self.job.joinpath("timeline.json").write_text(json.dumps(timeline, ensure_ascii=False))

        self.draws = 0
        prompts = {f"sub{i}": [f"scene {n} of segment {i} with boats and workers" for n in range(5)]
                   for i in range(8)}
        for p in (patch.object(scenes, "ask_json", return_value={"segments": prompts}),
                  patch.object(scenes, "make_images", self.draw),
                  patch.object(visuals, "SEARCH_BACKOFF", 0)):
            p.start()
            self.addCleanup(p.stop)

    def draw(self, prompts, style, folder):
        paths = []
        for i, _ in enumerate(prompts):
            self.draws += 1
            small = Image.new("L", (32, 18))
            rng = random.Random(self.draws)
            small.putdata([rng.randrange(256) for _ in range(32 * 18)])
            path = folder / f"scene{i}.png"
            small.resize((1280, 720)).convert("RGB").save(path)
            paths.append(path)
        return paths

    def set_all_evidence(self, subject, place, year):
        script = json.loads((self.job / "script.json").read_text())
        for sub in script["subtopics"]:
            sub["image_prompt_en"] = f"{subject} in {place} {year} archive photograph"
            sub["visual_evidence"] = {"subject_en": subject, "place_en": place,
                                      "event_year": year}
        (self.job / "script.json").write_text(json.dumps(script))

    def test_full_plan_mixes_photos_and_labelled_scenes(self):
        result = visuals.build(self.job, Commons())
        self.assertEqual(len(result["shots"]), 64)
        self.assertEqual(len(result["sources"]), 40)
        generated = [s for s in result["sources"].values() if s.get("generated")]
        self.assertEqual(len(generated), self.draws)
        self.assertGreaterEqual(len(generated), 24)
        self.assertLess(len(generated), 40)
        from visual_plan import validate
        timeline = json.loads((self.job / "timeline.json").read_text())
        plan = json.loads((self.job / "visual_plan.json").read_text())
        for shot in plan["segments"]["sub0"]:
            shot.update(asset=plan["segments"]["sub0"][0]["asset"],
                        sha256=plan["segments"]["sub0"][0]["sha256"])
        (self.job / "visual_plan.json").write_text(json.dumps(plan))
        with self.assertRaisesRegex(ValueError, "fewer than 5 different"):
            validate(self.job, timeline)
        (self.job / "script.json").write_text('{"changed": true}')
        with self.assertRaisesRegex(ValueError, "no longer matches"):
            validate(self.job, timeline)

    def test_archive_photos_are_off_by_default(self):
        with patch.object(visuals.requests, "Session", side_effect=lambda: Commons()):
            result = visuals.build(self.job)
        self.assertTrue(all(s.get("generated") for s in result["sources"].values()))
        self.assertEqual(self.draws, 40)

    def test_busy_search_is_an_error_not_an_empty_result(self):
        class Busy(Commons):
            def get(self, url, **kwargs):
                self.searches += 1
                return Response({"error": {"code": "cirrussearch-too-busy-error"}})
        client = Busy()
        evidence = {"subject_en": "fortress", "place_en": "Lisbon", "event_year": None}
        with self.assertRaisesRegex(ValueError, "too-busy"):
            visuals.search("fortress in Lisbon archive", evidence, client)
        self.assertEqual(client.searches, visuals.SEARCH_ATTEMPTS)

    def test_undated_object_matches_without_exact_phrase(self):
        page = next(iter(Commons().get(visuals.API).json()["query"]["pages"].values()))
        page["title"] = "File:Giza Khufu solar ship 02.jpg"
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = "Reconstructed ship, museum"
        ship = {"subject_en": "Khufu ship", "place_en": "Giza", "event_year": None}
        self.assertIsNotNone(visuals.candidate(page, ship))
        self.assertIsNone(visuals.candidate(page, {**ship, "place_en": "Lisbon"}))

    def test_saved_scenes_are_reused_and_one_can_be_redone(self):
        with patch.object(visuals, "validate", side_effect=ValueError("stop before publish")):
            with self.assertRaisesRegex(ValueError, "stop before publish"):
                visuals.build(self.job, Commons(missing_credit=True))
        self.assertEqual(self.draws, 40)
        (self.job / "scenes/sub3-2.png").unlink()
        visuals.build(self.job, Commons(missing_credit=True))
        self.assertEqual(self.draws, 41)

    def test_duplicate_scenes_and_sacred_prompts_are_refused(self):
        seen = scenes.Seen()
        self.assertTrue(seen.add(Image.new("RGB", (1280, 720), (90, 90, 90))))
        self.assertFalse(seen.add(Image.new("RGB", (1280, 720), (92, 92, 92))))
        prompts = {f"sub{i}": ["a wide view of the harbour at dawn"] * 5 for i in range(8)}
        scenes.validate_prompts({"segments": prompts}, list(prompts), 5)
        prompts["sub4"][0] = "the Prophet standing near the harbour"
        with self.assertRaisesRegex(ValueError, "sacred"):
            scenes.validate_prompts({"segments": prompts}, list(prompts), 5)

    def test_real_detail_render(self):
        visuals.build(self.job, Commons())
        shot = json.loads((self.job / "visual_plan.json").read_text())["segments"]["sub0"][2]
        output = self.job / "detail.mp4"
        subprocess.run(shot_command(shot, self.job, 30, output),
                       capture_output=True, check=True, timeout=90)
        probe = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                                "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(output)],
                               capture_output=True, text=True, check=True, timeout=20)
        self.assertEqual(probe.stdout.strip(), "30")
        with self.assertRaisesRegex(ValueError, "already exists"):
            visuals.build(self.job, Commons())
        self.assertEqual(len(list((self.job / "visual_assets").glob("*.jpg"))), 40)

    def test_unproven_photos_are_never_used_and_missing_scenes_hold(self):
        def nothing(prompts, style, folder):
            return [None] * len(prompts)
        for client in (Commons(bad_license=True), Commons(missing_credit=True)):
            with patch.object(scenes, "make_images", nothing):
                with self.assertRaisesRegex(RuntimeError, "0 of 40 scenes"):
                    visuals.build(self.job, client)
            self.assertFalse((self.job / "visual_plan.json").exists())
            self.assertFalse((self.job / "visual_assets").exists())

    def test_reject_metadata_and_unsafe_subject(self):
        client = Commons()
        page = next(iter(client.get(visuals.API).json()["query"]["pages"].values()))
        evidence = {"subject_en": "fortress", "place_en": "Lisbon", "event_year": None}
        selected = visuals.candidate(page, evidence)
        self.assertIsNotNone(selected)
        self.assertEqual(selected[1]["creator"], "Archive Photographer")
        self.assertEqual(selected[1]["credit"], "Archive Photographer / Commons")
        self.assertIsNone(selected[2])
        revision = ("a" * 40, "2026-12-20T00:00:00Z")
        page["imageinfo"][0].update(sha1=revision[0], timestamp=revision[1])
        self.assertEqual(visuals.candidate(page, evidence)[2], revision)
        credit = page["imageinfo"][0]["extmetadata"].pop("Credit")
        self.assertIsNone(visuals.candidate(page, evidence))
        page["imageinfo"][0]["extmetadata"]["Credit"] = credit
        page["imageinfo"][0]["extmetadata"]["LicenseShortName"]["value"] = "CC BY-NC 4.0"
        self.assertIsNone(visuals.candidate(page, evidence))
        page["imageinfo"][0]["extmetadata"]["LicenseShortName"]["value"] = "CC BY 4.0"
        page["title"] += " prophet"
        self.assertIsNone(visuals.candidate(page, evidence))

    def test_london_2021_rejected_for_jeddah_2009(self):
        client = Commons()
        page = next(iter(client.get(visuals.API).json()["query"]["pages"].values()))
        page["title"] = "File:Flooded street in London 2021.jpg"
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = (
            "Flooded street in London during the 2021 flood")
        evidence = visual_query.validate("flood in Jeddah 2009 aerial photo",
                {"subject_en": "flood", "place_en": "Jeddah", "event_year": 2009})
        self.assertIsNone(visuals.candidate(page, evidence))
        page["title"] = "File:Flood in Jeddah 2009.jpg"
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = (
            "Flood in Jeddah during 2009")
        self.assertIsNotNone(visuals.candidate(page, evidence))
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] += " London 2021"
        self.assertIsNone(visuals.candidate(page, evidence))
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = (
            "Flooded street in london during the 2009 flood in Jeddah")
        self.assertIsNone(visuals.candidate(page, evidence))
        page["title"] = "File:Jeddah skyline 2009.jpg"
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = (
            "Flood in Jeddah in 2009")
        self.assertIsNone(visuals.candidate(page, evidence))

    def test_historical_and_current_packages_and_wrong_matches(self):
        for subject, place, year in (("earthquake", "Lisbon", 1755),
                                     ("flood", "Marrakesh", 2023),
                                     ("earthquake", "New York", 1755)):
            with self.subTest(year=year):
                self.set_all_evidence(subject, place, year)
                prompt = f"{subject} in {place} {year} archive photograph"
                evidence = {"subject_en": subject, "place_en": place, "event_year": year}
                for bad in ({"bad_year": 1531 if year == 1755 else 2021},
                            {"bad_subject": "skyline"}, {"bad_place": "London"},
                            {"bad_place": place + " falls"}, {"missing_credit": True}):
                    self.assertEqual(visuals.search(prompt, evidence, Commons(**bad)), [])
                self.assertEqual(len(visuals.search(prompt, evidence, Commons())), 4)

    def test_complete_place_and_underscore_year(self):
        client = Commons()
        page = next(iter(client.get(visuals.API).json()["query"]["pages"].values()))
        evidence = visual_query.validate("earthquake in Lisbon 1755 archive photograph",
            {"subject_en": "earthquake", "place_en": "Lisbon", "event_year": 1755})
        for value in ("Earthquake in Lisbon Falls 1755",
                      "Earthquake in Lisbon falls 1755",
                      "Earthquake in Lisbon fAlLs 1755",
                      "Earthquake in Lisbon 1755 near Lisbon falls",
                      "Earthquake in Lisbon 1755 (1531_version)"):
            page["title"] = "File:" + value + ".jpg"
            page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = value
            self.assertIsNone(visuals.candidate(page, evidence), value)
        page["title"] = "File:Earthquake in Lisbon 1755.jpg"
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = (
            "Earthquake in Lisbon 1755")
        self.assertIsNotNone(visuals.candidate(page, evidence))
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = (
            "Earthquake in Lisbon during 1755, archival photograph")
        self.assertIsNotNone(visuals.candidate(page, evidence))
        multi = visual_query.validate("earthquake in New York 1755 archive photograph",
            {"subject_en": "earthquake", "place_en": "New York", "event_year": 1755})
        page["title"] = "File:Earthquake in New York 1755.jpg"
        page["imageinfo"][0]["extmetadata"]["ImageDescription"]["value"] = (
            "Earthquake in New York 1755")
        self.assertIsNotNone(visuals.candidate(page, multi))
        with self.assertRaisesRegex(ValueError, "place"):
            visual_query.validate("earthquake in Lisbon Falls 1755 archive photograph", evidence)
        for suffix in ("falls", "fAlLs"):
            with self.assertRaisesRegex(ValueError, "place"):
                visual_query.validate(f"earthquake in Lisbon {suffix} 1755 archive photograph",
                                      evidence)
        self.assertEqual(visual_query.validate(
            "earthquake in Lisbon during 1755 archive photograph", evidence), evidence)

    def test_commons_credit_survives_visual_plan_and_studio_export(self):
        plan = visuals.build(self.job, Commons())
        self.assertEqual({source["credit"] for source in plan["sources"].values()
                          if not source.get("generated")},
                         {"Archive Photographer / Commons"})
        (self.job / "visual_attribution.json").write_text(json.dumps(plan))
        (self.job / "idea.json").write_text(json.dumps({"topic": "قصة", "country": "المغرب",
            "category": "history", **{k + "_score": 10 for k in FLOORS}}))
        (self.job / "script_critique.json").write_text(json.dumps({
            "passed": True, "failing_axes": [], "medians": {axis: 5 for axis in AXES}}))
        (self.job / "final_video.mp4").write_bytes(b"fixture video")
        (self.job / "grid.png").write_bytes(b"fixture grid")
        script = json.loads((self.job / "script.json").read_text())
        script["video_title"] = "عنوان"
        script["description"] = "وصف"
        with patch.object(studio, "validate_script", return_value=script):
            exported = studio.export(self.job)
        self.assertIn("Archive Photographer / Commons (CC-BY-4.0)",
                      exported["description"])
        self.assertIn("مولّدة بالذكاء الاصطناعي", exported["description"])
        self.assertEqual((self.job / "studio" / "description.txt").read_text(),
                         exported["description"])
        self.assertEqual(json.loads((self.job / "studio" / "visual_attribution.json").read_text()),
                         plan)

    def prompt_compliant_script(self):
        narration = "هذا خبر قصير. لكن ما حدث بعده غيّر كل شيء بشكل جذري ومفاجئ للجميع. لماذا؟ " * 6
        script = {"video_title": "عنوان", "description": "وصف", "intro": narration,
                "outro": narration, "subtopics": [{"bubble_title": "خبر",
                  "image_prompt_en": "earthquake in Lisbon 1755",
                  "visual_evidence": {"subject_en": "earthquake", "place_en": "Lisbon",
                                      "event_year": 1755}, "narration": narration} for _ in range(8)]}
        script["subtopics"][1].update(
            image_prompt_en="papyrus in Wadi El Jarf",
            visual_evidence={"subject_en": "papyrus", "place_en": "Wadi El Jarf",
                             "event_year": None},
        )
        return script

    def test_script_retry_reports_exact_error_and_reuses_it_in_next_prompt(self):
        good = self.prompt_compliant_script()
        missing = deepcopy(good)
        del missing["subtopics"][0]["visual_evidence"]
        wrong_year = deepcopy(good)
        wrong_year["subtopics"][0]["image_prompt_en"] = "earthquake in Lisbon 1531"
        (self.job / "idea.json").write_text(json.dumps({"country": "Egypt", "topic": "Diary of Merer"}))
        output = self.job / "script.json"
        errors = []
        for bad in (missing, wrong_year):
            with self.assertRaises(ValueError) as rejection:
                validate_script(bad, require_visual_evidence=True)
            errors.append(str(rejection.exception))

        with patch.object(generate_script, "WORK", self.job):
            for last_candidate in (wrong_year, good):
                output.unlink(missing_ok=True)
                stderr = io.StringIO()
                with (patch.object(generate_script, "ask_json",
                                   side_effect=[missing, wrong_year, last_candidate]) as model,
                      redirect_stderr(stderr)):
                    if last_candidate is good:
                        generate_script.main()
                        self.assertEqual(json.loads(output.read_text()), good)
                    else:
                        with self.assertRaisesRegex(ValueError, "after 3 attempts"):
                            generate_script.main()
                        self.assertFalse(output.exists())
                        self.assertIn(f"Script attempt 3/3 failed validation: {errors[1]}",
                                      stderr.getvalue())
                self.assertEqual(model.call_count, 3)
                for index, error in enumerate(errors, start=1):
                    self.assertIn(f"Script attempt {index}/3 failed validation: {error}",
                                  stderr.getvalue())
                    self.assertIn(error, model.call_args_list[index].args[0])
                self.assertNotIn(errors[0], model.call_args_list[2].args[0])

    def test_ambiguous_prompts_and_fresh_script_validation_hold(self):
        good = self.prompt_compliant_script()
        narration = good["intro"]
        self.assertEqual(len(validate_script(good, require_visual_evidence=True)["subtopics"]), 8)
        with self.assertRaisesRegex(ValueError, "visual evidence"):
            validate_script({**good, "subtopics": [{"bubble_title": "خبر",
                    "image_prompt_en": "Sunset over fortress", "narration": narration}
                    for _ in range(8)]},
                require_visual_evidence=True)
        for value in ({"subject_en": "fortress", "place_en": "Sunset", "event_year": None},
                      {"subject_en": "fortress", "place_en": "Lisbon", "event_year": 975},
                      {"subject_en": "skyline", "place_en": "Lisbon", "event_year": None}):
            with self.assertRaises(ValueError):
                visual_query.validate("Sunset over fortress in Lisbon", value)
        with self.assertRaisesRegex(ValueError, "place"):
            visual_query.validate("Sunset over Lisbon fortress",
                {"subject_en": "fortress", "place_en": "Lisbon", "event_year": None})
        with self.assertRaisesRegex(ValueError, "1000"):
            visual_query.validate("earthquake in Lisbon 975 archive photograph",
                {"subject_en": "earthquake", "place_en": "Lisbon", "event_year": 975})


if __name__ == "__main__":
    unittest.main()
