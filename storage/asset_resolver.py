"""Framework-independent inventory and resolution of generated media assets.

The resolver deliberately treats a logical clip (``lineage_id``) and a
physical media revision (``asset_id``) as different things.  It accepts the
already persisted job/project dictionaries used by Clipping Studio and never
creates, moves, or migrates media.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable, Mapping
from urllib.parse import unquote, urlsplit


class AssetResolutionError(ValueError):
    """Base error for invalid, unavailable, or ambiguous asset references."""


class AssetNotFound(AssetResolutionError):
    pass


class AmbiguousAsset(AssetResolutionError):
    pass


class UnsafeAssetReference(AssetResolutionError):
    pass


_SAFE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,256}$")
_MEDIA_SUFFIXES = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}


@dataclass(frozen=True)
class AssetRecord:
    asset_id: str
    project_id: str
    job_id: str
    clip_id: str
    lineage_id: str
    revision_id: str
    asset_kind: str
    display_name: str
    filename: str
    media_relative_path: str
    media_url: str
    thumbnail_url: str | None
    source_asset_id: str | None
    source_start: float | None
    source_end: float | None
    duration: float | None
    availability: str
    availability_reason: str | None
    caption_burn_in: str
    trashed: bool = False

    def to_dict(self):
        return asdict(self)


def _text(value, fallback=""):
    return str(value).strip() if value is not None else fallback


def _number(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result >= 0 else None


def _digest(*parts):
    return hashlib.sha256("\x1f".join(_text(part) for part in parts).encode("utf-8")).hexdigest()[:32]


def _safe_relative(value):
    value = unquote(_text(value)).replace("\\", "/")
    if not value or value.startswith("/") or re.match(r"^[A-Za-z]:", value) or value.startswith("//"):
        raise UnsafeAssetReference("Media reference must be relative")
    path = PurePosixPath(value)
    if any(part in {"", ".", ".."} for part in path.parts):
        raise UnsafeAssetReference("Media reference contains unsafe path components")
    return "/".join(path.parts)


def _under(root: Path, relative: str):
    if root is None:
        raise AssetNotFound("No approved storage root for asset")
    root = root.resolve()
    candidate = (root / Path(*PurePosixPath(relative).parts)).resolve(strict=False)
    if candidate != root and root not in candidate.parents:
        raise UnsafeAssetReference("Media path escapes approved storage")
    return candidate


def _relative_under(root: Path, path: Path):
    try:
        return path.resolve(strict=False).relative_to(root.resolve()).as_posix()
    except ValueError as exc:
        raise UnsafeAssetReference("Media path is outside approved storage") from exc


def _project_id(record):
    return _text(record.get("project_id") or record.get("id") or record.get("job_id"))


def _media_path(record, clip, project_root, job_root):
    media_url = _text(clip.get("media_url"))
    if media_url.startswith("/media/"):
        parts = media_url.split("/", 3)
        if len(parts) == 4 and parts[2] == _text(record.get("id") or record.get("job_id")):
            relative = parts[3]
            if relative.startswith("project/"):
                relative = relative[8:]
            return _safe_relative(relative), project_root
    explicit = clip.get("media_relative_path") or clip.get("media_path")
    if explicit:
        return _safe_relative(explicit), project_root
    filename = _safe_relative(clip.get("filename"))
    kind = _text(clip.get("asset_kind"))
    if project_root is not None:
        if kind == "edited_version" or clip.get("source_filename"):
            candidates = [f"edited/{filename}", f"edited/edited/{filename}", f"shorts/{filename}"]
        else:
            candidates = [f"shorts/{filename}", f"clips/{filename}"]
        for relative in candidates:
            if _under(project_root, relative).is_file():
                return relative, project_root
        return candidates[0], project_root
    if job_root is None:
        raise AssetNotFound("No approved storage root for asset")
    return f"clips/{filename}", job_root


def _record_asset(record, clip, project_root, job_root, trashed=False):
    job_id = _text(record.get("id") or record.get("job_id"))
    project_id = _project_id(record)
    filename = _text(clip.get("filename"))
    if not filename:
        return None
    media_relative, root = _media_path(record, clip, project_root, job_root)
    physical = _under(root, media_relative)
    media_root_kind = "project" if project_root is not None else "job"
    kind = _text(clip.get("asset_kind")) or ("edited_version" if clip.get("source_filename") or "edited" in media_relative else "original_generated")
    clip_id = _text(clip.get("clip_id")) or _digest(project_id, "clip", media_relative)
    lineage = _text(clip.get("lineage_id")) or _text(clip.get("source_clip_id")) or clip_id
    revision = _text(clip.get("revision_id")) or ("r" + _digest(media_relative, _text(clip.get("updated_at")))[:12])
    asset_id = _text(clip.get("asset_id")) or _digest(project_id, kind, media_relative, revision)
    duration = _number(clip.get("duration"))
    start = _number(clip.get("source_start", clip.get("start")))
    end = _number(clip.get("source_end"))
    if end is None and start is not None and duration is not None:
        end = round(start + duration, 3)
    available = physical.is_file() and physical.suffix.lower() in _MEDIA_SUFFIXES and not trashed
    reason = None if available else ("asset is trashed" if trashed else "media file is missing or unsupported")
    burned = "burned" if clip.get("captioned_media_url") or clip.get("burned") else "clean"
    return AssetRecord(asset_id, project_id, job_id, clip_id, lineage, revision, kind,
                       _text(clip.get("title") or clip.get("display_name"), Path(filename).stem),
                       filename, f"{media_root_kind}/{media_relative}" if media_root_kind == "job" else media_relative,
                       media_url_for(job_id, media_root_kind, media_relative), _text(clip.get("thumbnail_url")) or None, _text(clip.get("source_asset_id")) or None,
                       start, end, duration, "available" if available else "unavailable", reason, burned, trashed)


def media_url_for(job_id, root_kind, relative):
    return f"/media/{job_id}/{relative}" if root_kind == "job" else f"/media/{job_id}/project/{relative}"


def build_inventory(records: Iterable[Mapping], *, job_root=None, projects_root=None, trashed_project_ids=()) -> list[AssetRecord]:
    """Build deterministic active-media inventory from persisted job records.

    ``job_root`` is the approved ``output/web_jobs`` root and ``projects_root``
    is the approved ``output/projects`` root.  The function only returns
    available, non-trashed assets; use ``include_unavailable`` in
    :func:`inspect_inventory` when diagnostics are needed.
    """
    job_root = Path(job_root).resolve() if job_root else None
    projects_root = Path(projects_root).resolve() if projects_root else None
    trashed = {str(item) for item in trashed_project_ids}
    found = {}
    for record in records or []:
        if not isinstance(record, Mapping):
            continue
        project_id = _project_id(record)
        if not project_id or project_id in trashed:
            continue
        project_dir = Path(_text(record.get("project_output_dir"))).resolve() if record.get("project_output_dir") else None
        if project_dir and projects_root and not (project_dir == projects_root or projects_root in project_dir.parents):
            continue
        if project_dir is None and projects_root and record.get("project_folder"):
            project_dir = _under(projects_root, _safe_relative(record["project_folder"]))
        base = project_dir if project_dir and project_dir.is_dir() else None
        for clip in list(record.get("clips") or []) + list(record.get("edited_clips") or []):
            try:
                asset = _record_asset(record, clip, base, job_root / _text(record.get("id")) if job_root and record.get("id") else None, project_id in trashed or bool(clip.get("trashed")))
            except AssetNotFound:
                continue
            if asset and asset.availability == "available":
                found.setdefault(asset.asset_id, asset)
    return sorted(found.values(), key=lambda item: (item.project_id, item.media_relative_path, item.asset_id))


def inspect_inventory(records, **kwargs):
    """Return available and unavailable records for diagnostics and QA."""
    result = []
    for record in records or []:
        project_id = _project_id(record)
        project_dir = Path(_text(record.get("project_output_dir"))).resolve() if record.get("project_output_dir") else None
        for clip in list(record.get("clips") or []) + list(record.get("edited_clips") or []):
            try:
                asset = _record_asset(record, clip, project_dir, Path(kwargs["job_root"]).resolve() / _text(record.get("id")) if kwargs.get("job_root") and record.get("id") else None, project_id in set(kwargs.get("trashed_project_ids", ())) or bool(clip.get("trashed")))
                if asset:
                    result.append(asset)
            except AssetResolutionError:
                continue
    return sorted(result, key=lambda item: (item.project_id, item.media_relative_path, item.asset_id))


def resolve_asset(assets: Iterable[AssetRecord], *, asset_id=None, media_relative_path=None, media_url=None, filename=None, project_id=None) -> AssetRecord:
    """Resolve using immutable ID, path, URL, then unique legacy filename."""
    candidates = [asset for asset in assets if not project_id or asset.project_id == project_id]
    for field, value in (("asset_id", asset_id), ("media_relative_path", media_relative_path), ("media_url", media_url)):
        if value is None:
            continue
        wanted = _safe_relative(value) if field == "media_relative_path" else _text(value)
        matches = [asset for asset in candidates if getattr(asset, field) == wanted]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise AmbiguousAsset(f"Multiple assets match {field}")
        raise AssetNotFound(f"No asset matches {field}")
    if filename is not None:
        matches = [asset for asset in candidates if asset.filename == _text(filename)]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise AmbiguousAsset("Filename matches multiple assets")
    raise AssetNotFound("No asset reference supplied or asset was not found")


__all__ = ["AssetRecord", "AssetResolutionError", "AssetNotFound", "AmbiguousAsset", "UnsafeAssetReference", "build_inventory", "inspect_inventory", "resolve_asset"]
