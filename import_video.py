"""Backward-compatible CLI shim; implementation lives in services.import_video."""
import sys
from services import import_video as _impl

if __name__ == "__main__":
    raise SystemExit(_impl.main())
sys.modules[__name__] = _impl
