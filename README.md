# Arabic Content Pipeline · أرض الحكايات

Makes one Arabic history video every night, from story idea to private YouTube upload, on a Mac.

![Thumbnail and two frames from the video about the lost army of Cambyses](docs/preview.jpg)

| | |
|---|---|
| **Runs** | Every night at 02:00 (Casablanca) |
| **Makes** | One 7 to 9 minute video in Modern Standard Arabic, with captions and a thumbnail |
| **Uploads** | Private first |
| **Publishes** | The best-judged private video, Tuesday and Friday at 18:00, by itself |
| **Run by** | Hustle Hub, my private job runner, stage by stage |

## How a night works

```mermaid
flowchart TB
    subgraph write["1. Write"]
        direction LR
        idea["💡 Idea<br/>suggest and score"] --> script["✍️ Script"] --> judge["⚖️ Judge<br/>3 critics, 2 rounds"]
    end
    subgraph make["2. Make"]
        direction LR
        voice["🎙️ Voice"] --> images["🎨 Images<br/>about 40 scenes"] --> video["🎬 Video<br/>and captions"]
    end
    subgraph release["3. Release"]
        direction LR
        check["📏 Checks<br/>measured by code"] --> upload["🔒 Private upload"] --> owner["🏆 Best score wins"] --> public["🌍 Public"]
    end
    write --> make --> release
```

Models are used only for ideas, scripts, judging, the voice and images. Everything else is ordinary Python and
ffmpeg. If a quality check fails, the run stops; it never publishes a weaker video instead.

Three narrator voices take turns, one per video: **Cedar**, **Coral** and **Ballad** from OpenAI's
`gpt-live-1.2`. They cost about $0.50 a video, counted against the monthly spending limit.

Five story formats take turns: **mystery**, **one person's story**, **countdown**, **myth or truth**
and **the object**.

## Commands

| To do this | Run |
|---|---|
| Install the pinned tools | `./scripts/setup.sh` |
| Check that everything is ready | `./scripts/doctor.sh --offline` |
| Make a video without uploading | `SKIP_UPLOAD=1 ./run_pipeline.sh` |
| Make a video and upload it privately | `SKIP_UPLOAD=0 PRIVACY_STATUS=private ./run_pipeline.sh` |
| Finish an exported job | `./run_pipeline.sh --resume JOB` |
| Allow publishing (once) | `scripts/py scripts/release/setup_youtube_oauth.py --analytics` |
| Fill the next publishing slot now | `scripts/py scripts/release/publish.py --auto` |
| Choose a video yourself | `scripts/py scripts/release/publish.py VIDEO_ID --owner-approved` |
| Stop a scheduled video | Make it private in YouTube Studio; it is not picked again |

First time: copy `.env.example` to `.env`, then sign in to the `claude` and `codex` command-line tools.

## Where things are

```text
run_pipeline.sh    starts a night
scripts/           one folder per step (map below)
tests/             unit tests
docs/              repair playbook, upload review, visual plan format, design notes
branding/          channel avatar, banner and texts
assets/fonts/      Cairo, the font for all Arabic text on screen

jobs/              one folder per night: script, audio, images, video   (not in git)
logs/              one log per day                                      (not in git)
state/             used topics, uploads and spending                    (not in git)
secrets/           YouTube sign-in                                      (not in git)
```

<details>
<summary><b>Which script does what</b></summary>

| Folder in `scripts/` | Files |
|---|---|
| (top) | `stages.sh` (step order), `setup.sh`, `doctor.sh`, `toolchain.sh`, `command_path.sh`, `py` (runs any script by hand), `private_fresh_test.sh` |
| `core/` | `jobs.py` (lock and job folder), `config.py`, `models.py`, `accounts.py`, `openai_metered.py`, `prepared_inputs.py`, `sleep_guard.py`, `private_trial_state.py` |
| `write/` | `fetch_trending.py`, `generate_idea.py`, `topics.py`, `formats.py`, `generate_script.py`, `critique_script.py`, `visual_query.py` |
| `voice/` | `synthesize_audio.py`, `openai_voice.py` |
| `images/` | `build_visual_plan.py`, `scenes.py`, `visual_plan.py`, `thumbnail.py`, `fetch_images.py`, `fetch_licensed_visuals.py`, `generate_channel_branding.py` |
| `video/` | `build_grid.py`, `build_zoom_clips.py`, `build_captions.py`, `render_final.py`, `render_smoke.py` |
| `release/` | `studio.py`, `export_checks.py`, `review_gate.py`, `upload_youtube.py`, `update_state.py`, `publish.py`, `setup_youtube_oauth.py` |

</details>

## When something breaks

1. Read the end of today's file in `logs/`. It names the step that failed.
2. Search [docs/repair-playbook.md](docs/repair-playbook.md) for the error.
3. Run `./scripts/doctor.sh --offline`.

Coding agents: start with [AGENTS.md](AGENTS.md).
