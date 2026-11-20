"""Atomic, versioned JSON metadata storage for local dashboard jobs."""
import copy
import json
import os
import re
import tempfile
import threading
from pathlib import Path

from core.clip_video import ClipError

SCHEMA_VERSION = "job.v1"
JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class JobStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def path_for(self, job_id):
        if not isinstance(job_id, str) or not JOB_ID_RE.fullmatch(job_id):
            raise ClipError("Invalid job identifier")
        return self.root / job_id / "job.json"

    def save(self, job):
        job_id = job.get("id")
        path = self.path_for(job_id)
        payload = {"schema_version": SCHEMA_VERSION, "saved_at": job.get("updated_at"), "job": copy.deepcopy(job)}
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock:
            fd, temp_name = tempfile.mkstemp(prefix=".job-", suffix=".tmp", dir=str(path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    json.dump(payload, handle, ensure_ascii=False, indent=2)
                    handle.write("\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_name, path)
            finally:
                Path(temp_name).unlink(missing_ok=True)

    def load_all(self):
        loaded = []
        with self.lock:
            for path in sorted(self.root.glob("*/job.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if data.get("schema_version") != SCHEMA_VERSION or not isinstance(data.get("job"), dict):
                        continue
                    job = data["job"]
                    if not JOB_ID_RE.fullmatch(str(job.get("id", ""))):
                        continue
                    loaded.append(job)
                except (OSError, ValueError, json.JSONDecodeError):
                    continue
        return loaded
