# -*- coding: utf-8 -*-
"""Measurement core for in-situ swelling observation (pure NumPy).

The measurement is a "virtual micrometer": the user positions a rectangular
strip across a sample; the mean gray-value profile along the strip is
differentiated, and the two dominant edge gradients (sub-pixel parabolic fit)
are tracked.  Width is the distance between those edges.

No Qt imports here so the algorithm can be unit-tested headlessly.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional, Tuple

import numpy as np

AXIS_H = "h"   # horizontal rail: profile along x, measures left/right width
AXIS_V = "v"   # vertical rail: profile along y, measures top/bottom height


@dataclass
class EdgeResult:
    ok: bool = False
    left: float = float("nan")
    right: float = float("nan")
    width: float = float("nan")
    strength_l: float = 0.0
    strength_r: float = 0.0
    profile: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.float32))
    grad: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.float32))
    message: str = ""


@dataclass
class Rail:
    """Measurement strip in image pixel coordinates.

    Horizontal rail: ``a1``/``a2`` are x coordinates of the two edges,
    ``center`` is the strip's y centre, ``band`` is its height in pixels.
    Vertical rail: ``a1``/``a2`` are y coordinates, ``center`` is x, ``band``
    is the width of the strip.
    """

    axis: str = AXIS_H
    a1: float = 0.0
    a2: float = 1.0
    center: float = 0.0
    band: float = 80.0
    search: float = 18.0
    smooth: float = 1.5
    polarity: str = "dark"     # "dark": sample darker than background
    min_strength: float = 1.0
    enabled: bool = True
    track: bool = True          # continuously re-centre the search windows on the edges

    @property
    def p1(self) -> Tuple[float, float]:
        return (self.a1, self.center) if self.axis == AXIS_H else (self.center, self.a1)

    @property
    def p2(self) -> Tuple[float, float]:
        return (self.a2, self.center) if self.axis == AXIS_H else (self.center, self.a2)

    @property
    def centerline(self) -> float:
        return 0.5 * (self.a1 + self.a2)

    def bounds(self, width: int, height: int) -> Tuple[float, float, float, float]:
        """Return (a_min, a_max, c_min, c_max)."""
        if self.axis == AXIS_H:
            return 0.0, max(1.0, width - 1.0), 0.0, max(1.0, height - 1.0)
        return 0.0, max(1.0, height - 1.0), 0.0, max(1.0, width - 1.0)

    def clamp(self, width: int, height: int) -> "Rail":
        a_min, a_max, c_min, c_max = self.bounds(width, height)
        lo, hi = sorted((float(self.a1), float(self.a2)))
        lo = min(max(lo, a_min), a_max)
        hi = min(max(hi, a_min), a_max)
        if hi - lo < 2.0:
            hi = min(a_max, lo + 2.0)
            lo = max(a_min, hi - 2.0)
        self.a1, self.a2 = lo, hi
        self.center = min(max(float(self.center), c_min), c_max)
        band_max = (c_max - c_min) + 1.0
        self.band = float(min(max(2.0, self.band), band_max))
        self.search = float(min(max(2.0, self.search), 200.0))
        self.smooth = float(min(max(0.0, self.smooth), 10.0))
        return self

    def band_slice(self, width: int, height: int) -> Tuple[slice, slice]:
        if self.axis == AXIS_H:
            lo = int(round(self.center - self.band / 2.0))
            hi = int(round(self.center + self.band / 2.0))
            lo = max(0, min(lo, height - 1))
            hi = max(lo + 1, min(hi, height))
            return slice(lo, hi), slice(0, width)
        lo = int(round(self.center - self.band / 2.0))
        hi = int(round(self.center + self.band / 2.0))
        lo = max(0, min(lo, width - 1))
        hi = max(lo + 1, min(hi, width))
        return slice(0, height), slice(lo, hi)


def make_rail(axis: str, width: int, height: int, band: float = 80.0,
              a1_frac: float = 0.36, a2_frac: float = 0.64, center_frac: float = 0.5) -> Rail:
    rail = Rail(axis=axis, band=band)
    a_extent = width - 1.0 if axis == AXIS_H else height - 1.0
    c_extent = height - 1.0 if axis == AXIS_H else width - 1.0
    rail.a1 = a1_frac * a_extent
    rail.a2 = a2_frac * a_extent
    rail.center = center_frac * c_extent
    rail.band = min(band, c_extent + 1.0)
    return rail.clamp(width, height)


def _smooth_profile(profile: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0.05 or profile.size < 3:
        return profile.astype(np.float32, copy=True)
    radius = int(math.ceil(3.0 * sigma))
    x = np.arange(-radius, radius + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (x / sigma) ** 2)
    kernel /= kernel.sum()
    padded = np.pad(profile.astype(np.float32), (radius, radius), mode="edge")
    return np.convolve(padded, kernel, mode="valid").astype(np.float32)


def _peak_subpixel(score: np.ndarray, lo: int, hi: int) -> Tuple[float, int, float]:
    """Find maximum of ``score[lo:hi+1]`` and refine with a parabola."""
    lo = max(0, int(lo))
    hi = min(score.size - 1, int(hi))
    if hi < lo:
        return float("nan"), lo, 0.0
    k = lo + int(np.argmax(score[lo:hi + 1]))
    peak = float(score[k])
    delta = 0.0
    if 0 < k < score.size - 1:
        y0, y1, y2 = float(score[k - 1]), float(score[k]), float(score[k + 1])
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > 1e-12:
            delta = 0.5 * (y0 - y2) / denom
            if delta > 0.5:
                delta = 0.5
            elif delta < -0.5:
                delta = -0.5
    return float(k) + delta, k, peak


def detect_edges(gray: np.ndarray, rail: Rail) -> EdgeResult:
    """Locate the two sample edges inside the rail's search windows."""
    if gray is None or gray.ndim != 2 or gray.size == 0:
        return EdgeResult(message="无图像数据")
    if not rail.enabled:
        return EdgeResult(message="测量尺已关闭")
    h, w = gray.shape[:2]
    rs, cs = rail.band_slice(w, h)
    region = gray[rs, cs]
    if region.size == 0:
        return EdgeResult(message="测量带超出画面")
    # Mean profile across the strip (kept in float32 for sub-pixel precision).
    if rail.axis == AXIS_H:
        raw = region.astype(np.float32).mean(axis=0)
        center_ref = w - 1.0
    else:
        raw = region.astype(np.float32).mean(axis=1)
        center_ref = h - 1.0
    n = raw.size
    prof = _smooth_profile(raw, rail.smooth)
    grad = np.gradient(prof).astype(np.float32)
    res = EdgeResult(profile=prof, grad=grad)

    c1, c2 = sorted((float(rail.a1), float(rail.a2)))
    c1 = min(max(c1, 0.0), center_ref)
    c2 = min(max(c2, 0.0), center_ref)
    if c2 - c1 < 2.0:
        res.message = "测量尺过短"
        return res
    s = max(2.0, float(rail.search))
    gap = c2 - c1
    # Leave at least 2 px between the two search windows so they cannot
    # converge on the same edge.
    s_eff = min(s, max(2.0, gap - 2.5))
    l_lo = int(math.floor(c1 - s_eff))
    l_hi = int(math.ceil(min(c1 + s_eff, c2 - 2.0)))
    r_lo = int(math.ceil(max(c2 - s_eff, c1 + 2.0)))
    r_hi = int(math.ceil(c2 + s_eff))
    l_lo, l_hi = max(0, l_lo), min(n - 1, l_hi)
    r_lo, r_hi = max(0, r_lo), min(n - 1, r_hi)
    if l_hi < l_lo or r_hi < r_lo:
        res.message = "搜索范围超出画面"
        return res

    sign = -1.0 if rail.polarity == "dark" else 1.0
    # Left edge: dark sample -> strong falling gradient (negative); bright -> rising.
    score_l = sign * grad
    # Right edge: dark sample -> strong rising gradient (positive); bright -> falling.
    score_r = -sign * grad
    left, kl, pl = _peak_subpixel(score_l, l_lo, l_hi)
    right, kr, pr = _peak_subpixel(score_r, r_lo, r_hi)
    res.left, res.right = left, right
    res.strength_l = abs(float(grad[kl]))
    res.strength_r = abs(float(grad[kr]))
    res.width = right - left
    if not (math.isfinite(left) and math.isfinite(right)) or left >= right - 1.0:
        res.message = "未找到有效边缘"
        return res
    if min(res.strength_l, res.strength_r) < rail.min_strength:
        res.message = "边缘对比度不足"
        return res
    res.ok = True
    res.message = "锁定"
    return res


def follow_edges(rail: Rail, res: EdgeResult, alpha: float = 0.2) -> bool:
    """Self-tracking virtual micrometer.

    After a valid detection, ease the rail's nominal edge positions toward the
    measured edges.  This keeps both search windows centred on the moving
    boundaries during large swelling / shrinking runs, so the measurement does
    not drop out when the specimen grows beyond the original search radius.
    Reported widths always come from ``res`` (the actual frame), never from
    the eased rail positions.
    """
    if not (rail.enabled and rail.track and res.ok):
        return False
    if not (math.isfinite(res.left) and math.isfinite(res.right)):
        return False
    alpha = min(1.0, max(0.02, float(alpha)))
    rail.a1 = (1.0 - alpha) * rail.a1 + alpha * res.left
    rail.a2 = (1.0 - alpha) * rail.a2 + alpha * res.right
    return True


def rail_from_config(cfg: Optional[dict], width: int, height: int) -> Rail:
    """Build a rail for a frame size from the persisted UI configuration."""
    cfg = dict(cfg or {})
    rail = make_rail(
        cfg.get("axis", AXIS_H) if cfg.get("axis") in (AXIS_H, AXIS_V) else AXIS_H,
        width, height,
        band=float(cfg.get("band", 80.0)),
        a1_frac=float(cfg.get("a1_frac", 0.36)),
        a2_frac=float(cfg.get("a2_frac", 0.64)),
        center_frac=float(cfg.get("center_frac", 0.5)),
    )
    rail.polarity = "bright" if cfg.get("polarity") == "bright" else "dark"
    rail.search = float(cfg.get("search", 24.0))
    rail.smooth = float(cfg.get("smooth", 1.5))
    rail.min_strength = float(cfg.get("min_strength", 1.0))
    rail.enabled = bool(cfg.get("enabled", True))
    rail.track = bool(cfg.get("track", True))
    return rail.clamp(width, height)


def rail_to_config(rail: Rail, width: int, height: int, prev_cfg: Optional[dict] = None) -> dict:
    """Serialise a rail as proportions so it survives ROI / resolution changes."""
    cfg = dict(prev_cfg or {})
    a_ext = max(1.0, float((width - 1.0) if rail.axis == AXIS_H else (height - 1.0)))
    c_ext = max(1.0, float((height - 1.0) if rail.axis == AXIS_H else (width - 1.0)))
    cfg.update({
        "axis": rail.axis, "polarity": rail.polarity, "band": float(rail.band),
        "search": float(rail.search), "smooth": float(rail.smooth),
        "min_strength": float(rail.min_strength), "enabled": bool(rail.enabled),
        "track": bool(rail.track),
        "a1_frac": min(1.0, max(0.0, float(rail.a1) / a_ext)),
        "a2_frac": min(1.0, max(0.0, float(rail.a2) / a_ext)),
        "center_frac": min(1.0, max(0.0, float(rail.center) / c_ext)),
    })
    return cfg


def rail_extent(rail: Rail, axis_len: int) -> Tuple[float, float]:
    """Search window bounds (clamped) for the two edge handles."""
    c1, c2 = sorted((rail.a1, rail.a2))
    s = max(2.0, rail.search)
    s_eff = min(s, max(2.0, (c2 - c1) - 2.5))
    hi = max(0, axis_len - 1)
    return (max(0.0, c1 - s_eff), min(hi, c1 + s_eff)), (max(0.0, c2 - s_eff), min(hi, c2 + s_eff))
