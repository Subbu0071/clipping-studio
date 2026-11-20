"""Backward-compatible import shim for core.smart_reframe."""
import sys
from core import smart_reframe as _impl
sys.modules[__name__] = _impl
