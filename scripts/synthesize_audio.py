"""Stage 3 — edge-tts voiceover per segment, plus absolute word timestamps."""
import asyncio
import hashlib
import importlib.metadata
import json
import os
import pathlib
import subprocess
import sys
import tempfile

import truststore

# Trust the OS certificate store (TLS-intercepting corporate proxy). This has to run
# *before* edge_tts is imported: edge-tts builds its SSL context from certifi at module
# import time, so injecting afterwards leaves that context still pinned to certifi.
truststore.inject_into_ssl()

import edge_tts  # noqa: E402  (see truststore note above)

from config import WORK
AUDIO_DIR = WORK / "audio"
CACHE_DIR = pathlib.Path(".cache/pipeline/voice")

VOICE = "ar-SA-HamedNeural"   # fluent MSA male voice
# Alternative: "ar-SA-ZariyahNeural" (female MSA)
RATE = "+0%"
# edge-tts 7.x defaults to SentenceBoundary; the karaoke captions need per-word timing,
# and without this the stream yields no WordBoundary events at all.
BOUNDARY = "WordBoundary"
TTS_ATTEMPTS = 3             # bounded — edge-tts wraps an unofficial endpoint
TTS_BACKOFF = 3              # seconds, multiplied by attempt number


def voice_cache_key(text: str) -> str:
    """The voice and installed engine version are part of the exact input."""
    inputs = {
        "schema": 1, "text": text, "voice": VOICE, "rate": RATE,
        "boundary": BOUNDARY, "edge_tts": importlib.metadata.version("edge-tts"),
    }
    return hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def cached_segment(text: str, out_path: pathlib.Path) -> list[dict] | None:
    key = voice_cache_key(text)
    meta_path, audio_path = CACHE_DIR / f"{key}.json", CACHE_DIR / f"{key}.mp3"
    if not meta_path.is_file() or not audio_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        payload = audio_path.read_bytes()
        words = meta["words"]
        if (meta["key"] != key or not payload
                or hashlib.sha256(payload).hexdigest() != meta["audio_sha256"]
                or not isinstance(words, list) or not words):
            raise ValueError("voice cache integrity mismatch")
        previous = -1.0
        for word in words:
            if (not isinstance(word["text"], str)
                    or not 0 <= word["start"] <= word["end"]
                    or word["start"] < previous):
                raise ValueError("voice cache word timing invalid")
            previous = word["start"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"  voice cache rejected for {out_path.name}: {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return None
    out_path.write_bytes(payload)
    return words


def save_segment_cache(text: str, audio_path: pathlib.Path, words: list[dict]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = voice_cache_key(text)
    payload = audio_path.read_bytes()
    meta = {"key": key, "audio_sha256": hashlib.sha256(payload).hexdigest(), "words": words}
    # The metadata is the completion marker. Interrupted writes remain cache misses.
    with tempfile.NamedTemporaryFile(dir=CACHE_DIR, suffix=".mp3", delete=False) as temporary:
        temp_audio = pathlib.Path(temporary.name)
        temporary.write(payload)
    try:
        os.replace(temp_audio, CACHE_DIR / f"{key}.mp3")
    finally:
        temp_audio.unlink(missing_ok=True)
    with tempfile.NamedTemporaryFile(dir=CACHE_DIR, suffix=".json", mode="w",
                                     encoding="utf-8", delete=False) as temporary:
        temp_meta = pathlib.Path(temporary.name)
        json.dump(meta, temporary, ensure_ascii=False)
    try:
        os.replace(temp_meta, CACHE_DIR / f"{key}.json")
    finally:
        temp_meta.unlink(missing_ok=True)


def probe_duration(path: pathlib.Path) -> float:
    """Real audio length. Word boundaries stop at the last word, but the MP3 keeps
    running through the trailing silence — using the boundary as the duration would
    desync every later segment against the concatenated track."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


async def synth_segment(text: str, out_path: pathlib.Path) -> list[dict]:
    """Synthesize one segment, returning segment-relative word timings."""
    last_error: Exception | None = None
    for attempt in range(1, TTS_ATTEMPTS + 1):
        words: list[dict] = []
        try:
            communicate = edge_tts.Communicate(text, VOICE, rate=RATE, boundary=BOUNDARY)
            with open(out_path, "wb") as f:
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        f.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        words.append({
                            "text": chunk["text"],
                            "start": chunk["offset"] / 1e7,                      # seconds, segment-relative
                            "end": (chunk["offset"] + chunk["duration"]) / 1e7,  # seconds, segment-relative
                        })
            if not words or out_path.stat().st_size == 0:
                raise RuntimeError(f"edge-tts returned empty audio/timings for {out_path.name}")
            return words
        except (edge_tts.exceptions.EdgeTTSException, OSError, RuntimeError) as exc:
            last_error = exc
            print(f"  edge-tts failed for {out_path.name} "
                  f"(attempt {attempt}/{TTS_ATTEMPTS}): {type(exc).__name__}: {exc}", file=sys.stderr)
            if attempt < TTS_ATTEMPTS:
                await asyncio.sleep(TTS_BACKOFF * attempt)

    raise RuntimeError(f"edge-tts failed for {out_path.name} after {TTS_ATTEMPTS} attempts") from last_error


def segments_from(script: dict) -> list[dict]:
    """intro, one per subtopic, outro — the order the video timeline follows."""
    segments = [{"key": "intro", "text": script["intro"]}]
    segments += [{"key": f"sub{i}", "text": sub["narration"]}
                 for i, sub in enumerate(script["subtopics"])]
    segments.append({"key": "outro", "text": script["outro"]})
    return segments


def check_timeline(timeline: list[dict]) -> None:
    """Downstream stages trust these numbers blindly, so verify them here."""
    cursor = 0.0
    for entry in timeline:
        if abs(entry["start"] - cursor) > 1e-6:
            raise ValueError(f"{entry['key']}: starts at {entry['start']}, expected {cursor}")
        if entry["duration"] <= 0:
            raise ValueError(f"{entry['key']}: non-positive duration {entry['duration']}")
        prev_start = entry["start"]
        for w in entry["words"]:
            if w["start"] < prev_start - 1e-3 or w["end"] < w["start"]:
                raise ValueError(f"{entry['key']}: word timestamps not monotonic at {w['text']!r}")
            prev_start = w["start"]
        if entry["words"] and entry["words"][-1]["end"] > entry["end"] + 0.5:
            raise ValueError(f"{entry['key']}: words run past the end of the segment audio")
        cursor = entry["end"]


async def main() -> None:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    script = json.loads((WORK / "script.json").read_text(encoding="utf-8"))

    timeline: list[dict] = []
    cursor = 0.0            # cumulative seconds elapsed so far
    concat_list: list[str] = []

    for seg in segments_from(script):
        mp3_path = AUDIO_DIR / f"{seg['key']}.mp3"
        words = cached_segment(seg["text"], mp3_path)
        cache_hit = words is not None
        if words is None:
            words = await synth_segment(seg["text"], mp3_path)
        else:
            print(f"  {seg['key']}: voice cache hit")
        duration = probe_duration(mp3_path)
        if not cache_hit:
            save_segment_cache(seg["text"], mp3_path, words)

        timeline.append({
            "key": seg["key"],
            "start": cursor,
            "end": cursor + duration,
            "duration": duration,
            # Absolute (whole-timeline) word timestamps, for the caption file:
            "words": [{"text": w["text"], "start": w["start"] + cursor, "end": w["end"] + cursor}
                      for w in words],
        })
        concat_list.append(str(mp3_path.resolve()).replace("\\", "/"))
        cursor += duration
        print(f"  {seg['key']}: {duration:.2f}s, {len(words)} words")

    check_timeline(timeline)
    (WORK / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")

    # ffmpeg concat demuxer file
    (WORK / "audio_concat.txt").write_text(
        "\n".join(f"file '{p}'" for p in concat_list) + "\n", encoding="utf-8")
    print(f"Synthesized {len(timeline)} segments, total duration {cursor:.1f}s")


def _self_check() -> None:
    """ponytail: the timeline math is what every later stage depends on."""
    good = [
        {"key": "intro", "start": 0.0, "end": 2.0, "duration": 2.0,
         "words": [{"text": "a", "start": 0.0, "end": 0.9}, {"text": "b", "start": 1.0, "end": 1.8}]},
        {"key": "sub0", "start": 2.0, "end": 5.0, "duration": 3.0,
         "words": [{"text": "c", "start": 2.1, "end": 4.9}]},
    ]
    check_timeline(good)
    for mutate, why in [
        (lambda t: t[1].update(start=2.5), "gap between segments"),
        (lambda t: t[0].update(duration=0.0), "zero duration"),
        (lambda t: t[0]["words"].reverse(), "non-monotonic words"),
        (lambda t: t[1]["words"][0].update(end=99.0), "words past segment end"),
    ]:
        bad = json.loads(json.dumps(good))
        mutate(bad)
        try:
            check_timeline(bad)
            raise AssertionError(f"expected ValueError for {why}")
        except ValueError:
            pass
    assert [s["key"] for s in segments_from(
        {"intro": "i", "outro": "o", "subtopics": [{"narration": "n"}] * 8})] == \
        ["intro"] + [f"sub{i}" for i in range(8)] + ["outro"]
    print("synthesize_audio self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        asyncio.run(main())
