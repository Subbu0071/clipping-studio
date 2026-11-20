"""Backward-compatible CLI shim; implementation lives in core.batch_clips."""
from core.batch_clips import *

if __name__ == "__main__":
    raise SystemExit(main())
