#!/usr/bin/env python3
"""Compatibility entry point for the modular workflow-evolution manager."""

from __future__ import annotations

import sys
from pathlib import Path


HELPERS_DIR = Path(__file__).resolve().parent
if str(HELPERS_DIR) not in sys.path:
    sys.path.insert(0, str(HELPERS_DIR))

from workflow_evolution_lib import *  # noqa: E402,F403
from workflow_evolution_lib import __all__ as _LIBRARY_EXPORTS  # noqa: E402
from workflow_evolution_lib.cli import main  # noqa: E402

__all__ = list(_LIBRARY_EXPORTS)


if __name__ == "__main__":
    raise SystemExit(main())
