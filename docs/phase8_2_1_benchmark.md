# Phase 8.2.1 benchmark status

## Current result

Real-world active-speaker accuracy: **NOT MEASURED**. Coverage: **NOT MEASURED**. False-switch rate: **NOT MEASURED**. Processing seconds per video minute and peak memory: **NOT MEASURED**. There is no labeled consented evaluation set in the project, and no labels were fabricated. No expensive video benchmark or export was run.

The benchmark helper `core.active_speaker.evaluate_predictions()` scores only caller-supplied labeled intervals. It reports accuracy on predicted eligible intervals, coverage, abstention, within-scene prediction switches and false predictions for offscreen/unknown labels. Empty label sets explicitly produce `NOT MEASURED`.

## Reproduction

From `D:\clipping-studio`, run:

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_active_speaker -v
```

Tests use deterministic synthetic observations for silence, missing audio, sparse or ambiguous visual evidence, scene cuts, hysteresis, timestamp rejection and label scoring. These tests validate control logic only; they are not evidence of real speech recognition or attribution accuracy.

For future labeled clips, measure elapsed monotonic time around bounded analysis and report seconds per source minute. On Windows, record peak working set for the isolated process (for example, sample `Get-Process` `WorkingSet64` while it runs). Use the same CPU power mode and sample rate across comparisons. Include no-face, music, offscreen narration, two-person conversation, camera motion, profiles and occlusion. Keep each clip's labels and results local.

## Integration gate

The proposed minimum evaluation is three varied consented clips and five minutes total, at least 85% accuracy among predictions, at least 60% eligible visible-speaker coverage, bounded switching and practical CPU/memory use. No gate is met or claimed in this checkpoint. Production active-speaker cropping remains disabled; Phase 8.2 face tracking and center fallback remain the active behavior.
