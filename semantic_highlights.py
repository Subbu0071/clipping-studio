"""Backward-compatible import shim for core.semantic_highlights."""
import sys
from core import semantic_highlights as _impl
sys.modules[__name__] = _impl
