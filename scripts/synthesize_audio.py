import asyncio, json, pathlib
import edge_tts

WORK = pathlib.Path("work")
AUDIO_DIR = WORK / "audio"
AUDIO_DIR.mkdir(exist_ok=True)

VOICE = "ar-SA-HamedNeural"   # fluent MSA male voice
# Alternative: "ar-SA-ZariyahNeural" (female MSA)

async def synth_segment(text: str, out_path: pathlib.Path) -> list[dict]:
    communicate = edge_tts.Communicate(text, VOICE, rate="+0%")
    words = []
    with open(out_path, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                words.append({
                    "text": chunk["text"],
                    "start": chunk["offset"] / 1e7,                       # seconds, segment-relative
                    "end": (chunk["offset"] + chunk["duration"]) / 1e7,   # seconds, segment-relative
                })
    return words

async def main():
    script = json.loads((WORK / "script.json").read_text())

    segments = [{"key": "intro", "text": script["intro"]}]
    for i, sub in enumerate(script["subtopics"]):
        segments.append({"key": f"sub{i}", "text": sub["narration"]})
    segments.append({"key": "outro", "text": script["outro"]})

    timeline = []       # absolute timeline entries for downstream stages
    cursor = 0.0        # cumulative seconds elapsed so far
    concat_list = []

    for seg in segments:
        mp3_path = AUDIO_DIR / f"{seg['key']}.mp3"
        words = await synth_segment(seg["text"], mp3_path)

        duration = words[-1]["end"] if words else 0.0
        # Absolute (whole-timeline) word timestamps, for the caption file:
        abs_words = [{"text": w["text"], "start": w["start"] + cursor, "end": w["end"] + cursor}
                     for w in words]

        timeline.append({
            "key": seg["key"],
            "start": cursor,
            "end": cursor + duration,
            "duration": duration,
            "words": abs_words,
        })
        concat_list.append(str(mp3_path.resolve()))
        cursor += duration

    (WORK / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2))

    # ffmpeg concat demuxer file
    concat_txt = WORK / "audio_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p}'" for p in concat_list))
    print(f"Synthesized {len(segments)} segments, total duration {cursor:.1f}s")

if __name__ == "__main__":
    asyncio.run(main())
