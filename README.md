# Clipping Studio — A Local-First Video Clipping and Short-Form Content Creation Workspace

Clipping Studio is a local-first Python/Flask workspace for turning authorized source video into short-form drafts. It combines deterministic FFmpeg workflows with optional local Whisper transcription, heuristic highlight detection, subtitle generation, content-preserving vertical reframing, project recovery, and a browser-based local dashboard.

This repository is an initial public development preview. It contains application source code, tests, synthetic fixtures, and documentation—not downloaded videos, generated exports, model weights, or user projects.

## Implemented capabilities

- Local video import from a file, with an optional authorized HTTP(S) URL workflow.
- Heuristic scene/audio highlight detection with deterministic fallback windows.
- Batch vertical clip generation using FFmpeg/FFprobe.
- Optional Smart highlight mode using separately installed local `whisper.cpp`.
- WebVTT, SRT, and ASS subtitle export with optional FFmpeg burn-in.
- Local Flask dashboard with isolated jobs, progress, downloads, and project recovery.
- Centered and face-aware Smart Reframe modes with bounded crop plans and safe fallbacks.
- Storytelling Layout with source title, custom story hook, optional channel branding, content-preserving composition, solid or gradient backgrounds, presets, and 1080 × 1920 output.
- Audio, visual, export, and layout foundations exposed through the local studio UI.
- Automated unit and integration tests using synthetic media or mocks.

Smart detection is explainable heuristic ranking, not universal scene understanding. Reframing follows visible faces and does not identify speakers. The application does not provide copyright clearance or guarantee monetization.

## Requirements

Windows 10/11 or another platform with Python and FFmpeg support; Python 3.11+; FFmpeg and FFprobe on `PATH`; optional `yt-dlp` for authorized URL imports; and optional `whisper.cpp` plus a local model for Smart transcription.

## Installation on Windows

```powershell
git clone https://github.com/Subbu0071/clipping-studio.git
cd clipping-studio
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
ffmpeg -version
ffprobe -version
```

Install FFmpeg through a trusted package manager or official distribution. Do not commit downloaded binaries. For Smart mode, install `whisper.cpp` and its model separately, then configure the current shell:

```powershell
$env:WHISPER_CPP_BIN = 'C:\tools\whisper.cpp\whisper-cli.exe'
$env:WHISPER_CPP_MODEL = 'C:\models\ggml-base.en.bin'
```

If Whisper is unavailable, Smart requests fall back to Basic detection.

### Storytelling Layout

Select **Storytelling Layout** in the generator’s framing control to preserve the source scene inside a 1080 × 1920 composition. The current workflow supports a source title, custom hook text, optional channel branding, four presets, custom solid/gradient background colors, and vertical or horizontal gradient configuration. It does not automatically generate hooks or claim copyright clearance. Review the rendered result before publishing.

## Run

```powershell
.\.venv\Scripts\python.exe app.py
# or
.\start_clipping_studio.ps1
```

Open the loopback URL printed by the launcher. The application is intended for local use; do not expose it to the public internet without an appropriate security boundary.

```powershell
.\.venv\Scripts\python.exe clip_video.py --input input\authorized-source.mp4 --start 2 --duration 5 --output output\first_clip.mp4
.\.venv\Scripts\python.exe detect_highlights.py --input input\authorized-source.mp4 --output-manifest manifests\highlights.json --max-clips 5 --min-duration 3 --max-duration 8
```

Only process footage and audio that you own or are authorized to use. Review every generated result before publishing.

## Test

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q .
```

Tests generate synthetic fixtures in temporary locations or use mocks; they do not require third-party footage or model downloads.

## Project layout

`app.py` and the root scripts provide compatibility entry points. Core processing lives in `core/`, service orchestration in `services/`, persistence in `storage/`, browser assets in `web/`, tests in `tests/`, and sample JSON manifests in `manifests/`. Runtime directories such as `input/`, `output/`, `models/`, and `tools/` are intentionally ignored.

## Privacy and storage

Source media, generated clips, transcripts, project metadata, logs, and downloaded tools are local runtime data and are not uploaded by the application. Back up local project data separately and do not commit it.

## Current status and limitations

This is an initial development preview. Broader browser acceptance, packaging, cross-platform validation, and production hardening remain ongoing. Caption timing and transcription quality depend on the media and local model. Face-aware reframing can fall back or choose an unexpected visible face. Storytelling Layout work not included in this publication snapshot is not claimed here.

## Roadmap

- Complete browser-level acceptance coverage and release packaging.
- Improve cross-platform installation and dependency diagnostics.
- Expand validated synthetic and consented evaluation fixtures.
- Continue Storytelling Layout development in reviewed commits.
- Add stronger project export and operational documentation without bundling user media.

## Copyright and responsible reuse

Clipping Studio is a tool, not a license to redistribute source footage, music, voices, subtitles, thumbnails, or other creator assets. Use public-domain, properly licensed, or directly authorized material and retain required attribution and license records. FFmpeg, OpenCV, Flask, optional `yt-dlp`, `whisper.cpp`, and any model have independent terms; obtain them separately and review those terms before redistribution.

No project license has been selected yet. See [LICENSE-STATUS.md](LICENSE-STATUS.md).
