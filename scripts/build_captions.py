import json, pathlib

WORK = pathlib.Path("work")
WORDS_PER_LINE = 5

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,Cairo,72,&H00FFFFFF,&H0000D7FF,&H00202020,&H80000000,1,0,1,4,2,2,60,60,90,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

def fmt_time(t: float) -> str:
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"

def build_lines(all_words: list[dict]) -> list[str]:
    lines = []
    for i in range(0, len(all_words), WORDS_PER_LINE):
        chunk = all_words[i:i + WORDS_PER_LINE]
        start, end = chunk[0]["start"], chunk[-1]["end"]

        # \k tag duration = each word's spoken length in centiseconds,
        # secondary colour (&H0000D7FF, an amber highlight) sweeps word by word
        text_parts = []
        for w in chunk:
            k_cs = max(int(round((w["end"] - w["start"]) * 100)), 1)
            text_parts.append(f"{{\\k{k_cs}}}{w['text']}")
        text = r"\N".join([" ".join(text_parts)])  # single wrapped line

        lines.append(
            f"Dialogue: 0,{fmt_time(start)},{fmt_time(end)},Caption,,0,0,0,,{{\\kf1}}{text}"
        )
    return lines

def main():
    timeline = json.loads((WORK / "timeline.json").read_text())
    all_words = [w for entry in timeline for w in entry["words"]]

    ass_content = ASS_HEADER + "\n".join(build_lines(all_words)) + "\n"
    (WORK / "captions.ass").write_text(ass_content, encoding="utf-8")
    print(f"Captions built: {len(all_words)} words across "
          f"{-(-len(all_words)//WORDS_PER_LINE)} lines")

if __name__ == "__main__":
    main()
