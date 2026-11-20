"""Backward-compatible CLI shim; implementation lives in core.clip_video."""
from core.clip_video import *

if __name__ == "__main__":
    raise SystemExit(main())
