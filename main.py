# -*- coding: utf-8 -*-
"""FrameK launcher (development and PyInstaller entry point)."""
from __future__ import annotations

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from framek.app import run
    raise SystemExit(run())
