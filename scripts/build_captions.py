"""Stage 5c — karaoke-style .ass captions driven by the absolute word timestamps."""
import json
import pathlib
import sys

WORK = pathlib.Path("work")
WORDS_PER_LINE = 5
MAX_LINE_GAP = 0.8       # seconds of silence that force a new caption line

# PrimaryColour is the pre-highlight fill, SecondaryColour the amber the \kf sweep
# reveals. ASS colours are &HAABBGGRR (blue-green-red), not RGB.
ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,Cairo,72,&H00FFFFFF,&H0000D7FF,&H00202020,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,60,60,90,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def fmt_time(t: float) -> str:
    """ASS timestamps are H:MM:SS.cc — hours unpadded, centiseconds."""
    t = max(t, 0.0)
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def group_words(all_words: list[dict]) -> list[list[dict]]:
    """Chunk into short on-screen lines, breaking early on a pause so one line never
    spans the silence between two narration segments."""
    lines: list[list[dict]] = []
    chunk: list[dict] = []
    for w in all_words:
        if chunk and (len(chunk) >= WORDS_PER_LINE
                      or w["start"] - chunk[-1]["end"] > MAX_LINE_GAP):
            lines.append(chunk)
            chunk = []
        chunk.append(w)
    if chunk:
        lines.append(chunk)
    return lines


def dialogue_line(chunk: list[dict]) -> str:
    r"""One Dialogue event. \kf durations are centiseconds and have to account for the
    whole line: the gap before each word is padded, otherwise the sweep runs ahead of
    the voice and the highlight drifts off by the end of the line."""
    start, end = chunk[0]["start"], chunk[-1]["end"]
    parts: list[str] = []
    cursor = start
    for w in chunk:
        gap_cs = max(int(round((w["start"] - cursor) * 100)), 0)
        if gap_cs:
            parts.append(f"{{\\kf{gap_cs}}} ")      # unspoken gap, swept over a space
        elif parts:
            parts.append(" ")
        word_cs = max(int(round((w["end"] - w["start"]) * 100)), 1)
        parts.append(f"{{\\kf{word_cs}}}{w['text']}")
        cursor = w["end"]
    return (f"Dialogue: 0,{fmt_time(start)},{fmt_time(end)},Caption,,0,0,0,,"
            r"{\q2}" + "".join(parts))


def build_lines(all_words: list[dict]) -> list[str]:
    return [dialogue_line(chunk) for chunk in group_words(all_words)]


def main() -> None:
    timeline = json.loads((WORK / "timeline.json").read_text(encoding="utf-8"))
    all_words = [w for entry in timeline for w in entry["words"]]
    if not all_words:
        raise ValueError("timeline.json has no word timestamps — captions would be empty")

    lines = build_lines(all_words)
    (WORK / "captions.ass").write_text(ASS_HEADER + "\n".join(lines) + "\n", encoding="utf-8")
    print(f"Captions built: {len(all_words)} words across {len(lines)} lines, "
          f"last word ends at {all_words[-1]['end']:.1f}s")


def _self_check() -> None:
    """ponytail: verifies the karaoke tags add up to the line's own duration."""
    assert fmt_time(0) == "0:00:00.00"
    assert fmt_time(3671.5) == "1:01:11.50"

    words = [{"text": f"w{i}", "start": i * 1.0, "end": i * 1.0 + 0.6} for i in range(12)]
    assert [len(c) for c in group_words(words)] == [5, 5, 2]

    # a long pause breaks the line early rather than spanning the silence
    paused = [{"text": "a", "start": 0.0, "end": 0.5}, {"text": "b", "start": 3.0, "end": 3.4}]
    assert [len(c) for c in group_words(paused)] == [1, 1]

    line = dialogue_line([{"text": "a", "start": 10.0, "end": 10.4},
                          {"text": "b", "start": 10.9, "end": 11.5}])
    assert line.startswith("Dialogue: 0,0:00:10.00,0:00:11.50,Caption")
    ks = [int(t.split("}")[0]) for t in line.split("\\kf")[1:]]
    assert sum(ks) == 150, f"karaoke tags cover {sum(ks)}cs but the line is 150cs"  # 40 + 50 + 60

    # every real word gets its own tag, and the first word is not swallowed by a prefix tag
    assert line.count("\\kf") == 3 and "{\\kf40}a" in line and "{\\kf60}b" in line
    print("build_captions self-check ok")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        _self_check()
    else:
        main()
