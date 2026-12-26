"""Deterministic checks on the exact Studio video before a new insert.

These supplement independent human review. Any unavailable tool or inconclusive
measurement raises and holds the export.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import subprocess

from formats import story_keys

ARABIC = re.compile(r"[ء-ي]")
VIDEO_SIZE = (1920, 1080)
FRAME_SIZE = 64 * 36


def command(args: list[str]) -> subprocess.CompletedProcess:
    result = subprocess.run(args, capture_output=True, check=False)
    if result.returncode:
        raise RuntimeError(f"Export check failed: {args[0]} exit {result.returncode}")
    return result


def ass_seconds(value: str) -> float:
    match = re.fullmatch(r"(\d+):(\d\d):(\d\d)\.(\d\d)", value)
    if not match:
        raise ValueError("Invalid caption time")
    h, m, s, cs = map(int, match.groups())
    return h * 3600 + m * 60 + s + cs / 100


def captions_match(job: Path, timeline: list[dict]) -> None:
    expected = [w["start"] for entry in timeline for w in entry["words"]]
    if not expected:
        raise ValueError("No captioned words")
    actual = []
    for line in (job / "captions.ass").read_text(encoding="utf-8").splitlines():
        if line.startswith("Dialogue: 1,"):
            fields = line.removeprefix("Dialogue: ").split(",", 4)
            if len(fields) < 5 or fields[3] != "Highlight":
                raise ValueError("Invalid highlight event")
            actual.append(ass_seconds(fields[1]))
    if len(actual) != len(expected) or any(abs(a - b) > .03 for a, b in zip(actual, expected)):
        raise ValueError("Caption highlight timings differ from original words")


def distinct_frames(raw: bytes, count: int = 10) -> None:
    if len(raw) != count * FRAME_SIZE:
        raise ValueError("Missing sampled story frames")
    frames = [raw[i:i + FRAME_SIZE] for i in range(0, len(raw), FRAME_SIZE)]
    if len(set(frames)) != count:
        raise ValueError("Repeated sampled story frame")
    for a, b in zip(frames, frames[1:]):
        difference = sum(abs(x - y) for x, y in zip(a, b)) / FRAME_SIZE
        if difference < 4:
            raise ValueError("Story segment has no substantial visual change")


def check_export(job: Path, info: dict) -> None:
    bundle = job / "studio"
    video = bundle / "video.mp4"
    title = (bundle / "title.txt").read_text(encoding="utf-8")
    if (title != info["video_title"] or not ARABIC.search(title)
            or len(title) > 100 or len(title) < 2):
        raise ValueError("Invalid Arabic title")
    if not ARABIC.search((bundle / "description.txt").read_text(encoding="utf-8")):
        raise ValueError("Description language missing Arabic")
    timeline = json.loads((job / "timeline.json").read_text(encoding="utf-8"))
    if not isinstance(timeline, list):
        raise ValueError("Missing story timeline")
    parts = story_keys(timeline)
    if [e["key"] for e in timeline] != ["intro", *parts, "outro"]:
        raise ValueError("Missing story timeline")
    captions_match(job, timeline)
    probe = json.loads(command(["ffprobe", "-v", "error", "-count_frames",
                                "-show_streams", "-show_format", "-of", "json",
                                str(video)]).stdout)
    streams = probe["streams"]
    videos = [s for s in streams if s.get("codec_type") == "video"]
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    if len(videos) != 1 or len(audios) != 1:
        raise ValueError("Expected one video and one audio stream")
    stream = videos[0]
    if (stream.get("width"), stream.get("height")) != VIDEO_SIZE:
        raise ValueError("Wrong video size")
    duration = float(probe["format"]["duration"])
    expected_duration = float(timeline[-1]["end"])
    if (not math.isfinite(duration) or not 420 <= duration <= 600
            or abs(duration - expected_duration) > 1):
        raise ValueError("Wrong or truncated video duration")
    frame_count = int(stream["nb_read_frames"])
    rate_num, rate_den = map(int, stream["avg_frame_rate"].split("/"))
    rate = rate_num / rate_den
    if not math.isfinite(rate) or rate <= 0 or abs(frame_count / rate - duration) > 1:
        raise ValueError("Missing video frames")
    # Decode the whole export. A probe can read stream metadata on a corrupt file.
    command(["ffmpeg", "-v", "error", "-i", str(video), "-f", "null", "-"])
    volume = command(["ffmpeg", "-v", "info", "-i", str(video), "-vn",
                      "-af", "volumedetect", "-f", "null", "-"]).stderr.decode("utf-8", "replace")
    mean = re.search(r"mean_volume:\s*(-?[\d.]+) dB", volume)
    peak = re.search(r"max_volume:\s*(-?[\d.]+) dB", volume)
    if not mean or not peak or not -35 <= float(mean.group(1)) <= -10 or float(peak.group(1)) > 0:
        raise ValueError("Audio volume outside review range or unmeasurable")
    segments = json.loads((job / "visual_plan.json").read_text(encoding="utf-8"))["segments"]
    for entry in timeline:
        if entry["key"] not in parts:
            continue
        start, length = float(entry["start"]), float(entry["duration"])
        if length < 40:
            raise ValueError("Story segment too short for its visual moments")
        # One exact frame from the middle of each planned moment. Shot starts move at
        # most length/25 to reach a word, less than half a moment. ffmpeg's fps filter
        # rounds sample times and could return the same shot twice.
        count = len(segments[entry["key"]])
        wanted = "+".join(f"eq(n\\,{round((i + .5) * length / count * rate)})" for i in range(count))
        raw = command(["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", str(video),
                       "-t", f"{length:.3f}", "-vf", f"select={wanted},scale=64:36,format=gray",
                       "-fps_mode", "passthrough", "-f", "rawvideo", "-"]).stdout
        distinct_frames(raw, count)
