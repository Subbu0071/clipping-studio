# Architecture

`core/` contains deterministic analysis and planning logic; `services/` coordinates FFmpeg, transcription, rendering, and export; `storage/` owns versioned job metadata and asset resolution; `app.py`, `web/`, and root scripts expose the local Flask dashboard and command-line entry points. Jobs use isolated directories and persisted JSON metadata. Source files are not overwritten; generated exports create new artifacts. Optional native tools are invoked separately and are not bundled.
