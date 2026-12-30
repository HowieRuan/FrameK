# -*- coding: utf-8 -*-
"""Session recording: CSV time-series, metadata, periodic snapshots, history."""
from __future__ import annotations

import csv
import json
import math
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

CSV_FIELDS = [
    "elapsed_s", "time_iso", "width_px", "width_mm", "swelling_pct", "left_px", "right_px",
    "locked", "strength_left", "strength_right", "threshold", "mean_gray", "fps",
    "exposure_us", "gain_db", "note",
]


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def safe_filename(name: str, fallback: str = "session") -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", str(name or "")).strip(" ._")
    s = re.sub(r"\s+", "-", s)
    return (s[:40] or fallback)


def save_gray_png(path: Path, gray: np.ndarray) -> bool:
    """Write a 2-D uint8 PNG, Unicode-path safe, without pulling Qt into storage."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        import cv2
        ok, buf = cv2.imencode(".png", gray)
        if not ok:
            return False
        buf.tofile(str(path))
        return True
    except Exception:
        return False


def save_gray_npy(path: Path, gray: np.ndarray) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.save(str(path), gray)
        return True
    except Exception:
        return False


class SessionWriter:
    """Append-only session writer; metadata is rewritten atomically on change."""

    def __init__(self, base_dir: Path, meta: Dict[str, Any]) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        name = safe_filename(meta.get("name") or "session")
        session_dir = self.base_dir / f"{stamp}_{name}"
        suffix = 2
        while session_dir.exists():
            session_dir = self.base_dir / f"{stamp}_{name}_{suffix}"
            suffix += 1
        self.dir = session_dir
        self.snap_dir = session_dir / "snapshots"
        self.snap_dir.mkdir(parents=True, exist_ok=True)
        self.csv_path = session_dir / "timeseries.csv"
        self.meta_path = session_dir / "session.json"
        self.meta: Dict[str, Any] = dict(meta)
        self.meta.update({
            "id": session_dir.name, "status": "recording",
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "started_unix": time.time(), "ended_at": None, "duration_s": 0.0,
            "samples": 0, "events": [], "snapshots": [],
        })
        self._fh = open(self.csv_path, "w", newline="", encoding="utf-8-sig")
        self._writer = csv.DictWriter(self._fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        self._writer.writeheader()
        self._fh.flush()
        self._last_meta_flush = time.monotonic()
        self._closed = False
        self._write_meta()

    def _write_meta(self) -> None:
        try:
            _atomic_write_json(self.meta_path, self.meta)
        except Exception:
            pass
        self._last_meta_flush = time.monotonic()

    # -- data -------------------------------------------------------------- #
    def write_row(self, row: Dict[str, Any]) -> None:
        if self._closed:
            return
        try:
            self._writer.writerow(row)
            self._fh.flush()
            self.meta["samples"] = int(self.meta.get("samples", 0)) + 1
            self.meta["duration_s"] = max(float(self.meta.get("duration_s", 0.0)), float(row.get("elapsed_s", 0.0) or 0.0))
            if time.monotonic() - self._last_meta_flush > 10.0:
                self._write_meta()
        except Exception:
            pass

    def save_snapshot(self, gray: np.ndarray, elapsed: float, tag: str = "") -> Optional[str]:
        if self._closed or gray is None:
            return None
        name = f"t{elapsed:07.2f}s" + (f"_{safe_filename(tag, 'note')}" if tag else "") + ".png"
        path = self.snap_dir / name
        if save_gray_png(path, gray):
            rel = str(path.relative_to(self.dir)).replace("\\", "/")
            snaps = self.meta.setdefault("snapshots", [])
            snaps.append(rel)
            self._write_meta()
            return rel
        return None

    def add_event(self, event: Dict[str, Any]) -> None:
        if self._closed:
            return
        self.meta.setdefault("events", []).append(event)
        self._write_meta()

    def update_meta(self, **kwargs: Any) -> None:
        if self._closed:
            return
        self.meta.update(kwargs)
        self._write_meta()

    def finalize(self, note: str = "") -> Dict[str, Any]:
        if self._closed:
            return self.meta
        self._closed = True
        try:
            self._fh.flush()
            self._fh.close()
        except Exception:
            pass
        self.meta["status"] = "completed"
        self.meta["ended_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        self.meta["ended_unix"] = time.time()
        if note:
            self.meta["end_note"] = note
        self._write_meta()
        return self.meta


# --------------------------------------------------------------------------- #
# History
# --------------------------------------------------------------------------- #
def list_sessions(base_dir: Path | str) -> List[Dict[str, Any]]:
    base = Path(base_dir)
    out: List[Dict[str, Any]] = []
    if not base.exists():
        return out
    try:
        dirs = [p for p in base.iterdir() if p.is_dir()]
    except Exception:
        return out
    for d in dirs:
        mp = d / "session.json"
        if not mp.exists():
            continue
        try:
            meta = json.loads(mp.read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                continue
            meta["_dir"] = str(d)
            out.append(meta)
        except Exception:
            continue
    out.sort(key=lambda m: float(m.get("started_unix") or 0.0), reverse=True)
    return out


def export_csv(session_dir: str | Path, dst: str | Path) -> bool:
    src = Path(session_dir) / "timeseries.csv"
    if not src.exists():
        return False
    shutil.copyfile(src, Path(dst))
    return True


def load_samples(csv_path: Path | str, max_points: int = 4000) -> Optional[Dict[str, np.ndarray]]:
    """Read a recorded CSV into column arrays for plotting (decimated if huge)."""
    t, w, sw, mm, lk = [], [], [], [], []
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                def num(key: str) -> float:
                    try:
                        v = float(row.get(key, ""))
                        return v if math.isfinite(v) else float("nan")
                    except Exception:
                        return float("nan")
                t.append(num("elapsed_s"))
                w.append(num("width_px"))
                sw.append(num("swelling_pct"))
                mm.append(num("width_mm"))
                try:
                    lk.append(1.0 if int(float(row.get("locked", "0") or 0)) == 1 else 0.0)
                except Exception:
                    lk.append(float("nan"))
    except Exception:
        return None
    if not t:
        return None
    t_a = np.array(t, dtype=float)
    w_a = np.array(w, dtype=float)
    sw_a = np.array(sw, dtype=float)
    mm_a = np.array(mm, dtype=float)
    lk_a = np.array(lk, dtype=float)
    if t_a.size > max_points:
        idx = np.linspace(0, t_a.size - 1, max_points).astype(int)
        t_a, w_a, sw_a, mm_a, lk_a = t_a[idx], w_a[idx], sw_a[idx], mm_a[idx], lk_a[idx]
    return {"t": t_a, "width_px": w_a, "swelling_pct": sw_a, "width_mm": mm_a, "locked": lk_a, "total": t_a.size}


def summarize(meta: Dict[str, Any], samples: Optional[Dict[str, np.ndarray]] = None) -> Dict[str, Any]:
    """Compute small summary numbers for a recorded session."""
    out = {"peak_swelling": float("nan"), "final_swelling": float("nan"), "min_width": float("nan"),
           "max_width": float("nan"), "locked_ratio": float("nan")}
    if samples is not None:
        sw = samples.get("swelling_pct")
        w = samples.get("width_px")
        if sw is not None and sw.size:
            finite = sw[np.isfinite(sw)]
            if finite.size:
                out["peak_swelling"] = float(np.nanmax(finite))
                out["final_swelling"] = float(finite[-1])
        if w is not None and w.size:
            finite = w[np.isfinite(w)]
            if finite.size:
                out["min_width"] = float(finite.min())
                out["max_width"] = float(finite.max())
        lk = samples.get("locked")
        if lk is not None and lk.size:
            finite = lk[np.isfinite(lk)]
            if finite.size:
                out["locked_ratio"] = float(finite.mean() * 100.0)
    return out
