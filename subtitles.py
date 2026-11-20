"""Backward-compatible CLI shim; implementation lives in services.subtitles."""
import sys
from services import subtitles as _impl

if __name__ == "__main__":
    _impl.main()
sys.modules[__name__] = _impl
