"""One narrated segment from GPT-Live, read word for word, with word timings.

GPT-Live is a conversation model: it can add, skip or change words, or return silence.
Nothing here is trusted until the transcript matches the script.
"""
from __future__ import annotations

import array
import asyncio
import base64
from decimal import Decimal
import math
import re
import time

import aiohttp

MODEL = "gpt-live-1.2"
VOICES = ("cedar", "coral", "ballad")
USD_PER_MINUTE = Decimal("0.05")   # active audio, https://developers.openai.com/api/docs/models/gpt-live-1.2
URL = "wss://api.openai.com/v1/live/sessions"
RATE = 24000                       # samples per second, 16-bit mono
WINDOW = RATE // 50                # 20 ms
LOUD = 300                         # peak below this is silence
INSTRUCTIONS = (
    "You are a professional Arabic documentary narrator, not an assistant. Read the text inside <say> "
    "aloud in Modern Standard Arabic with correct case endings and clear fus-ha pronunciation, no "
    "dialect. Read it VERBATIM: every word, in order, nothing added, skipped, answered or commented "
    "on. Do not read the tags. Tone: calm, warm, suspenseful storytelling at a natural documentary "
    "pace, with short pauses between sentences. After the last word, stay silent.")
MARKS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u0640]")


class VoiceError(RuntimeError):
    pass


def plain_words(text: str) -> list[str]:
    """Words without vowel marks or punctuation, for comparing speech with the script."""
    return re.sub(r"[^\w\s]|_", " ", MARKS.sub("", text)).split()


def max_seconds(text: str) -> int:
    """Longest a session may stay open. Also the most it can cost."""
    return 30 + round(1.2 * len(text.split()))


async def read_aloud(session: aiohttp.ClientSession, voice: str, text: str) -> dict:
    """Raw audio, timed transcript fragments and billed seconds (None if never reported)."""
    pcm, fragments, billed = bytearray(), [], None
    expected = len(plain_words(text))
    async with session.ws_connect(URL, max_msg_size=0) as ws:
        await ws.send_json({"type": "session.start", "session": {
            "model": MODEL, "instructions": INSTRUCTIONS,
            "audio": {"format": {"type": "audio/pcm", "rate": RATE}, "output": {"voice": voice}}}})
        started = await ws.receive_json(timeout=30)
        if started["type"] != "session.started":
            raise VoiceError(f"session refused: {started.get('error', {}).get('code')}")

        async def microphone() -> None:
            quiet = base64.b64encode(bytes(RATE // 10 * 2)).decode()
            while True:
                await ws.send_json({"type": "session.input_audio.append", "audio": quiet})
                await asyncio.sleep(.1)

        feeder = asyncio.create_task(microphone())
        try:
            await ws.send_json({
                "type": "session.instructions.append", "event_id": "say", "delegation_id": None,
                "content": "Read the following exactly, without an introduction or explanation: "
                           f"<say>{text}</say>"})
            begin = last = time.monotonic()
            while time.monotonic() - begin < max_seconds(text) - 20:
                quiet_for = time.monotonic() - last
                complete = len(plain_words("".join(f[0] for f in fragments))) >= expected
                if quiet_for > (2 if complete else 8):
                    break
                try:
                    event = await ws.receive_json(timeout=.5)
                except asyncio.TimeoutError:
                    continue
                if event["type"] == "error":
                    raise VoiceError(f"session error: {event['error'].get('code')}")
                if event["type"] == "session.output_audio.delta":
                    chunk = base64.b64decode(event["delta"])
                    pcm += chunk
                    if peak(chunk) > LOUD:
                        last = time.monotonic()
                elif event["type"] == "session.output_transcript.delta":
                    fragments.append((event["delta"], event["start_ms"] / 1000, event["end_ms"] / 1000))
                    last = time.monotonic()
        finally:
            feeder.cancel()
        await ws.send_json({"type": "session.close"})
        try:
            while (event := await ws.receive_json(timeout=10))["type"] != "session.closed":
                pass
            billed = event["usage"]["seconds"]
        except (asyncio.TimeoutError, KeyError, TypeError, ValueError):
            pass
    return {"pcm": bytes(pcm), "fragments": fragments, "seconds": billed}


def peak(pcm: bytes) -> int:
    return max(map(abs, array.array("h", pcm[:len(pcm) // 2 * 2])), default=0)


def loud_windows(pcm: bytes) -> list[bool]:
    step = WINDOW * 2
    return [peak(pcm[i:i + step]) > LOUD for i in range(0, len(pcm) - step + 1, step)]


def speech_starts(loud: list[bool], pause: float = .12) -> list[float]:
    """Seconds at which speech begins again after a pause."""
    starts, quiet = [], len(loud)
    for i, on in enumerate(loud):
        if on:
            if quiet * WINDOW / RATE >= pause:
                starts.append(i * WINDOW / RATE)
            quiet = 0
        else:
            quiet += 1
    return starts


def fragment_times(fragments: list[tuple]) -> list[float]:
    """Start of each plain word on the transcript's own clock."""
    text, clock = "", []
    for piece, start, end in fragments:
        text += piece
        clock += [start + (end - start) * i / len(piece) for i in range(len(piece))]
    times = []
    for token in re.finditer(r"\S+", text):
        times += [clock[token.start()]] * len(plain_words(token.group()))
    return times


def word_times(text: str, fragments: list[tuple], pcm: bytes) -> list[dict]:
    """Script words with start and end seconds in `pcm`.

    The transcript clock runs about a second ahead of the audio and is only good to a few
    tenths. Real pauses after punctuation pin each phrase down. Inside a phrase, the average of
    the transcript clock and the word lengths is closer than either (measured 2026-12-27:
    92% of words within 0.3 s of an independent transcription).
    """
    if plain_words("".join(f[0] for f in fragments)) != plain_words(text):
        raise VoiceError("speech differs from the script")
    loud = loud_windows(pcm)
    starts = speech_starts(loud)
    if not starts:
        raise VoiceError("silent audio")
    finish = (len(loud) - loud[::-1].index(True)) * WINDOW / RATE
    rate = len(plain_words(text)) / (finish - starts[0])
    if not 1 <= rate <= 3:
        raise VoiceError(f"implausible pace of {rate:.1f} words per second")

    said = fragment_times(fragments)
    tokens, clock, sizes, marks = [], [], [0], []
    pause, n = True, 0
    for token in text.split():
        plain = plain_words(token)
        if plain:
            if pause:
                marks.append(len(tokens))
            tokens.append(re.sub(r"^\W+|[^\w\u064b-\u0652]+$", "", token))
            clock.append(max(said[n], clock[-1] if clock else 0))
            sizes.append(sizes[-1] + len("".join(plain)) + 1)
            n += len(plain)
            pause = False
        pause = pause or token[-1] in ".،؛:؟!…"

    anchors = [(0, clock[0], starts[0])]
    for i in marks[1:]:
        # Vote with the neighbouring pauses, so one wrong pause cannot shift what follows.
        nearby = [clock[m] for m in marks if abs(clock[m] - clock[i]) < 12]
        lag = max((n / 50 for n in range(20, 90)), key=lambda x: sum(
            math.exp(-(min(abs(m + x - s) for s in starts) / .12) ** 2) for m in nearby))
        near = min(starts, key=lambda s: abs(s - clock[i] - lag))
        if (abs(near - clock[i] - lag) < .35 and near > anchors[-1][2] + .1
                and clock[i] > anchors[-1][1]):
            anchors.append((i, clock[i], near))
    anchors.append((len(tokens), max(fragments[-1][2], clock[-1] + .01), finish))

    words = []
    for (i, a, b), (j, c, d) in zip(anchors, anchors[1:]):
        voiced = [w for w in range(round(b * RATE / WINDOW), round(d * RATE / WINDOW)) if loud[w]]
        begin = []
        for k in range(i, j):
            by_clock = b + (min(clock[k], c) - a) * (d - b) / (c - a)
            share = (sizes[k] - sizes[i]) / (sizes[j] - sizes[i])
            begin.append((by_clock + voiced[int(share * len(voiced))] * WINDOW / RATE) / 2)
        end = max((voiced[-1] + 1) * WINDOW / RATE, begin[-1])
        words += [{"text": t, "start": s, "end": e}
                  for t, s, e in zip(tokens[i:j], begin, begin[1:] + [end])]
    return words


def trimmed(pcm: bytes, words: list[dict]) -> tuple[bytes, list[dict]]:
    """Cut the silence around the speech down to one breath, and move the words with it."""
    first = max(0, round((words[0]["start"] - .1) * RATE))
    last = round((words[-1]["end"] + .7) * RATE)
    audio = pcm[first * 2:last * 2].ljust((last - first) * 2, b"\0")
    return audio, [{**w, "start": w["start"] - first / RATE, "end": w["end"] - first / RATE}
                   for w in words]
