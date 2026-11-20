# Phase 8.3 cinematic multi-person layouts

The generator accepts an additive `layout_mode` setting. `solo_focus` is the backward-compatible default and uses the existing Standard Center or Smart Reframe behavior. `dual_stacked` creates two 1080×960 panels; `side_by_side` creates two 540×1920 panels. Each panel uses an aspect-safe crop, scale, and stack/join filter. `caption_safe` preserves portrait framing and records a caption-safe intent for later styling; it does not claim automatic collision avoidance.

Dual plans sample bounded frames, associate visible Haar face boxes with the existing geometric track logic, choose two stable visible tracks, and interpolate bounded crop positions. No active-speaker signal is read. If two reliable tracks are unavailable, the requested mode records a reason and falls back to `solo_focus`; original media is never changed.

Layout metadata is stored in the existing manifest and job JSON as additive `layout` / `layout_mode` fields. Old jobs continue to load with `solo_focus`. Retry and edited exports regenerate plans from the stored layout setting. Audio remains mapped from the source and is encoded as AAC with the existing H.264, yuv420p, 1080×1920 output contract.

Known limits: Haar detection can miss profiles, small faces, occlusions, fast cuts, and rotated footage. Layout selection has no semantic speaker knowledge. Caption-safe margins are metadata and composition intent; subtitle collision avoidance is not implemented. Synthetic tests validate geometry and fallback logic but do not prove cinematic quality.

Manual visual QA checklist:

1. Generate the same authorized interview segment as Solo Focus, Dual Stacked, and Side-by-Side.
2. Confirm each output is 1080×1920 H.264/AAC with matching duration and audible synchronized audio.
3. Check both people remain undistorted and that scene cuts do not cause abrupt panel jumps.
4. Generate with captions and inspect subtitle placement in Caption Safe mode.
5. Test one-face, no-face, offscreen, profile, and brief-occlusion footage and confirm honest Solo Focus fallback status.
