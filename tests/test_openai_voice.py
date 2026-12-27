"""Voice turns, spoken-word checks, caption timing and spending, all without a network."""
import array
import asyncio
import contextlib
from decimal import Decimal
import io
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import accounts
import openai_voice
import synthesize_audio

TEXT = "وصل الجيش، ثم اختفى. أين ذهب الجنود؟"
#         word start and end in the audio; pauses follow ، and .
SPOKEN = [(1.0, 1.4), (1.4, 2.0), (2.5, 2.8), (2.8, 3.4), (4.0, 4.3), (4.3, 4.7), (4.7, 5.3)]


def audio() -> bytes:
    pcm = array.array("h", bytes(2 * 8 * openai_voice.RATE))
    for start, end in SPOKEN:
        for i in range(int(start * openai_voice.RATE), int(end * openai_voice.RATE)):
            pcm[i] = int(8000 * math.sin(i / 10)) or 1
    return pcm.tobytes()


def fragments(text: str = TEXT, lead: float = .9) -> list[tuple]:
    return [((" " if i else "") + word, start - lead, end - lead)
            for i, (word, (start, end)) in enumerate(zip(text.split(), SPOKEN))]


class WordTimes(unittest.TestCase):
    def test_words_follow_the_audio_not_the_early_transcript_clock(self) -> None:
        words = openai_voice.word_times(TEXT, fragments(), audio())
        self.assertEqual([w["text"] for w in words], ["وصل", "الجيش", "ثم", "اختفى", "أين", "ذهب", "الجنود"])
        for word, (start, _) in zip(words, SPOKEN):
            self.assertAlmostEqual(word["start"], start, delta=.15)
        # Highlighting stops at the pause instead of running through it.
        self.assertAlmostEqual(words[1]["end"], 2.0, delta=.05)
        self.assertTrue(all(a["end"] <= b["start"] + 1e-9 for a, b in zip(words, words[1:])))

    def test_added_skipped_changed_and_silent_speech_is_refused(self) -> None:
        good = fragments()
        for bad in ([("سأقرأ النص", 0, .1), *good], good[:-1], [*good[:-1], (" الناس؟", 3.8, 4.4)]):
            with self.assertRaisesRegex(openai_voice.VoiceError, "differs"):
                openai_voice.word_times(TEXT, bad, audio())
        with self.assertRaisesRegex(openai_voice.VoiceError, "silent"):
            openai_voice.word_times(TEXT, good, bytes(len(audio())))

    def test_vowel_marks_and_punctuation_do_not_count_as_differences(self) -> None:
        self.assertEqual(openai_voice.plain_words("مُهدّم، في — الواحة."), ["مهدم", "في", "الواحة"])

    def test_trim_keeps_words_on_their_audio(self) -> None:
        pcm = audio()
        words = openai_voice.word_times(TEXT, fragments(), pcm)
        cut, moved = openai_voice.trimmed(pcm, words)
        self.assertAlmostEqual(moved[0]["start"], .1, delta=.01)
        self.assertAlmostEqual(len(cut) / 2 / openai_voice.RATE, moved[-1]["end"] + .7, delta=.01)


class Turns(unittest.TestCase):
    def test_each_video_takes_the_voice_unused_for_longest(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            seen = []
            for n in range(6):
                job = Path(folder) / f"job{n}"
                job.mkdir()
                seen.append(synthesize_audio.choose_voice(job))
                os.utime(job / "voice.txt", (1000 + n, 1000 + n))
                self.assertEqual(synthesize_audio.choose_voice(job), seen[-1])
            self.assertEqual(seen, [*openai_voice.VOICES] * 2)


class Spending(unittest.TestCase):
    def synth(self, readings: list) -> tuple[object, list]:
        with tempfile.TemporaryDirectory() as folder:
            ledger = Path(folder) / "ledger.sqlite"
            opened = lambda: accounts.Ledger(ledger)
            with (patch.object(synthesize_audio, "Ledger", opened),
                  patch.object(synthesize_audio, "TTS_BACKOFF", 0),
                  patch.object(synthesize_audio.subprocess, "run"),
                  patch.object(openai_voice, "read_aloud", AsyncMock(side_effect=readings)),
                  contextlib.redirect_stderr(io.StringIO())):
                try:
                    result = asyncio.run(synthesize_audio.synth_segment(
                        None, "cedar", TEXT, Path(folder) / "intro.mp3"))
                except RuntimeError as exc:
                    result = exc
            with contextlib.closing(sqlite3.connect(ledger)) as db:
                return result, db.execute("SELECT category, amount_cents, ceiling_cents, exact_usd "
                                          "FROM charges ORDER BY recorded_at").fetchall()

    def test_wrong_words_are_retried_and_every_attempt_is_charged(self) -> None:
        good = {"pcm": audio(), "fragments": fragments(), "seconds": 30}
        result, charges = self.synth([{**good, "fragments": fragments()[:-1]}, good])
        self.assertEqual(len(result), 7)
        self.assertEqual([(c[0], c[1]) for c in charges], [("production", 3), ("retry", 3)])
        self.assertEqual(Decimal(charges[0][3]), Decimal("0.025"))

    def test_failures_stop_after_three_attempts_at_the_reserved_maximum(self) -> None:
        result, charges = self.synth([ConnectionResetError(), TypeError(), openai_voice.VoiceError("x")])
        self.assertIsInstance(result, RuntimeError)
        self.assertEqual([c[1] for c in charges], [None] * 3)
        self.assertTrue(all(c[2] > 0 for c in charges))


if __name__ == "__main__":
    unittest.main()
