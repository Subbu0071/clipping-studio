# AI Short-Video Clipping Studio

`clip_video.py` uses Python's standard library with FFmpeg and FFprobe to create a centered, vertical 1080x1920 H.264/AAC MP4 clip. It validates timestamps, preserves audio when available, refuses to overwrite the input, and verifies the output dimensions and duration.

## Usage

```powershell
python clip_video.py --input input/sample.mp4 --start 2 --duration 5 --output output/first_clip.mp4
```

FFmpeg and FFprobe must be installed and available on `PATH`. The output path may be overwritten, but the source input is never overwritten.

## Batch clipping

Create a JSON array with `start`, `duration`, and `filename`; `title` is optional:

```json
[
  {"start": 0, "duration": 3, "title": "Opening", "filename": "opening.mp4"},
  {"start": 5, "duration": 4, "filename": "closing.mp4"}
]
```

Run the batch CLI:

```powershell
python batch_clips.py --input input/sample.mp4 --manifest manifests/sample_manifest.json --output-dir output/batch
```

Each clip reports `SUCCESS` or `FAIL` separately. Manifest filenames must be simple `.mp4` filenames, timestamps must fit within the input, and the input file cannot be selected as an output.

Run regression tests with:

```powershell
python -m unittest discover -s tests -v
```

## Automatic highlight candidates

Detect local, heuristic highlight candidates and write a manifest compatible with the batch CLI:

```powershell
python detect_highlights.py --input input/sample.mp4 --output-manifest manifests/highlights.json --max-clips 5 --min-duration 3 --max-duration 8
```

Detect and export in one command:

```powershell
python detect_highlights.py --input input/sample.mp4 --output-manifest manifests/highlights.json --max-clips 5 --min-duration 3 --max-duration 8 --export-dir output/highlights
```

The detector combines FFmpeg scene-change scores with optional audio activity from `astats`, ranks candidates with a transparent 70% scene / 30% audio heuristic, clamps them to the media duration, and removes overlaps. Silent videos are supported; when no useful signal is found, deterministic fallback windows are used. These are heuristic highlights, not semantic AI judgments, and may miss context, speech meaning, or subject importance.

## Safe video import

Import a local video into the existing `input` directory:

```powershell
python import_video.py --file C:\path\to\my_video.mp4 --input-dir input
```

Import a video URL that you own or are authorized to download:

```powershell
python import_video.py --url https://example.com/my-video.mp4 --input-dir input
```

URL imports require `yt-dlp` to be installed separately and available on `PATH`; the tool does not install it automatically. Install it using your approved system or Python package-management process, then verify with `yt-dlp --version`. Only HTTP(S) URLs are accepted. Local, private, loopback, and other internal-network destinations are rejected, redirect destinations are checked, duplicates are detected by content hash, and existing files are never overwritten. FFprobe must find a playable video stream.

Run import, highlight detection, and batch export as one pipeline:

```powershell
python import_video.py --file C:\path\to\my_video.mp4 --input-dir input --detect-highlights --output-manifest manifests/imported_highlights.json --clips-output-dir output/imported_highlights --max-clips 5 --min-duration 3 --max-duration 8
```

Import tests use locally generated synthetic videos and mocked URL downloads only; no third-party media is downloaded. The detector remains heuristic and is not a semantic AI judgment.

## Local web dashboard

The Phase 5 dashboard is a local-only Flask app. Install the single web dependency explicitly (the project never installs dependencies automatically):

```powershell
python -m pip install -r requirements.txt
```

Start it on the loopback interface only:

```powershell
python app.py
```

Open `http://127.0.0.1:5000`. Choose a local video or an authorized URL, set the short count and duration limits, then select **Generate Shorts**. Processing runs in a single background worker, each job receives an isolated output directory, uploads are capped at 500 MB, disk space is checked, and generated MP4s are playable and downloadable from the gallery. URL imports still require `yt-dlp` separately; it is not installed by Flask or the dashboard.

Dashboard tests use Flask's test client and synthetic media. If Flask is not installed, the dashboard test class is skipped and the README installation command above is required before running it.

## Phase 6 semantic highlights

The dashboard and detector support `Basic` and optional `Smart` detection. Basic remains the fully functional local scene/audio heuristic. Smart mode adds timestamped transcript segments, sentence boundaries, topic continuity, hook wording heuristics, scene evidence, and audio activity. Scores are deterministic and explainable; they do not predict virality or infer emotion.

Smart transcription uses an external CPU-capable `whisper.cpp` executable. On Windows 11 with Python 3.14 and 16 GB RAM, the Python side uses only the standard library plus the existing Flask dependency; whisper.cpp runs as a separate native process and model memory depends on the model quantization. This workspace currently has no whisper.cpp binary or model configured, so Smart mode falls back to Basic automatically.

Setup is explicit and manual. Build or obtain a compatible `whisper-cli.exe`/`whisper-cpp.exe` and download a model through your approved process; do not place untrusted paths in the dashboard. Then configure the process before starting the app:

```powershell
$env:WHISPER_CPP_BIN = 'C:\tools\whisper.cpp\whisper-cli.exe'
$env:WHISPER_CPP_MODEL = 'C:\models\ggml-base.en.bin'
python app.py
```

The detector CLI can also run Smart mode with a supplied versioned transcript fixture:

```powershell
python detect_highlights.py --input input/sample.mp4 --mode smart --transcript manifests/transcript.v1.json --output-manifest manifests/smart_highlights.json --max-clips 5 --min-duration 3 --max-duration 8 --export-dir output/smart
```

Transcript schema `transcript.v1` is JSON with `schema_version`, `language`, and ordered `segments`, each containing `start`, `end`, and `text`. Empty transcripts, unsupported languages, missing audio, unavailable binaries/models, and inference failures use the existing Basic detector. Smart candidate manifests include `start`, `duration`, `end`, score breakdowns, reasons, and transcript snippets; the dashboard permits boundary edits and exports them into a new isolated directory without replacing earlier clips.

Smart scoring defaults to transcript coherence `0.45`, hook wording `0.25`, scene change `0.20`, and audio activity `0.10`. Override them with `--transcript-weight`, `--hook-weight`, `--scene-weight`, and `--audio-weight`; values must be non-negative and sum to `1.0`.

The automated tests mock inference and never download model weights or third-party media. A real-model validation record follows.

### Phase 6.1 validated local engine

Real offline validation is now complete using the official `ggml-org/whisper.cpp` nightly `b5454` Windows x64 bundle and the official multilingual `ggml-base.bin` model. Files are kept locally and are not added to `PATH`:

```text
Executable: D:\clipping-studio\tools\whisper.cpp-b5454\Release\whisper-cli.exe
Engine: whisper.cpp version 1.9.5
Model: D:\clipping-studio\models\ggml-base.bin
Model SHA1: 465707469FF3A37A2B9B8D8F89F2F99DE7299DAC
```

The official binary source is `https://github.com/ggml-org/whisper.cpp/releases/download/b5454/whisper-bin-x64.zip`; the model source is `https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin`. The original authorized speech video remains in `input` unchanged.

For a new machine, configure the same dedicated paths without changing system `PATH`:

```powershell
$env:WHISPER_CPP_BIN = 'D:\clipping-studio\tools\whisper.cpp-b5454\Release\whisper-cli.exe'
$env:WHISPER_CPP_MODEL = 'D:\clipping-studio\models\ggml-base.bin'
python app.py
```

The real test used a private 30-second derived clip from the authorized Hindi/English source. Transcription produced 14 timestamped `transcript.v1` segments; examples included `Discipline.` and `That's it.` with timestamps from `9.6` to `11.8` seconds. Smart mode reported `detection=smart`, `fallback=False`, generated two ranked clips, and preserved AAC stereo audio. Basic mode selected different, wider signal windows on the same clip. The real transcript contains some recognition imperfections, especially around mixed-language phrasing, so semantic ranking should be reviewed before publishing.

## Phase 7 synchronized subtitles

Successful Smart jobs persist their `transcript.v1` segments and the dashboard can export synchronized Hindi/English captions. Each clip card offers SRT/ASS downloads and optional FFmpeg burn-in. Caption styling is validated locally (font, size, colors, outline, position, margins, bold and italic) to prevent subtitle-filter injection; outputs use an isolated job directory and never replace source videos or existing clips.

Direct CLI usage:

```powershell
python subtitles.py --video output/phase6_smart/highlight_01.mp4 --transcript output/phase6_transcript.json --start 6.1 --end 10.6 --output-dir output/captions --basename highlight_01 --format both --burn
```

Caption times are relative to the exported clip, clamped to its boundaries, and retain transcript segment boundaries rather than attempting word-level alignment. Captions are unavailable for Basic jobs or Smart jobs that fell back without a verified transcript. ASS rendering depends on installed fonts, so review Hindi glyphs and timing before publishing; this is local deterministic captioning, not a guarantee of perfect punctuation or translation.

### Phase 7.1 dashboard playback

Smart clips now receive a real UTF-8 WebVTT track in the dashboard. The clip card reports caption availability, and **Captions On/Off** changes the browser text-track mode; it does not use decorative HTML text. The clean MP4 remains independently downloadable. **Generate captions** creates VTT/SRT/ASS assets, while **Burn / download MP4** creates a separate permanently rendered MP4. Enable **Enable captions by default for Smart exports** before starting a Smart job to generate and display burned renditions automatically in the background. Existing completed jobs can generate assets retroactively through the same action when `transcript.json` is present; Basic/fallback jobs clearly report captions unavailable.

Validation used the private Phase 6.1 speech clip. FFmpeg frame inspection at an active transcript timestamp visibly showed the caption text (`One biggest habit or metric in a person who makes it successful.`) on the 1080x1920 burned frame, and FFprobe verified H.264/AAC output. A real Flask test-client submission reached `complete` with `detection=smart`, `fallback=False`, clean MP4, WebVTT, and burned MP4 URLs. The toggle switches between the clean and burned rendition when a burned rendition is active, and switches the WebVTT text track otherwise. Automated Flask tests verify the WebVTT API response and isolated downloads. A live browser automation driver was not installed or available in this environment, so the final browser acceptance step remains manual: open the local dashboard, run Smart on the speech clip, play a clip around its first caption time, confirm text appears with Captions On, click Captions Off and confirm it disappears, then download both clean and captioned MP4s.

## Phase 7.4 persistent projects and recovery

Dashboard job metadata is stored as versioned `job.v1` JSON under `output/projects/<job-id>/job.json`; media remains in the isolated `output/web_jobs/<job-id>` directory. Writes use a temporary file, flush/fsync, and `os.replace`, with serialized access. Completed jobs, clip metadata, transcript/caption/export references, settings, progress, and errors are restored when Flask starts. Queued or running jobs found at startup are marked **interrupted** and are not automatically rerun. Verifiable legacy job directories containing a manifest and existing MP4 clips are imported without inventing source provenance; corrupt metadata and incomplete outputs are ignored rather than exposed.

The dashboard restores the latest job and keeps recent job IDs locally in the browser. The API remains local-only and media URLs are generated from validated job-relative paths; persisted metadata never grants arbitrary filesystem access. Back up `output/projects`, `output/web_jobs`, and the managed `input` directory together. Do not edit JSON metadata while the server is running. Recovery cannot recreate deleted media, repair corrupted outputs, or resume an interrupted Whisper/FFmpeg process; such jobs must be manually submitted again.

### Phase 7.4.1 recovery states

`complete`, `failed`, `interrupted`, and `cancelled` are terminal dashboard states. Only queued/running jobs are polled. After restart, an interrupted job is shown as **Interrupted — restart required** and retains its history; the dashboard selects the most recent valid completed project when one exists. The Recent Projects selector can reopen older exports. **Retry as new job** is available for interrupted/failed jobs with a still-valid managed input and creates a new job ID; it never resumes FFmpeg/Whisper midstream or overwrites old clips.

## Phase 7.5 professional studio UI

The dashboard now uses a responsive dark creative-workspace shell with functional Dashboard, Media Library, AI Shorts Generator, Clip Editor, and Settings sections. It reuses the persisted project API for recent projects, recovered clips, source selection, real processing states, captions, boundary edits, and safe downloads. Settings reports the actual app version, server host/port, storage summary, and availability of FFmpeg, FFprobe, and configured whisper.cpp without revealing absolute paths or secrets.

Launch on Windows with the included safe launcher:

```powershell
.\start_clipping_studio.ps1
# or double-click / run:
.\start_clipping_studio.bat
```

The launcher prefers `127.0.0.1:5002`, checks whether an existing listener is a verified Clipping Studio process, reuses only a verified instance, and otherwise selects the next free local port without stopping unrelated processes. It waits for the versioned health endpoint and opens the exact URL in the default browser. It does not install packages or modify PATH.

### Phase 7.5.1 asset recovery

The dashboard emits the same version from its health endpoint, root HTML (`data-ui-version`), stylesheet URL, and JavaScript URL. On startup the frontend verifies its required DOM elements before writing UI state; an old template paired with a new script now presents a clear asset-mismatch message instead of a null-selector exception. The launcher only reuses a local Studio instance when its health version matches the installed release; an outdated listener is left untouched and a free local port is selected.

## Phase 8.1 Smart Vertical Reframe

The Generator now has a **Framing** choice: **Standard Center** preserves the established centered 9:16 crop, while **Smart Reframe** creates a bounded, time-indexed crop plan for each generated clip. Plans are clip-relative for FFmpeg rendering while analysis samples the corresponding source timestamps. FFmpeg interpolates the crop coordinates per frame, then scales to 1080x1920; source audio, caption timestamps, and the clean/captioned export workflow are unchanged. Edited Smart clip boundaries receive a new plan so timing remains aligned.

Smart Reframe is visual subject-aware only. It does not identify an active speaker, perform diarization, or make a semantic claim about who is talking. Analysis is bounded to 1 FPS, a maximum of 90 samples, and a maximum analysis-frame edge of 480 pixels. Crop movement is smoothed with a dead zone and maximum step; a substantial visual scene change may intentionally reposition the crop.

### Phase 8.1.2 local face-aware reframing

Smart Reframe now uses the project-local `.venv` and `opencv-python==4.14.0.94` when available. The Windows launcher prefers `.venv\Scripts\python.exe`; it falls back to the system `python` only when no project venv exists. Install the approved local environment from the project root:

```powershell
C:\Python314\python.exe -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The planner uses OpenCV's bundled `haarcascade_frontalface_default.xml`, samples at a bounded rate (default 1 FPS, maximum 90 samples), analyzes frames at a maximum 480-pixel edge, rejects invalid face boxes, prefers large temporally consistent faces, limits movement between samples, and may reset affinity at a scene cut. It records `face_detected`, `tracking_applied`, `center_fallback`, face-sample/detection counts, and a reason in the clip framing plan. Missing OpenCV, a missing cascade, frame decode failure, or no reliable visible face uses Standard Center safely and is displayed as a fallback.

Face-aware reframing follows a visible face only. It does **not** identify the active speaker, recognize identity, perform diarization, or guarantee that the most important person is selected. Review exports before publishing, especially for profiles, occlusions, multiple people, rapid edits, or footage with no faces.

### Phase 8.2 multi-face tracking and active-speaker evidence limits

Smart Reframe now forms temporary, clip-local face tracks using overlap, center-distance, and face-size consistency. It holds a selected subject through up to two missed samples, resets track association at detected scene cuts, and applies the existing crop smoothing and bounds checks. Job metadata records `face_track_count`, `subject_switches`, and the clip-relative crop trajectory.

This is **not active-speaker identification**. The bundled Haar cascade supplies face rectangles only; it has no reliable mouth landmarks or identity features. FFmpeg loudness is deliberately not treated as voice activity or evidence that any visible person is speaking. Therefore Phase 8.2 persists `active_speaker_evidence.available: false` with a reason, keeps the UI labelled Face-Aware Smart Reframe, and uses face-aware or center fallback rather than pretending to select the speaker. A separate, validated local audio-visual active-speaker model and a real multi-person labelled evaluation set would be required before enabling an Active Speaker framing option.

## Phase 8.1.1 project structure

The project now uses packages for implementation while retaining the original root commands as compatibility shims:

```text
app.py                         Flask compatibility entry point
app/                           Flask application factory and routes
core/                          clipping, batch, detection, semantic, reframe logic
services/                      import and subtitle services
storage/                       atomic JSON job storage
web/templates/                Flask templates
web/static/css/               dashboard styles
web/static/js/                dashboard JavaScript
scripts/start_clipping_studio.ps1
                                actual Windows launcher
tests/                         regression suite
input/                         managed original videos (local only)
output/                        clips, job media, and JSON project metadata (local only)
models/                        Whisper model files (local only)
tools/                         local whisper.cpp bundle (local only)
```

`app.py`, `clip_video.py`, `batch_clips.py`, `detect_highlights.py`, `import_video.py`, and `subtitles.py` remain supported direct entry points. Internal code imports package paths such as `core.clip_video`, `services.subtitles`, and `storage.job_storage`. The Flask app resolves the project root from `app/__init__.py`, never from the current working directory, so launchers and tests consistently find `input`, `output`, `models`, and `tools`.

The dashboard serves current assets from `/static/css/...` and `/static/js/...`; legacy `/static/styles.css`, `/static/reframe.css`, and `/static/app.js` remain available for cached/bookmarked clients. Start from the project root with either command:

```powershell
.\start_clipping_studio.ps1
# or
.\start_clipping_studio.bat
```

### Old-to-new source mapping

| Previous path | Current implementation path |
| --- | --- |
| `clip_video.py` | `core/clip_video.py` |
| `batch_clips.py` | `core/batch_clips.py` |
| `detect_highlights.py` | `core/detect_highlights.py` |
| `semantic_highlights.py` | `core/semantic_highlights.py` |
| `smart_reframe.py` | `core/smart_reframe.py` |
| `import_video.py` | `services/import_video.py` |
| `subtitles.py` | `services/subtitles.py` |
| `job_storage.py` | `storage/job_storage.py` |
| `templates/`, `static/` | `web/templates/`, `web/static/` |
| `start_clipping_studio.ps1` | `scripts/start_clipping_studio.ps1` |

Before this refactor, a source-only recovery checkpoint was written to `backups/phase8.1.1-20261120-124926` and a local Git baseline commit was created. Runtime media, model binaries, tools, logs, and staging data are ignored by Git. To roll back code only, first stop this Studio instance, then use `git log` and `git restore` or `git reset` intentionally; do not restore or delete `input/`, `output/`, `models/`, or `tools/`. Back up `input/`, `output/projects/`, and `output/web_jobs/` together before moving the workspace to another computer.
