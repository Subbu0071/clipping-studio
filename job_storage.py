"""Backward-compatible import shim for storage.job_storage."""
import sys
from storage import job_storage as _impl
sys.modules[__name__] = _impl
