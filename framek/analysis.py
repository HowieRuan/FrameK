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
from dataclasses import dataclass, field, replace
from typing import Optional, Tuple

import numpy as np

AXIS_H = "h"   # horizontal rail: profile along x, measures left/right width
AXIS_V = "v"   # vertical rail: profile along y, measures top/bottom height

POLARITY_AUTO = "auto"
POLARITY_DARK = "dark"
POLARITY_BRIGHT = "bright"
POLARITIES = (POLARITY_AUTO, POLARITY_DARK, POLARITY_BRIGHT)

# Automatic edge-contrast threshold: robust noise scale of the gradient profile.
# sigma = 1.4826 * MAD (median absolute deviation); threshold = max(1.0, k * sigma).
# k = 4 keeps random noise peaks out while staying far below real edge gradients.
AUTO_THRESHOLD_K = 4.0
AUTO_THRESHOLD_FLOOR = 1.0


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
    threshold: float = 0.0          # gradient threshold that was applied on this frame
    polarity_used: str = ""         # "dark" / "bright" actually used for this frame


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
    polarity: str = POLARITY_DARK  # "dark" / "bright" / "auto" (pick the stronger valid pair)
    min_strength: float = 1.0      # manual gradient threshold (used when auto_threshold is False)
    enabled: bool = True
    track: bool = True          # continuously re-centre the search windows on the edges
    detect: bool = True         # True = find edges every frame; False = fixed caliper (ruler width is the result)
    auto_threshold: bool = True # True = noise-adaptive threshold; False = manual min_strength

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


def _robust_grad_sigma(grad: np.ndarray) -> float:
    """Robust noise scale of a 1-D gradient profile (1.4826 × MAD)."""
    if grad is None or grad.size == 0:
        return 0.0
    med = float(np.median(grad))
    mad = float(np.median(np.abs(grad - med)))
    return 1.4826 * mad


def auto_threshold_value(grad: np.ndarray) -> float:
    """Noise-adaptive gradient threshold: ``max(1.0, 4 × robust sigma)``.

    Based on the same idea as robust automatic threshold selection (RATS /
    ImageJ auto-threshold): estimate background noise from the median absolute
    deviation of the gradient profile instead of trusting a fixed grey-level
    limit.  Real edges are many sigma above this floor; noise peaks are not.
    """
    return float(max(AUTO_THRESHOLD_FLOOR, AUTO_THRESHOLD_K * _robust_grad_sigma(grad)))


def _search_bounds(rail: Rail, n: int, c1: float, c2: float) -> Tuple[int, int, int, int]:
    """Pixel index bounds of the left / right search windows around c1 / c2."""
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
    return l_lo, l_hi, r_lo, r_hi


def _choose_pair(modes, neg: np.ndarray, pos: np.ndarray, l_lo: int, l_hi: int,
                r_lo: int, r_hi: int, grad: np.ndarray, thr: float, min_width: float = 1.0):
    """Evaluate polarity candidates and return ``(mode, left, right, sl, sr, pair_ok)``.

    A pair is *valid* when both peaks exist, are ordered left→right with at
    least ``min_width`` px between them and both strengths reach ``thr``.
    Valid pairs always beat invalid ones; among valid pairs the larger minimum
    edge strength wins, so "auto" polarity simply compares the dark and bright
    hypotheses on equal terms.
    """
    best = None
    best_key = None
    for mode in modes:
        if mode == POLARITY_DARK:
            left, kl, _ = _peak_subpixel(neg, l_lo, l_hi)
            right, kr, _ = _peak_subpixel(pos, r_lo, r_hi)
        else:
            left, kl, _ = _peak_subpixel(pos, l_lo, l_hi)
            right, kr, _ = _peak_subpixel(neg, r_lo, r_hi)
        sl, sr = abs(float(grad[kl])), abs(float(grad[kr]))
        pair_ok = bool(math.isfinite(left) and math.isfinite(right) and right - left >= min_width)
        valid = bool(pair_ok and min(sl, sr) >= thr)
        key = (1 if valid else 0, min(sl, sr))
        if best_key is None or key > best_key:
            best_key = key
            best = (mode, left, right, sl, sr, pair_ok)
    return best


def _wanted_modes(polarity: str) -> Tuple[str, ...]:
    if polarity in (POLARITY_DARK, POLARITY_BRIGHT):
        return (polarity,)
    return (POLARITY_DARK, POLARITY_BRIGHT)


def profile_for_rail(gray: np.ndarray, rail: Rail, smooth: Optional[float] = None):
    """Return ``(profile, gradient, axis_length)`` for the rail's band, or ``(None, None, 0)``."""
    h, w = gray.shape[:2]
    rs, cs = rail.band_slice(w, h)
    region = gray[rs, cs]
    if region.size == 0:
        return None, None, 0
    if rail.axis == AXIS_H:
        raw = region.astype(np.float32).mean(axis=0)
    else:
        raw = region.astype(np.float32).mean(axis=1)
    sig = rail.smooth if smooth is None else smooth
    prof = _smooth_profile(raw, sig)
    grad = np.gradient(prof).astype(np.float32)
    return prof, grad, int(raw.size)


def detect_edges(gray: np.ndarray, rail: Rail) -> EdgeResult:
    """Locate the two sample edges inside the rail's search windows.

    Polarity
    --------
    * ``"dark"``  : sample darker than background -> left edge is a falling
      gradient, right edge is a rising gradient.
    * ``"bright"``: sample brighter than background -> left rising, right falling.
    * ``"auto"``  : both hypotheses are evaluated inside the same two search
      windows; the valid pair with the stronger weaker-edge wins.  The mode
      actually used is stored in ``EdgeResult.polarity_used``.

    Threshold
    ---------
    ``rail.auto_threshold`` uses :func:`auto_threshold_value` (noise-adaptive);
    otherwise ``rail.min_strength`` (user-defined) is applied.  The value in
    force for this frame is always reported in ``EdgeResult.threshold``.
    """
    if gray is None or gray.ndim != 2 or gray.size == 0:
        return EdgeResult(message="无图像数据")
    if not rail.enabled:
        return EdgeResult(message="测量轨已关闭")
    h, w = gray.shape[:2]
    rs, cs = rail.band_slice(w, h)
    region = gray[rs, cs]
    if region.size == 0:
        return EdgeResult(message="测量带超出画面")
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
    thr = auto_threshold_value(grad) if rail.auto_threshold else float(max(0.0, rail.min_strength))
    res.threshold = thr

    c1, c2 = sorted((float(rail.a1), float(rail.a2)))
    c1 = min(max(c1, 0.0), center_ref)
    c2 = min(max(c2, 0.0), center_ref)
    if c2 - c1 < 2.0:
        res.message = "测量尺过短"
        return res
    l_lo, l_hi, r_lo, r_hi = _search_bounds(rail, n, c1, c2)
    if l_hi < l_lo or r_hi < r_lo:
        res.message = "搜索范围超出画面"
        return res

    neg = -grad
    pos = grad
    best = _choose_pair(_wanted_modes(rail.polarity), neg, pos, l_lo, l_hi, r_lo, r_hi, grad, thr)
    if best is None:
        res.message = "未找到有效边缘"
        return res
    mode, left, right, sl, sr, pair_ok = best
    res.left, res.right, res.width = left, right, right - left
    res.strength_l, res.strength_r = sl, sr
    res.polarity_used = mode
    if not pair_ok or not (math.isfinite(left) and math.isfinite(right)) or left >= right - 1.0:
        res.message = "未找到有效边缘"
        return res
    if min(sl, sr) < thr:
        res.message = "边缘对比度不足"
        return res
    res.ok = True
    res.message = "锁定"
    return res


def snap_edges(gray: np.ndarray, rail: Rail) -> EdgeResult:
    """Auto-locate the sample's two edges along the whole measurement band.

    Unlike :func:`detect_edges`, which only searches ±search around the current
    handles, this scans the full axis for the strongest opposite-gradient pair
    (left edge + right edge) compatible with the rail's polarity mode.  It is
    used by the "自动寻边" button: give it a rough strip across the object and
    the handles jump onto the real boundaries.
    """
    if gray is None or gray.ndim != 2 or gray.size == 0:
        return EdgeResult(message="无图像数据")
    prof, grad, n = profile_for_rail(gray, rail)
    res = EdgeResult(profile=prof if prof is not None else np.empty(0, np.float32),
                     grad=grad if grad is not None else np.empty(0, np.float32))
    if prof is None or grad is None or n < 8:
        res.message = "测量带超出画面"
        return res
    thr = auto_threshold_value(grad) if rail.auto_threshold else float(max(0.0, rail.min_strength))
    res.threshold = thr
    margin = min(max(2, int(math.ceil(2.0 * max(0.0, rail.smooth))) + 1), max(1, n // 4))
    lo, hi = margin, n - 1 - margin
    if hi - lo < 3:
        res.message = "画面过窄，无法寻边"
        return res
    neg = -grad
    pos = grad
    best = _choose_pair(_wanted_modes(rail.polarity), neg, pos, lo, hi, lo, hi, grad, thr, min_width=3.0)
    if best is None:
        res.message = "未找到成对边界"
        return res
    mode, left, right, sl, sr, pair_ok = best
    res.left, res.right, res.width = left, right, right - left
    res.strength_l, res.strength_r = sl, sr
    res.polarity_used = mode
    if not pair_ok or not (math.isfinite(left) and math.isfinite(right)) or right - left < 3.0:
        res.message = "未找到成对边界"
        return res
    if min(sl, sr) < thr:
        res.message = "边缘对比度不足"
        return res
    res.ok = True
    res.message = "已寻边"
    return res


def reacquire_edges(gray: np.ndarray, rail: Rail, scale: float = 4.0) -> EdgeResult:
    """Try to recover lock after the edges jumped outside the normal search window.

    Runs detection with a temporarily widened search radius and only accepts
    the result when the new width is plausible (55 %–165 % of the current
    handle spacing), so an unrelated object or the frame border cannot silently
    hijack the measurement.
    """
    nominal_w = abs(float(rail.a2) - float(rail.a1))
    wide = replace(rail, search=min(200.0, max(2.0, float(rail.search) * float(max(1.0, scale)))))
    res = detect_edges(gray, wide)
    if not res.ok:
        return res
    if nominal_w > 2.0 and not (0.55 * nominal_w <= res.width <= 1.65 * nominal_w):
        return EdgeResult(message="自动重捕：宽度突变已忽略", profile=res.profile, grad=res.grad,
                          threshold=res.threshold, polarity_used=res.polarity_used)
    res.message = "自动重捕"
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
    pol = cfg.get("polarity")
    rail.polarity = pol if pol in POLARITIES else POLARITY_AUTO
    rail.search = float(cfg.get("search", 24.0))
    rail.smooth = float(cfg.get("smooth", 1.5))
    rail.min_strength = float(cfg.get("min_strength", 1.0))
    rail.enabled = bool(cfg.get("enabled", True))
    rail.track = bool(cfg.get("track", True))
    rail.detect = bool(cfg.get("detect", True))
    rail.auto_threshold = bool(cfg.get("auto_threshold", True))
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
        "track": bool(rail.track), "detect": bool(rail.detect),
        "auto_threshold": bool(rail.auto_threshold),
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
