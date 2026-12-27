"""Stage 3 — GPT-Live voiceover per segment, plus absolute word timestamps.

Each video has one voice, and the voices take turns.
"""
import asyncio
from decimal import Decimal, ROUND_CEILING
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import uuid

import truststore

# Trust the OS certificate store (TLS-intercepting corporate proxy). Must run before
# aiohttp is imported, because aiohttp builds its SSL context at import time.
truststore.inject_into_ssl()

import aiohttp  # noqa: E402  (see truststore note above)

import openai_voice  # noqa: E402
from accounts import Ledger, month_now  # noqa: E402
from config import WORK  # noqa: E402
from openai_metered import _read_key  # noqa: E402

AUDIO_DIR = WORK / "audio"
CACHE_DIR = pathlib.Path(".cache/pipeline/voice")
ENV_FILE = pathlib.Path(__file__).resolve().parent.parent / ".env"
TTS_ATTEMPTS = 3
TTS_BACKOFF = 3              # seconds, multiplied by attempt number
CENT = Decimal("0.01")


def choose_voice(job: pathlib.Path) -> str:
    """The voice unused for longest. A job keeps its voice when it is run again."""
    record = job / "voice.txt"
    if record.is_file():
        voice = record.read_text(encoding="utf-8").strip()
        if voice not in openai_voice.VOICES:
            raise ValueError("Unknown voice in voice.txt")
        return voice
    last = {path.read_text(encoding="utf-8").strip(): path.stat().st_mtime
            for path in sorted(job.parent.glob("*/voice.txt"), key=lambda p: p.stat().st_mtime)}
    voice = min(openai_voice.VOICES, key=lambda name: last.get(name, 0))
    record.write_text(voice, encoding="utf-8")
    return voice


def voice_cache_key(voice: str, text: str) -> str:
    """Everything that shapes the audio is part of the exact input."""
    inputs = {"schema": 2, "text": text, "voice": voice, "model": openai_voice.MODEL,
              "instructions": openai_voice.INSTRUCTIONS}
    return hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def cached_segment(voice: str, text: str, out_path: pathlib.Path) -> list[dict] | None:
    key = voice_cache_key(voice, text)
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


def save_segment_cache(voice: str, text: str, audio_path: pathlib.Path, words: list[dict]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = voice_cache_key(voice, text)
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


def dollars(seconds: float) -> Decimal:
    return Decimal(seconds) * openai_voice.USD_PER_MINUTE / 60


def whole_cents(amount: Decimal) -> str:
    return str(amount.quantize(CENT, rounding=ROUND_CEILING))


async def paid_reading(session: aiohttp.ClientSession, voice: str, text: str, category: str) -> dict:
    """One paid attempt, recorded in the spending ledger whatever happens to it."""
    event_id, month, limit = uuid.uuid4().hex, month_now(), openai_voice.max_seconds(text)
    seconds = None      # unknown until reported; the ledger then counts the full reservation
    with Ledger() as ledger:
        ledger.reserve(event_id, month, whole_cents(dollars(limit)))
        try:
            async with asyncio.timeout(limit):
                reading = await openai_voice.read_aloud(session, voice, text)
            seconds = reading["seconds"]
            return reading
        finally:
            cost = None if seconds is None else dollars(seconds)
            ledger.settle(event_id, month, category, None if cost is None else whole_cents(cost),
                          exact_usd=None if cost is None else str(cost))


async def synth_segment(session: aiohttp.ClientSession, voice: str, text: str,
                        out_path: pathlib.Path) -> list[dict]:
    """Read one segment aloud, returning segment-relative word timings."""
    for attempt in range(1, TTS_ATTEMPTS + 1):
        try:
            reading = await paid_reading(session, voice, text, "retry" if attempt > 1 else "production")
            words = openai_voice.word_times(text, reading["fragments"], reading["pcm"])
            pcm, words = openai_voice.trimmed(reading["pcm"], words)
            await asyncio.to_thread(
                subprocess.run,
                ["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", str(openai_voice.RATE), "-ac", "1",
                 "-i", "-", "-af", "loudnorm=I=-16:TP=-1.5", "-ar", str(openai_voice.RATE),
                 "-b:a", "128k", str(out_path)], input=pcm, check=True)
            return words
        # receive_json raises TypeError when the server closes the socket.
        except (openai_voice.VoiceError, aiohttp.ClientError, OSError, TimeoutError,
                TypeError, ValueError, LookupError, ArithmeticError) as exc:
            reason = str(exc) if isinstance(exc, openai_voice.VoiceError) else type(exc).__name__
            print(f"  voice failed for {out_path.name} (attempt {attempt}/{TTS_ATTEMPTS}): {reason}",
                  file=sys.stderr)
            if attempt < TTS_ATTEMPTS:
                await asyncio.sleep(TTS_BACKOFF * attempt)
    raise RuntimeError(f"voice failed for {out_path.name} after {TTS_ATTEMPTS} attempts")


async def voiced(session: aiohttp.ClientSession, voice: str, text: str,
                 out_path: pathlib.Path) -> list[dict]:
    words = cached_segment(voice, text, out_path)
    if words is not None:
        print(f"  {out_path.stem}: voice cache hit")
        return words
    words = await synth_segment(session, voice, text, out_path)
    save_segment_cache(voice, text, out_path, words)
    return words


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

    voice = choose_voice(WORK)
    print(f"Voice: {voice}")
    key = _read_key(ENV_FILE)
    if key is None:
        raise RuntimeError("missing or invalid OPENAI_API_KEY in local .env")
    segments = segments_from(script)
    # Speech arrives in real time, so segments are read side by side. Each finished one is
    # cached before any failure is raised, so a second run pays only for what is missing.
    async with aiohttp.ClientSession(headers={"Authorization": f"Bearer {key}"}) as session:
        results = await asyncio.gather(
            *(voiced(session, voice, seg["text"], AUDIO_DIR / f"{seg['key']}.mp3") for seg in segments),
            return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result

    timeline: list[dict] = []
    cursor = 0.0            # cumulative seconds elapsed so far
    concat_list: list[str] = []

    for seg, words in zip(segments, results):
        mp3_path = AUDIO_DIR / f"{seg['key']}.mp3"
        duration = probe_duration(mp3_path)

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
