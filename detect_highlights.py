"""Backward-compatible CLI shim; implementation lives in core.detect_highlights."""
import sys
from core import detect_highlights as _impl

if __name__ == "__main__":
    raise SystemExit(_impl.main())
sys.modules[__name__] = _impl
