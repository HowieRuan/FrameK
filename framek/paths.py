# -*- coding: utf-8 -*-
"""Application paths and persistent, non-secret user settings."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict


def _resolve_root() -> Path:
    """Folder that holds ``config/``, ``sessions/`` and ``gentl/``.

    * ``FRAMEK_HOME`` overrides everything (portable / test runs).
    * A frozen build (PyInstaller) keeps its data next to the executable, not
      inside ``_internal``.
    * A source checkout uses the repository root.
    """
    env = os.environ.get("FRAMEK_HOME", "").strip()
    if env:
        try:
            return Path(env).expanduser().resolve()
        except Exception:
            pass
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


ROOT = _resolve_root()
CONFIG_DIR = ROOT / "config"
SECURITY_FILE = CONFIG_DIR / "security.json"
LOCK_STATE_FILE = CONFIG_DIR / "lock_state.json"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
DEFAULT_SESSIONS_DIR = ROOT / "sessions"
GENTL_DIR = ROOT / "gentl"

# The user keeps the original plain-text PIN here. It is only read by
# tools/set_pin.py (to create a salted hash) or on explicit user request in
# the first-run screen; the app itself verifies against security.json.
PIN_SOURCE_FILE = Path(os.environ.get("FRAMEK_PIN_FILE", r"D:\DATA\RHW\PIN.txt"))
SDK_ROOT = Path(os.environ.get("GALAXY_GENICAM_ROOT", r"C:\Program Files\Daheng Imaging\GalaxySDK\GenICam")).parent

DEFAULT_RAIL: Dict[str, Any] = {
    "axis": "h",
    "polarity": "auto",
    "band": 80.0,
    "search": 24.0,
    "smooth": 1.5,
    "min_strength": 1.0,
    "a1_frac": 0.36,
    "a2_frac": 0.64,
    "center_frac": 0.5,
    "enabled": True,
    "track": True,
    "detect": True,
    "auto_threshold": True,
}

DEFAULT_SETTINGS: Dict[str, Any] = {
    "auto_lock_minutes": 15,
    "analysis_rate_hz": 10.0,
    "snapshot_interval_s": 2.0,
    "sessions_dir": "",
    "display_enhance": True,
    "px_per_mm": 0.0,
    "last_source": "",
    "rail": dict(DEFAULT_RAIL),
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings() -> Dict[str, Any]:
    data: Dict[str, Any] = {}
    try:
        if SETTINGS_FILE.exists():
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    merged = _deep_merge(DEFAULT_SETTINGS, data if isinstance(data, dict) else {})
    merged["rail"] = _deep_merge(DEFAULT_RAIL, merged.get("rail") or {})
    return merged


def save_settings(settings: Dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(SETTINGS_FILE)


def sessions_dir(settings: Dict[str, Any] | None = None) -> Path:
    s = settings if settings is not None else load_settings()
    custom = str(s.get("sessions_dir") or "").strip()
    p = Path(custom) if custom else DEFAULT_SESSIONS_DIR
    p.mkdir(parents=True, exist_ok=True)
    return p


def find_manual() -> Path | None:
    """Locate the offline user manual: bundled copy first, then the repo docs/ folder."""
    for p in (ROOT / "使用说明书.md", ROOT / "docs" / "MANUAL.md"):
        try:
            if p.is_file():
                return p
        except Exception:
            continue
    return None
