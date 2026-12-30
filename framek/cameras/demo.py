# -*- coding: utf-8 -*-
"""Synthetic swelling specimen for demos, UI testing and training.

The simulated specimen is a dark soft-edged rectangular gel in the centre of a
bright field.  Its width swells by 25 % and its height by 18 % with a 24 s
breathing cycle.  It responds to exposure / gain / frame-rate / ROI controls
exactly like a camera backend, so every UI feature can be exercised without
hardware.  Frames are always flagged ``simulated=True`` and the UI labels them
clearly as non-measurement data.
"""
from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .base import BaseBackend, CameraError, CameraSource, make_info

DEMO_PERIOD_S = 24.0
DEMO_WIDTH_SWELL = 0.25
DEMO_HEIGHT_SWELL = 0.18
DEMO_BASE_HALF_W = 0.14   # fraction of width  -> base width 0.28 W
DEMO_BASE_HALF_H = 0.14   # fraction of height -> base height 0.28 H


def demo_source() -> CameraSource:
    return CameraSource(
        backend="demo", device_id="synthetic-swell", label="合成演示 · 溶胀样品（非实测）",
        vendor="SIMULATION", model="合成溶胀样品", serial="DEMO-0000",
        detail="合成演示 · 非实测数据", kind="demo", simulated=True,
    )


class DemoBackend(BaseBackend):
    key = "demo"
    label = "合成演示"

    def __init__(self) -> None:
        super().__init__()
        self.state: Dict[str, Any] = {}
        self._frame_id = 0
        self._t0 = 0.0
        self._next_t = 0.0
        self._size = (0, 0)
        self._cache: Dict[str, Any] = {}
        self._rng = np.random.default_rng(20261230)

    # -- lifecycle --------------------------------------------------------- #
    def open(self, source: CameraSource) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
        self.state = {
            "ExposureTime": 8000.0, "Gain": 0.0, "AcquisitionFrameRate": 30.0,
            "AcquisitionFrameRateMode": 1, "Width": 1280, "Height": 1024,
            "OffsetX": 0, "OffsetY": 0, "DeviceLinkThroughputLimit": 300_000_000,
            "PayloadSize": 1280 * 1024, "TriggerMode": 0,
            "PixelFormat": 17301505, "PixelFormat_str": "Mono8 (合成)",
        }
        self.info = make_info(source, vendor="SIMULATION", model="合成溶胀样品", serial="DEMO-0000",
                              note="合成演示数据，非实测")
        return self.info, self.read_state(), self.read_caps()

    def close(self) -> None:
        self.streaming = False

    def stream_on(self) -> None:
        if not self.streaming:
            self.streaming = True
            self._frame_id = 0
            self._t0 = time.monotonic()
            self._next_t = self._t0

    def stream_off(self) -> None:
        self.streaming = False

    def _target_fps(self) -> float:
        if int(self.state.get("AcquisitionFrameRateMode", 0)) == 1:
            return float(min(120.0, max(1.0, float(self.state.get("AcquisitionFrameRate", 30.0)))))
        return 60.0

    def get_frame(self, timeout_ms: int = 100):
        if not self.streaming:
            return None
        fps = self._target_fps()
        period = 1.0 / fps
        now = time.monotonic()
        wait = self._next_t - now
        if wait > 0:
            time.sleep(min(wait, max(0.002, timeout_ms / 1000.0)))
            if time.monotonic() < self._next_t - 0.0005:
                return None
        now = time.monotonic()
        self._next_t = max(self._next_t + period, now - 0.5 * period)
        if self._next_t < now:
            self._next_t = now + period
        gray = self._render(now - self._t0)
        self._frame_id += 1
        h, w = gray.shape
        return gray, self._frame_id, time.time_ns(), int(w), int(h)

    # -- rendering --------------------------------------------------------- #
    def _prepare(self, w: int, h: int) -> None:
        x = np.arange(w, dtype=np.float32) + 0.5
        y = np.arange(h, dtype=np.float32) + 0.5
        # soft vignette (1.0 centre, -7 % corners)
        nx = (x / w - 0.5) * 2.0
        ny = (y / h - 0.5) * 2.0
        vign = (1.0 - 0.075 * (nx[None, :] ** 2 + ny[:, None] ** 2) ** 1.2).astype(np.float32)
        # fixed "gel" texture: a few soft gaussian inclusions, values roughly [-1, 1]
        rng = np.random.default_rng(424242)
        tex = np.zeros((h, w), dtype=np.float32)
        n_spots = 14
        for _ in range(n_spots):
            cx = rng.uniform(0.0, 1.0) * w
            cy = rng.uniform(0.0, 1.0) * h
            sx = rng.uniform(0.015, 0.05) * w
            sy = rng.uniform(0.02, 0.07) * h
            amp = rng.uniform(-0.9, 0.9)
            tex += amp * np.exp(-0.5 * (((x[None, :] - cx) / sx) ** 2 + ((y[:, None] - cy) / sy) ** 2))
        tex = np.clip(tex / 2.2, -1.0, 1.0)
        self._cache = {"w": w, "h": h, "x": x, "y": y, "vign": vign, "tex": tex}
        self._size = (w, h)

    def _render(self, t: float) -> np.ndarray:
        w = int(self.state.get("Width", 1280))
        h = int(self.state.get("Height", 1024))
        if self._size != (w, h):
            self._prepare(w, h)
        c = self._cache
        phase = 0.5 - 0.5 * math.cos(2.0 * math.pi * t / DEMO_PERIOD_S)
        sw = 1.0 + DEMO_WIDTH_SWELL * phase
        sh = 1.0 + DEMO_HEIGHT_SWELL * phase
        cx = w * 0.5
        cy = h * 0.5
        hw = DEMO_BASE_HALF_W * w * sw
        hh = DEMO_BASE_HALF_H * h * sh
        blur_x = max(0.9, w / 950.0)
        blur_y = max(0.9, h / 760.0)
        x, y = c["x"], c["y"]
        # Outer soft edge plus a small bright refractive rim just outside the gel.
        sx = 1.0 / (1.0 + np.exp(np.clip(-(x - (cx - hw)) / blur_x, -30, 30)))
        sx2 = 1.0 / (1.0 + np.exp(np.clip(-((cx + hw) - x) / blur_x, -30, 30)))
        sy = 1.0 / (1.0 + np.exp(np.clip(-(y - (cy - hh)) / blur_y, -30, 30)))
        sy2 = 1.0 / (1.0 + np.exp(np.clip(-((cy + hh) - y) / blur_y, -30, 30)))
        inside = (sx * sx2)[None, :] * (sy * sy2)[:, None]
        # rounded corners: modulate with a superellipse-ish radial mask
        r = np.sqrt(((x[None, :] - cx) / hw) ** 2 + ((y[:, None] - cy) / hh) ** 2)
        corner = 1.0 - 0.16 * np.clip((r - 0.72) / 0.4, 0.0, 1.0) ** 2
        expo = float(self.state.get("ExposureTime", 8000.0))
        gain = float(self.state.get("Gain", 0.0))
        factor = math.sqrt(max(1e-6, expo) / 8000.0) * (10.0 ** (gain / 20.0))
        factor = min(2.6, max(0.14, factor))
        bg = min(238.0, 205.0 * factor)
        dark = min(110.0, max(8.0, 28.0 * (0.5 + 0.5 * factor)))
        gel = dark + 26.0 * c["tex"] * (0.7 + 0.3 * factor)
        img = (bg * c["vign"]) * (1.0 - inside * corner) + (gel * (1.0 - 0.04 * (r ** 2))) * inside * corner
        img += self._rng.normal(0.0, 1.7, (h, w)).astype(np.float32)
        return np.clip(img, 0, 255).astype(np.uint8)

    # -- parameters -------------------------------------------------------- #
    def read_state(self) -> Dict[str, Any]:
        return dict(self.state)

    def read_caps(self) -> Dict[str, Any]:
        return {
            "exposure_us": [8.0, 1_000_000.0, 0.0],
            "gain_db": [0.0, 16.0, 0.0],
            "width": [64, 1280, 8],
            "height": [64, 1024, 4],
            "fps": [1.0, 120.0, 0.0],
            "throughput": [35_000_000, 400_000_000, 1_000_000],
            "fps_mode": True,
        }

    def set_params(self, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        errors: List[str] = []
        ranges = {"ExposureTime": (8.0, 1_000_000.0), "Gain": (0.0, 16.0), "AcquisitionFrameRate": (1.0, 120.0),
                  "DeviceLinkThroughputLimit": (35_000_000.0, 400_000_000.0)}
        for name, value in params.items():
            if name == "TriggerMode":
                self.state[name] = int(value)
            elif name == "AcquisitionFrameRateMode":
                self.state[name] = 1 if int(value) else 0
            elif name in ranges:
                try:
                    v = float(value)
                except Exception:
                    errors.append(f"{name}: 无效值")
                    continue
                lo, hi = ranges[name]
                v = min(hi, max(lo, v))
                if name == "DeviceLinkThroughputLimit":
                    v = float(round(v / 1_000_000.0) * 1_000_000)
                else:
                    self.state[name] = v
                if name == "DeviceLinkThroughputLimit":
                    self.state[name] = int(v)
            else:
                errors.append(f"不支持的参数 {name}")
        return self.read_state(), errors

    def set_roi(self, width: int, height: int) -> Dict[str, Any]:
        w = min(1280, max(64, int(round(int(width) / 8.0)) * 8))
        h = min(1024, max(64, int(round(int(height) / 4.0)) * 4))
        self.state["Width"] = w
        self.state["Height"] = h
        self.state["PayloadSize"] = w * h
        return self.read_state()
