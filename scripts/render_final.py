import pathlib, subprocess

WORK = pathlib.Path("work")

def main():
    cmd = [
        "ffmpeg", "-y",
        "-i", str(WORK / "video_timeline.mp4"),
        "-i", str(WORK / "voiceover.mp3"),
        "-vf", f"ass={WORK / 'captions.ass'}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        str(WORK / "final_video.mp4"),
    ]
    subprocess.run(cmd, check=True)
    print("Final video rendered: work/final_video.mp4")

if __name__ == "__main__":
    main()
