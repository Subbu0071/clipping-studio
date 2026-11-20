# Phase 8.2.1 active-speaker feasibility

## Decision

No-go for production active-speaker cropping. The existing offline stack can detect Haar face rectangles, track them geometrically, inspect generic FFmpeg audio levels, and optionally transcribe speech with Whisper.cpp. None of those alone, or in combination without validated mouth landmarks and a validated speech activity signal, demonstrates which visible person is speaking. Production crop scheduling remains the Phase 8.2 face-aware planner; this experiment is isolated and is not called from Flask or Smart Reframe.

## Evidence types

- Voice activity detection (VAD) estimates speech versus non-speech times. RMS/loudness and Whisper transcript presence are not equivalent to validated VAD.
- Diarization assigns audio turns to distinct voices. Whisper transcription in this project does not provide validated diarization.
- Audio-visual active-speaker attribution maps an audible speaker to a visible face. It requires aligned audio and visual evidence, and is the only evidence that could justify speaker-following crops.

## Candidate approaches

| Approach | Python 3.14 / CPU cost | Decision |
| --- | --- | --- |
| Haar boxes plus lower-face frame differences | No extra package, low CPU; boxes do not locate the mouth, and head/camera motion confounds pixel changes | Rejected as attribution evidence; no invented mouth measurements |
| Sparse optical flow in a lower-face region | OpenCV is present and CPU-capable; without landmarks, the region is a guess and camera/head movement dominates | Not enabled; could be explored only with validated mouth localization and stabilization |
| FFmpeg `astats` / NumPy energy | Already available, bounded processing can be done locally; measures energy, not speech and cannot identify a voice | Not accepted as VAD or speaker evidence |
| Whisper transcript | Local option may exist; transcript timing indicates recognized words, not diarized speaker identity | Context only; not speaker attribution |
| Facial landmarks / audio-visual neural models | No compatible landmark or AV model is configured; would add dependency/model and validation cost | Documented alternative only; no install or download performed |

## Prototype contract

`core.active_speaker` accepts explicit observations; it does not decode video or audio itself. Visual evidence is accepted only with caller-supplied valid landmarks, stable face, track ID, and mouth-motion measure. Audio timing is accepted only when explicitly tagged `validated_vad`; this repository currently produces no such observations. The fusion result is an `evidence_score`, never a calibrated probability, and abstains on missing, sparse, weak, or tied evidence. Scene cuts clear hysteresis. The module is disconnected from production exports and defaults to no attribution.

The current `EvidenceConfig` units are seconds for windows, gaps and holds; sample counts are integer observations; score/margin are unitless bounded heuristic thresholds. Defaults are conservative prototype settings, not empirically calibrated thresholds.

## Manual labeling protocol

Use consented local interview clips with known participants. Two independent annotators label one-second intervals with visible face-track ID, audible speaking participant mapped to track ID where unambiguous, `offscreen`, or `unknown`, plus scene ID and occlusion/profile notes. Resolve disagreements before evaluation. Keep labels outside production job JSON. Hold out at least one clip from threshold selection. Report eligible accuracy, coverage, abstention, offscreen false attributions and within-scene switches. Do not tune and report on the same intervals.

## Compatibility and resource notes

Environment inspected: Python 3.14.3, OpenCV 4.14.0.94, NumPy 2.2.6, Flask 3.1.3 in the project venv. No dependency or model is added. The prototype is pure Python and processes only the bounded observations passed to it; no long-video buffers are created. It reports no measured CPU, memory, accuracy, or coverage until benchmarked against real labels.
