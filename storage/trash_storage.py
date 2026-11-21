"""Recoverable trash for generated job media.

Only server-discovered generated clips are eligible. Managed source videos are
intentionally excluded because they may be shared by multiple projects.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from core.clip_video import ClipError


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TrashStorage:
    def __init__(self, app):
        self.app = app
        self.root = (Path(app.config["JOB_DIR"]).resolve().parent / "trash").resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.journal = self.root / "operations.json"
        self.lock = threading.RLock()
        self._reconcile()

    def _write_json(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".trash-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(value, handle, ensure_ascii=False, indent=2)
                handle.write("\n"); handle.flush(); os.fsync(handle.fileno())
            os.replace(name, path)
        finally:
            Path(name).unlink(missing_ok=True)

    def _records(self):
        records = []
        for path in self.root.glob("*/record.json"):
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(item, dict) and item.get("state") == "trashed":
                    records.append(item)
            except (OSError, ValueError, TypeError):
                continue
        return sorted(records, key=lambda item: item.get("deleted_at", ""), reverse=True)

    def project_trash_record(self, job_id):
        return next((item for item in self._records() if item.get("type") == "project" and item.get("job_id") == job_id), None)

    def project_is_trashed(self, job_id):
        return self.project_trash_record(job_id) is not None

    @staticmethod
    def _public(item):
        return {k: v for k, v in item.items() if k not in {"path", "trash_path", "related_paths", "related_trash_paths", "_related_paths"}}

    def _managed(self, path, allow_missing=False):
        candidate = Path(path)
        if not candidate.is_absolute():
            raise ClipError("Managed paths must be absolute")
        candidate = candidate.resolve(strict=False)
        roots = [Path(self.app.config["JOB_DIR"]).resolve(), Path(self.app.config["METADATA_DIR"]).resolve(), Path(self.app.config.get("PROJECTS_DIR", self.app.config["METADATA_DIR"])).resolve(), self.root]
        if not any(candidate == root or root in candidate.parents for root in roots):
            raise ClipError("Path is outside generated application storage")
        if not allow_missing and not candidate.is_file():
            raise ClipError("Managed file is missing")
        if candidate.is_symlink() or (candidate.exists() and getattr(candidate.stat(), "st_file_attributes", 0) & 0x400):
            raise ClipError("Links and reparse points cannot be trashed")
        return candidate

    def _managed_dir(self, path, allow_missing=False):
        candidate = Path(path).resolve(strict=False)
        roots = [Path(self.app.config["JOB_DIR"]).resolve(), Path(self.app.config.get("PROJECTS_DIR", self.app.config["METADATA_DIR"])).resolve(), self.root]
        if not any(candidate == root or root in candidate.parents for root in roots):
            raise ClipError("Path is outside generated application storage")
        if not allow_missing and not candidate.is_dir():
            raise ClipError("Managed project directory is missing")
        if candidate.is_symlink() or (candidate.exists() and getattr(candidate.stat(), "st_file_attributes", 0) & 0x400):
            raise ClipError("Links and reparse points cannot be trashed")
        return candidate

    def _item_id(self, job_id, filename):
        return hashlib.sha256(f"clip:{job_id}:{filename}".encode()).hexdigest()[:32]

    def _project_root(self, job):
        configured = job.get("project_output_dir")
        if configured:
            candidate = Path(configured).resolve()
            root = Path(self.app.config.get("PROJECTS_DIR", self.app.config["METADATA_DIR"])).resolve()
            if candidate == root or root in candidate.parents:
                return candidate
        return (Path(self.app.config["JOB_DIR"]) / job["id"]).resolve()

    def inventory(self):
        items = []
        for job in self.app.job_manager.all_jobs():
            if job.get("status") in {"queued", "running"}:
                continue
            for clip in job.get("clips", []):
                if clip.get("trashed"):
                    continue
                filename = clip.get("filename")
                if not filename or Path(filename).name != filename:
                    continue
                root = self._project_root(job)
                path = root / ("shorts" if (root / "shorts").is_dir() else "clips") / filename
                try:
                    path = self._managed(path)
                except ClipError:
                    continue
                related = []
                stem = Path(filename).stem
                for directory, pattern in ((root / "captions", f"{stem}*"), (root / ("thumbnails" if (root / "thumbnails").is_dir() else "thumbs"), f"*")):
                    if directory.is_dir():
                        related.extend(p for p in directory.glob(pattern) if p.is_file() and not p.is_symlink())
                items.append({"id": self._item_id(job["id"], filename), "type": "generated_reel", "job_id": job["id"], "filename": filename, "path": str(path), "_related_paths": [str(p) for p in related], "size": sum(p.stat().st_size for p in [path, *related]), "related_count": len(related), "state": "active"})
        return items

    def list_trash(self):
        return [self._public(item) for item in self._records()]

    def _find_active(self, item_id):
        return next((item for item in self.inventory() if item["id"] == item_id), None)

    def move_to_trash(self, item_id):
        with self.lock:
            item = self._find_active(item_id)
            if not item:
                raise ClipError("Generated reel was not found or is already in Trash")
            job = self.app.job_manager.snapshot(item["job_id"])
            if not job or job.get("status") in {"queued", "running"}:
                raise ClipError("Cannot trash media from an active job")
            source = self._managed(item["path"])
            trash_id = uuid.uuid4().hex
            destination = self.root / trash_id / "payload" / item["filename"]
            record = {**item, "trash_id": trash_id, "state": "moving", "deleted_at": _now(), "trash_path": str(destination), "related_trash_paths": []}
            record["related_paths"] = item.get("_related_paths", [])
            record.pop("_related_paths", None)
            self._write_json(self.root / trash_id / "record.json", record)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
            for related_name, related_path in enumerate(item.get("_related_paths", [])):
                related_source = self._managed(related_path)
                related_destination = destination.parent / "related" / f"{related_name:03d}-{Path(related_path).name}"
                related_destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(related_source), str(related_destination))
                record["related_trash_paths"].append(str(related_destination))
            record["state"] = "trashed"
            self._write_json(self.root / trash_id / "record.json", record)
            self.app.job_manager._update(item["job_id"], clips=[{**clip, "trashed": True} if clip.get("filename") == item["filename"] else clip for clip in job.get("clips", [])])
            return self._public(record)

    def restore_from_trash(self, trash_id):
        with self.lock:
            record = self._record(trash_id)
            if record.get("state") != "trashed":
                raise ClipError("Trash item is not restorable")
            destination = self._managed(record["path"], allow_missing=True)
            source = Path(record["trash_path"]).resolve()
            if destination.exists():
                raise ClipError("Restore conflict: generated filename already exists")
            if not source.is_file() or source.is_symlink():
                raise ClipError("Trash payload is missing or unsafe")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
            for related_source_text in record.get("related_trash_paths", []):
                related_source = Path(related_source_text).resolve()
                if not related_source.is_file() or related_source.is_symlink():
                    continue
                original = Path(record.get("related_paths", [])[record.get("related_trash_paths", []).index(related_source_text)])
                related_destination = self._managed(original, allow_missing=True)
                if related_destination.exists():
                    raise ClipError("Restore conflict: related caption or preview exists")
                related_destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(related_source), str(related_destination))
            record["state"] = "restored"; record["restored_at"] = _now()
            self._write_json(self.root / trash_id / "record.json", record)
            job = self.app.job_manager.snapshot(record["job_id"])
            if job:
                self.app.job_manager._update(record["job_id"], clips=[{**clip, "trashed": False} if clip.get("filename") == record["filename"] else clip for clip in job.get("clips", [])])
            return self._public(record)

    def permanently_delete(self, trash_id, confirmed=False):
        if not confirmed:
            raise ClipError("Permanent delete requires explicit confirmation")
        with self.lock:
            record = self._record(trash_id)
            if record.get("state") != "trashed":
                raise ClipError("Trash item is not available for permanent deletion")
            source = Path(record["trash_path"]).resolve()
            if source.exists():
                self._managed(source)
                source.unlink()
            record["state"] = "deleted"; record["deleted_permanently_at"] = _now()
            self._write_json(self.root / trash_id / "record.json", record)
            return {"trash_id": trash_id, "state": "deleted", "reclaimed_bytes": int(record.get("size", 0))}

    def bulk_permanently_delete(self, trash_ids, confirmed=False):
        if not confirmed:
            raise ClipError("Bulk permanent deletion requires explicit confirmation")
        if not isinstance(trash_ids, list) or not trash_ids:
            raise ClipError("Select at least one Trash item")
        unique = list(dict.fromkeys(trash_ids))
        with self.lock:
            records = [self._record(item_id) for item_id in unique]
            if any(record.get("state") != "trashed" for record in records):
                raise ClipError("Every selected item must still be in Trash")
            selected_projects = {record.get("job_id") for record in records if record.get("type") == "project"}
            selected_clips = {record.get("job_id") for record in records if record.get("type") == "generated_reel"}
            overlap = selected_projects & selected_clips
            if overlap:
                raise ClipError("Select either a project or its clips, not both")
            results = []
            for record in records:
                try:
                    result = self.permanently_delete_project(record["trash_id"], True) if record.get("type") == "project" else self.permanently_delete(record["trash_id"], True)
                    results.append({"trash_id": record["trash_id"], "ok": True, **result})
                except (ClipError, OSError) as exc:
                    results.append({"trash_id": record.get("trash_id"), "ok": False, "error": str(exc)})
            return {"results": results, "ok": all(item["ok"] for item in results), "partial": any(item["ok"] for item in results) and not all(item["ok"] for item in results)}

    def project_inventory(self):
        items = []
        for job in self.app.job_manager.all_jobs():
            if job.get("project_trashed") or job.get("project_deleted") or self.project_is_trashed(job.get("id")):
                continue
            job_id = job.get("id", "")
            if not isinstance(job_id, str) or len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
                continue
            path = self._project_root(job)
            metadata = (Path(self.app.config["METADATA_DIR"]) / job_id / "job.json").resolve()
            if metadata.is_symlink() or (not metadata.is_file() and not path.is_dir()):
                continue
            files = [p for p in path.rglob("*") if p.is_file() and not p.is_symlink()] if path.is_dir() else []
            status = job.get("status")
            items.append({"id": hashlib.sha256(f"project:{job_id}".encode()).hexdigest()[:32], "type": "project", "job_id": job_id, "name": job.get("project_display_name") or job.get("source", {}).get("filename") or f"Project {job_id[:8]}", "clip_count": len([c for c in job.get("clips", []) if not c.get("trashed")]), "size": sum(p.stat().st_size for p in files), "state": "active", "deletion_allowed": status not in {"queued", "running"}, "deletion_reason": "Project is processing; wait until it finishes" if status in {"queued", "running"} else "Move project and its generated assets to Trash"})
        return items

    def project_deletion(self, job):
        """Return the server-owned deletion capability for a public job."""
        job_id = job.get("id", "") if isinstance(job, dict) else ""
        valid_id = isinstance(job_id, str) and len(job_id) == 32 and all(c in "0123456789abcdef" for c in job_id)
        if not valid_id:
            return {"allowed": False, "reason": "Project identity could not be validated safely"}
        if job.get("project_trashed") or job.get("project_deleted") or self.project_is_trashed(job_id):
            return {"allowed": False, "reason": "Project is already in Trash"}
        status = job.get("status")
        if status in {"queued", "running"}:
            return {"allowed": False, "reason": "Project is processing; wait until it finishes"}
        metadata = Path(self.app.config["METADATA_DIR"]) / job_id / "job.json"
        media = Path(self.app.config["JOB_DIR"]) / job_id
        if not metadata.is_file() and not media.is_dir():
            return {"allowed": False, "reason": "Project ownership could not be validated safely"}
        return {"allowed": True, "reason": "Move project and its generated assets to Trash"}

    def move_project_to_trash(self, project_id):
        with self.lock:
            item = next((x for x in self.project_inventory() if x["id"] == project_id), None)
            if not item:
                raise ClipError("Project was not found or is already in Trash")
            job = self.app.job_manager.snapshot(item["job_id"])
            if not job or job.get("status") in {"queued", "running"}:
                raise ClipError("Cannot trash an active project")
            if any(record.get("type") == "generated_reel" and record.get("job_id") == item["job_id"] for record in self._records()):
                raise ClipError("Project contains a clip already in Trash; restore it before moving the project")
            source = self._managed_dir(self._project_root(job), allow_missing=True)
            trash_id = uuid.uuid4().hex
            destination = self.root / trash_id / "payload" / item["job_id"]
            record = {**item, "trash_id": trash_id, "state": "moving", "deleted_at": _now(), "path": str(source), "trash_path": str(destination)}
            self._write_json(self.root / trash_id / "record.json", record)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if source.exists():
                shutil.move(str(source), str(destination))
            else:
                destination.mkdir(parents=True, exist_ok=True)
            record["state"] = "trashed"
            self._write_json(self.root / trash_id / "record.json", record)
            self.app.job_manager._update(item["job_id"], project_trashed=True)
            return self._public(record)

    def restore_project_from_trash(self, trash_id):
        with self.lock:
            record = self._record(trash_id)
            if record.get("type") != "project" or record.get("state") != "trashed":
                raise ClipError("Trash item is not a restorable project")
            source = self._managed_dir(record["trash_path"])
            destination = self._managed_dir(record["path"], allow_missing=True)
            if destination.exists():
                raise ClipError("Restore conflict: project directory already exists")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
            record["state"] = "restored"; record["restored_at"] = _now()
            self._write_json(self.root / trash_id / "record.json", record)
            self.app.job_manager._update(record["job_id"], project_trashed=False, project_deleted=False)
            return self._public(record)

    def permanently_delete_project(self, trash_id, confirmed=False):
        if not confirmed:
            raise ClipError("Permanent project deletion requires explicit confirmation")
        with self.lock:
            record = self._record(trash_id)
            if record.get("type") != "project" or record.get("state") != "trashed":
                raise ClipError("Trash item is not an available project")
            source = self._managed_dir(record["trash_path"])
            if source.is_dir():
                if any(p.is_symlink() for p in source.rglob("*")):
                    raise ClipError("Project contains an unsafe link")
                shutil.rmtree(source)
            record["state"] = "deleted"; record["deleted_permanently_at"] = _now()
            self._write_json(self.root / trash_id / "record.json", record)
            self.app.job_manager._update(record["job_id"], project_deleted=True)
            return {"trash_id": trash_id, "state": "deleted", "reclaimed_bytes": int(record.get("size", 0))}

    def empty_trash(self, confirmed=False):
        if not confirmed:
            raise ClipError("Empty Trash requires explicit confirmation")
        results = []
        for record in self._records():
            try:
                results.append(self.permanently_delete_project(record["trash_id"], True) if record.get("type") == "project" else self.permanently_delete(record["trash_id"], True))
            except ClipError as exc: results.append({"trash_id": record.get("trash_id"), "error": str(exc)})
        return results

    def storage_summary(self):
        roots = {"source_video_storage": Path(self.app.config["INPUT_DIR"]).resolve(), "generated_reel_storage": Path(self.app.config["JOB_DIR"]).resolve(), "project_metadata_storage": Path(self.app.config["METADATA_DIR"]).resolve()}
        sizes = {}
        for key, root in roots.items():
            total = 0
            if root.is_dir():
                for path in root.rglob("*"):
                    if path.is_file() and not path.is_symlink():
                        try: total += path.stat().st_size
                        except OSError: pass
            sizes[key] = total
        trash = sum(int(item.get("size", 0)) for item in self._records())
        sizes["trash_storage"] = trash
        sizes["total_managed_storage"] = sum(sizes.values())
        sizes["potentially_reclaimable_trash"] = trash
        return sizes

    def _record(self, trash_id):
        if not isinstance(trash_id, str) or len(trash_id) != 32 or any(c not in "0123456789abcdef" for c in trash_id):
            raise ClipError("Invalid Trash identifier")
        path = self.root / trash_id / "record.json"
        if not path.is_file(): raise ClipError("Trash item was not found")
        try: return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc: raise ClipError("Trash metadata is invalid") from exc

    def _reconcile(self):
        # Preserve uncertain interrupted moves for manual recovery.
        for path in self.root.glob("*/record.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                if record.get("state") == "moving":
                    record["state"] = "recovery_required"
                    self._write_json(path, record)
            except (OSError, ValueError, TypeError):
                continue
