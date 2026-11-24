# Local Audio Assets

This directory is a reusable, user-managed source library. It is intentionally separate from project-managed Audio Studio storage. Files are not imported automatically; choose files explicitly from Audio Studio when adding them to a project.

## Folders

- `background_music/` — music beds and songs used behind video.
- `sound_effects/` — impacts, transitions, ambience effects and other SFX.
- `voiceovers/` — narration, dialogue and recorded voice tracks.
- `ambient_sounds/` — room tone, environmental sound and atmospheres.
- `intro_outro/` — reusable opening and closing audio.
- `uncategorized/` — files awaiting organization.
- `licenses/` — local license notes and attribution records. Keep these documents private.

Supported formats are MP3, WAV, M4A, AAC, FLAC and OGG. Audio Studio validates the actual media contents with FFprobe during project import; file extensions alone are not trusted.

## Importing into Audio Studio

1. Place or download a source file into the appropriate folder.
2. Open Audio Studio and select a project video.
3. Use the Audio Library import control to choose the file explicitly.
4. Review the imported metadata and add the asset to the timeline as needed.

Import creates a validated, non-destructive project copy/reference. It does not move, overwrite or delete the source file in this library.

## Copyright and licenses

Keep license evidence or attribution instructions in `licenses/`, using a filename that clearly identifies the audio asset. Record the source, creator/copyright holder, license type, source URL, commercial-use and modification permissions, attribution text, and verification date. Audio Studio defaults rights status to **Unverified**; maintaining a record does not guarantee protection from copyright claims or platform restrictions.

Personal audio and license documents are ignored by Git. Only this README and directory placeholders are intended to be versioned.
