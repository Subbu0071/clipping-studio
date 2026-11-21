"""Deterministic, filesystem-safe names for new Clipping Studio projects."""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
SEPARATOR = re.compile(r"\s+")


def clean_text(value, fallback="Untitled Project", limit=80):
    value = unicodedata.normalize("NFKC", str(value or "")).strip()
    value = INVALID.sub(" ", value)
    value = SEPARATOR.sub(" ", value).strip(" .")
    if not value:
        value = fallback
    if value.upper() in WINDOWS_RESERVED:
        value = f"{value} Project"
    return value[:limit].rstrip(" .") or fallback


def slugify(value, fallback="untitled-project", limit=48):
    value = unicodedata.normalize("NFKD", clean_text(value, "Untitled Project")).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-").lower()
    if not value or value.upper() in WINDOWS_RESERVED:
        value = fallback
    return value[:limit].strip("-") or fallback


def project_name(explicit, source_title, source_filename, project_id):
    base = explicit or source_title or Path(source_filename or "").stem or f"Untitled Project {project_id[:8]}"
    display = clean_text(base, f"Untitled Project {project_id[:8]}")
    return display, slugify(display)


def clip_title(entry, transcript=None, source_title="", index=0):
    if entry.get("title"):
        return clean_text(entry["title"], f"Short {index + 1}", 56)
    snippet = ""
    if transcript:
        start, end = float(entry.get("start", 0)), float(entry.get("start", 0)) + float(entry.get("duration", 0))
        parts = [s.get("text", "").strip() for s in transcript.get("segments", []) if float(s.get("end", 0)) > start and float(s.get("start", 0)) < end]
        snippet = " ".join(parts)
    title = clean_text(snippet, "") if snippet else clean_text(source_title, "")
    if not title:
        title = f"Short {index + 1:02d}"
    words = title.split()
    title = " ".join(words[:7]).strip(" .,:;-") or f"Short {index + 1:02d}"
    return title


def clip_filename(title, index, used=None):
    used = used if used is not None else set()
    slug = slugify(title, f"short-{index + 1:02d}", 52)
    base = f"{index + 1:02d}_{slug}"
    candidate = base
    suffix = 2
    while f"{candidate}.mp4".casefold() in used:
        candidate = f"{base}-{suffix}"
        suffix += 1
    filename = f"{candidate}.mp4"
    used.add(filename.casefold())
    return filename
