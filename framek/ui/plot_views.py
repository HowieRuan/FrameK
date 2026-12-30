# -*- coding: utf-8 -*-
"""Custom-painted profile and histogram plots for the analysis strip."""
from __future__ import annotations

import math
from typing import Optional

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QLinearGradient,
                           QPainter, QPainterPath, QPen)
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import theme
from ..analysis import AXIS_H, EdgeResult, Rail, rail_extent


def _col(hex_rgb: str, alpha: int = 255) -> QColor:
    c = QColor(hex_rgb)
    c.setAlpha(int(max(0, min(255, alpha))))
    return c


class ProfileView(QWidget):
    """Mean gray-value profile along the rail, with the edge gradient overlay."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(122)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._rail: Optional[Rail] = None
        self._res: Optional[EdgeResult] = None
        self._n: int = 0

    def set_data(self, rail: Optional[Rail], res: Optional[EdgeResult]) -> None:
        self._rail = rail
        self._res = res
        if rail is not None and res is not None and res.profile.size:
            self._n = int(res.profile.size)
        self.update()

    def clear(self) -> None:
        self._rail = None
        self._res = None
        self._n = 0
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        W, H = self.width(), self.height()
        L, R, T, B = 8.0, 34.0, 22.0, 20.0
        pw, ph = max(10.0, W - L - R), max(10.0, H - T - B)
        res, rail = self._res, self._rail
        if res is None or rail is None or res.profile.size == 0:
            p.setPen(QColor(theme.TEXT_3))
            p.setFont(theme.font(12))
            p.drawText(self.rect(), Qt.AlignCenter, "等待测量轨数据…")
            p.end()
            return
        prof = res.profile.astype(np.float32, copy=False)
        grad = res.grad.astype(np.float32, copy=False) if res.grad.size == prof.size else None
        n = int(prof.size)
        plot = QRectF(L, T, pw, ph)

        pmin, pmax = float(np.min(prof)), float(np.max(prof))
        span = max(4.0, pmax - pmin)
        ylo = max(0.0, pmin - 0.10 * span)
        yhi = min(255.0, pmax + 0.10 * span)
        if yhi - ylo < 6.0:
            yhi = min(255.0, ylo + 6.0)
        if yhi - ylo < 1.0:
            ylo, yhi = 0.0, 255.0

        def xm(i: float) -> float:
            return L + (float(i) / max(1.0, n - 1.0)) * pw

        def ym(v: float) -> float:
            return T + (1.0 - (float(v) - ylo) / (yhi - ylo)) * ph

        # grid
        p.setPen(QPen(_col("#1B2E42", 150), 1.0))
        for k in range(1, 4):
            y = T + ph * k / 4.0
            p.drawLine(QPointF(L, y), QPointF(L + pw, y))
        # y range hints
        f_tiny = theme.num_font(10, QFont.Normal)
        p.setFont(f_tiny)
        p.setPen(QColor(theme.TEXT_3))
        p.drawText(QRectF(L + pw + 4, T - 7, R - 2, 14), Qt.AlignLeft | Qt.AlignVCenter, f"{pmax:.0f}")
        p.drawText(QRectF(L + pw + 4, T + ph - 7, R - 2, 14), Qt.AlignLeft | Qt.AlignVCenter, f"{pmin:.0f}")

        # x ticks
        step = 10
        for cand in (10, 20, 25, 50, 100, 200, 250, 500, 1000):
            if n / cand <= 7:
                step = cand
                break
            step = cand
        tick = 0
        p.setFont(theme.num_font(10, QFont.Normal))
        while tick <= n - 1:
            x = xm(tick)
            p.setPen(QPen(_col("#1B2E42", 110), 1.0, Qt.DotLine))
            p.drawLine(QPointF(x, T), QPointF(x, T + ph))
            p.setPen(QColor(theme.TEXT_3))
            label = f"{tick}"
            fmw = QFontMetricsF(theme.num_font(10)).horizontalAdvance(label)
            tx = min(max(L - 2, x - fmw * 0.5), L + pw - fmw + 2)
            p.drawText(QPointF(tx, H - 5), label)
            tick += step

        # search windows (only when automatic edge capture is enabled)
        if rail.enabled and rail.detect:
            (l0, l1), (r0, r1) = rail_extent(rail, n)
            for a, b in ((l0, l1), (r0, r1)):
                xa, xb = xm(a), xm(b)
                rect = QRectF(xa, T, max(1.0, xb - xa), ph)
                p.setPen(QPen(_col(theme.AMBER, 105), 1.0, Qt.DashLine))
                p.setBrush(_col(theme.AMBER, 24))
                p.drawRect(rect)

        # profile area + line
        path = QPainterPath()
        pts = []
        # decimate only when the widget is much narrower than the profile
        stride = max(1, int(n / max(120.0, pw * 2.0)))
        for i in range(0, n, stride):
            pts.append(QPointF(xm(i), ym(float(prof[i]))))
        if n > 1 and (n - 1) % stride != 0:
            pts.append(QPointF(xm(n - 1), ym(float(prof[n - 1]))))
        if not pts:
            pts = [QPointF(xm(0), ym(float(prof[0])))]
        area = QPainterPath()
        area.moveTo(xm(0), T + ph)
        for pt in pts:
            area.lineTo(pt)
        area.lineTo(pts[-1].x(), T + ph)
        area.closeSubpath()
        g = QLinearGradient(0, T, 0, T + ph)
        g.setColorAt(0.0, _col(theme.ACCENT, 86))
        g.setColorAt(1.0, _col(theme.ACCENT, 4))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawPath(area)

        line = QPainterPath()
        line.moveTo(pts[0])
        for pt in pts[1:]:
            line.lineTo(pt)
        pen = QPen(QColor("#6FE9D8"), 1.7)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(line)

        # gradient overlay (violet, own symmetric scale)
        if grad is not None:
            gmax = float(np.max(np.abs(grad)))
            if gmax > 1e-6:
                mid = T + ph * 0.5
                amp = ph * 0.34
                gp = QPainterPath()
                first = True
                for i in range(0, n, stride):
                    pt = QPointF(xm(i), mid - (float(grad[i]) / gmax) * amp)
                    if first:
                        gp.moveTo(pt)
                        first = False
                    else:
                        gp.lineTo(pt)
                if (n - 1) % stride != 0:
                    gp.lineTo(QPointF(xm(n - 1), mid - (float(grad[n - 1]) / gmax) * amp))
                p.setPen(QPen(_col(theme.VIOLET, 150), 1.05))
                p.setBrush(Qt.NoBrush)
                p.drawPath(gp)
                p.setPen(QPen(_col(theme.VIOLET, 60), 1.0, Qt.DotLine))
                p.drawLine(QPointF(L, mid), QPointF(L + pw, mid))
                # gradient threshold band (±threshold in the same symmetric scale)
                thr = float(getattr(res, "threshold", 0.0) or 0.0)
                if rail.enabled and rail.detect and thr > 0:
                    dy = min(amp, (thr / gmax) * amp)
                    p.setPen(QPen(_col(theme.AMBER, 120), 1.0, Qt.DashLine))
                    if mid - dy >= T:
                        p.drawLine(QPointF(L, mid - dy), QPointF(L + pw, mid - dy))
                    if mid + dy <= T + ph:
                        p.drawLine(QPointF(L, mid + dy), QPointF(L + pw, mid + dy))

        # edges
        f_edge = theme.num_font(10, QFont.DemiBold)
        fm = QFontMetricsF(f_edge)
        if res.ok and math.isfinite(res.left) and math.isfinite(res.right):
            for edge, name, align in ((res.left, "L", "left"), (res.right, "R", "right")):
                if not (-0.5 <= edge <= n - 0.5):
                    continue
                x = xm(min(max(edge, 0.0), n - 1.0))
                p.setPen(QPen(QColor("#FFD166"), 1.6))
                p.drawLine(QPointF(x, T), QPointF(x, T + ph))
                lbl = f"{name} {edge:.2f}"
                tw = fm.horizontalAdvance(lbl) + 10
                if align == "left":
                    tx = min(max(L, x - tw + 6), L + pw - tw)
                else:
                    tx = min(max(L, x - 6), L + pw - tw)
                chip = QRectF(tx, 2, tw, 16)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(30, 24, 8, 235))
                p.drawRoundedRect(chip, 5, 5)
                p.setFont(f_edge)
                p.setPen(QColor("#FFD166"))
                p.drawText(chip, Qt.AlignCenter, lbl)
            # width bracket label centred at top (only when no collision with edge labels at extremes)
            wtxt = f"Δ {res.width:.2f} px"
            tw = fm.horizontalAdvance(wtxt) + 12
            cx = 0.5 * (xm(max(0.0, min(n - 1.0, res.left))) + xm(max(0.0, min(n - 1.0, res.right))))
            chip = QRectF(min(max(L, cx - tw * 0.5), L + pw - tw), 2, tw, 16)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(8, 30, 30, 220))
            p.drawRoundedRect(chip, 5, 5)
            p.setFont(f_edge)
            p.setPen(QColor(theme.ACCENT_HI))
            p.drawText(chip, Qt.AlignCenter, wtxt)
        else:
            msg = res.message or "未锁定"
            tw = fm.horizontalAdvance(msg) + 14
            chip = QRectF(L, 2, tw, 16)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(16, 20, 28, 220))
            p.drawRoundedRect(chip, 5, 5)
            p.setFont(f_edge)
            p.setPen(QColor(theme.AMBER))
            p.drawText(chip, Qt.AlignCenter, msg)
        p.end()


class HistogramView(QWidget):
    """256-bin gray histogram with the display-enhancement black/white points."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(122)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._hist: Optional[np.ndarray] = None
        self._lo = 0
        self._hi = 255
        self._enhance = True
        self._mean = 0.0

    def set_data(self, hist: np.ndarray, lo: int, hi: int, enhance: bool, mean: float) -> None:
        self._hist = hist
        self._lo, self._hi = int(lo), int(hi)
        self._enhance = bool(enhance)
        self._mean = float(mean)
        self.update()

    def clear(self) -> None:
        self._hist = None
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        W, H = self.width(), self.height()
        L, R, T, B = 6.0, 8.0, 22.0, 44.0
        pw, ph = max(10.0, W - L - R), max(10.0, H - T - B)
        if self._hist is None:
            p.setPen(QColor(theme.TEXT_3))
            p.setFont(theme.font(12))
            p.drawText(self.rect(), Qt.AlignCenter, "等待直方图…")
            p.end()
            return
        hist = self._hist.astype(np.float32)
        # robust scale: ignore extreme spikes of pure black / pure white
        inner = hist[1:255] if hist.size == 256 else hist
        ref = float(np.percentile(inner[inner > 0], 92)) if np.any(inner > 0) else float(hist.max())
        ref = max(1.0, ref, float(hist.max()) * 0.08)
        base = T + ph
        bw = pw / 256.0
        for i in range(256):
            hgt = min(1.0, float(hist[i]) / ref) * ph
            if hgt <= 0.0:
                continue
            inside = (not self._enhance) or (self._lo <= i <= self._hi)
            if inside:
                col = QColor(theme.ACCENT) if self._enhance else QColor("#4C88A0")
                col.setAlpha(215 if self._enhance else 170)
            else:
                col = QColor("#22384D")
                col.setAlpha(180)
            p.fillRect(QRectF(L + i * bw, base - hgt, max(1.0, bw + 0.35), hgt), col)
        # baseline
        p.setPen(QPen(_col("#22384D", 200), 1.0))
        p.drawLine(QPointF(L, base), QPointF(L + pw, base))
        # ticks
        f = theme.num_font(10)
        p.setFont(f)
        for v in (0, 64, 128, 192, 255):
            x = L + (v / 255.0) * pw
            p.setPen(QPen(_col("#2A4056", 150), 1.0))
            p.drawLine(QPointF(x, base), QPointF(x, base + 3))
            txt = f"{v}"
            fmw = QFontMetricsF(f).horizontalAdvance(txt)
            p.setPen(QColor(theme.TEXT_3))
            p.drawText(QPointF(min(max(L, x - fmw / 2), L + pw - fmw), base + 15), txt)
        # black / white points
        if self._enhance and (self._lo > 0 or self._hi < 255):
            for v, label, align_right in ((self._lo, f"黑场 {self._lo}", False), (self._hi, f"白场 {self._hi}", True)):
                x = L + (v / 255.0) * pw
                p.setPen(QPen(_col(theme.AMBER, 220), 1.0, Qt.DashLine))
                p.drawLine(QPointF(x, T), QPointF(x, base))
                tw = QFontMetricsF(f).horizontalAdvance(label) + 8
                tx = x - tw if align_right else x
                tx = min(max(L, tx), L + pw - tw)
                chip = QRectF(tx, 2, tw, 16)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(30, 24, 8, 235))
                p.drawRoundedRect(chip, 5, 5)
                p.setPen(QColor(theme.AMBER))
                p.drawText(chip, Qt.AlignCenter, label)
        # footer stats
        p.setFont(theme.num_font(10))
        p.setPen(QColor(theme.TEXT_3))
        p.drawText(QRectF(L, H - 13, pw * 0.5, 13), Qt.AlignLeft | Qt.AlignVCenter, f"灰度均值 {self._mean:.1f}")
        p.drawText(QRectF(L + pw * 0.5, H - 13, pw * 0.5, 13), Qt.AlignRight | Qt.AlignVCenter,
                   "显示增强开" if self._enhance else "原始 0–255")
        p.end()
