# -*- coding: utf-8 -*-
"""Trend chart (pyqtgraph) shared by the live workbench and the records page.

One plot can either stream live (sliding time window, fixed-length buffers) or
display a loaded session (full range).  Colours follow the theme: teal curve,
violet event markers, muted dashed baseline.
"""
from __future__ import annotations

import os
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Sequence

os.environ.setdefault("PYQTGRAPH_QT_LIB", "PySide6")

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QLabel, QSizePolicy, QVBoxLayout, QWidget

from .. import theme

pg.setConfigOptions(antialias=True, background=theme.SURFACE, foreground=theme.TEXT_2, useOpenGL=False)

METRIC_LABELS = {"px": "宽度 (px)", "pct": "溶胀率 (%)", "mm": "宽度 (mm)"}
MAX_LIVE_POINTS = 40000


def _pen(hex_color: str, width: float = 1.0, alpha: int = 255, style=None):
    c = QColor(hex_color)
    c.setAlpha(alpha)
    pen = pg.mkPen(c, width=width)
    if style is not None:
        pen.setStyle(style)
    return pen


class TrendPlot(QWidget):
    def __init__(self, live: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.live = bool(live)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(150)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.plot = pg.PlotWidget(background=theme.SURFACE)
        self.plot.setMenuEnabled(False)
        self.plot.hideButtons()
        self.plot.setMouseEnabled(x=False, y=False)
        self.plot.setClipToView(True)
        try:
            self.plot.setAntialiasing(True)
        except Exception:
            pass
        pi = self.plot.getPlotItem()
        pi.hideButtons()
        pi.showGrid(x=True, y=True, alpha=0.10)
        pi.setContentsMargins(0, 2, 4, 0)
        for name in ("left", "bottom"):
            ax = pi.getAxis(name)
            ax.setPen(_pen("#243A50", 1.0))
            ax.setTextPen(QColor(theme.TEXT_3))
            try:
                ax.setStyle(tickFont=theme.num_font(10), tickLength=-4, tickTextOffset=5)
            except Exception:
                pass
        pi.getAxis("left").setWidth(44)
        for name in ("top", "right"):
            pi.getAxis(name).setPen(_pen("#16283A", 1.0, 120))
            pi.getAxis(name).setStyle(showValues=False, tickLength=0)
        try:
            pi.getViewBox().setDefaultPadding(0.02)
            pi.getViewBox().setBorder(None)
        except Exception:
            pass
        self.curve = pi.plot([], [], pen=_pen(theme.ACCENT_HI, 2.0), connect="finite")
        self.curve.setZValue(5)
        self.baseline = pg.InfiniteLine(angle=0, pen=_pen(theme.TEXT_2, 1.0, 150, Qt.DashLine),
                                        label="基线", labelOpts={"position": 0.12, "color": theme.TEXT_2,
                                                                  "fill": (12, 20, 29, 190), "movable": False})
        self.baseline.setZValue(2)
        self.baseline.hide()
        pi.addItem(self.baseline, ignoreBounds=True)
        lay.addWidget(self.plot)

        self.note = QLabel(self.plot)
        self.note.setAlignment(Qt.AlignCenter)
        self.note.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.note.setStyleSheet("background: transparent; color: #667F97; font-size: 12px;")
        self.note.hide()

        self._metric = "pct" if live else "px"
        self._window_s = 60.0 if live else 0.0
        self._base_px: Optional[float] = None
        self._px_per_mm: float = 0.0
        self._axis_suffix = "s"
        # live buffers
        self._t: Deque[float] = deque(maxlen=MAX_LIVE_POINTS)
        self._w: Deque[float] = deque(maxlen=MAX_LIVE_POINTS)
        self._sw: Deque[float] = deque(maxlen=MAX_LIVE_POINTS)
        self._mm: Deque[float] = deque(maxlen=MAX_LIVE_POINTS)
        # static buffers
        self._s: Optional[Dict[str, np.ndarray]] = None
        self._events: List[tuple] = []
        self._markers: List[Any] = []
        self._tmax = 0.0
        self._update_axis_label()
        self._refresh_note()
        self._apply_range((0.0, self._window_s if self._window_s > 0 else 10.0), None)

    # ------------------------------------------------------------------ #
    # Configuration
    # ------------------------------------------------------------------ #
    def set_metric(self, metric: str) -> None:
        if metric not in METRIC_LABELS:
            return
        self._metric = metric
        self._update_axis_label()
        self._update_baseline()
        self.refresh()

    def current_metric(self) -> str:
        # NB: must not be named ``metric`` — QWidget inherits QPaintDevice.metric().
        return self._metric

    def set_window(self, seconds: float) -> None:
        self._window_s = max(0.0, float(seconds))
        self.refresh()

    def set_baseline(self, base_px: Optional[float]) -> None:
        self._base_px = base_px
        self._update_baseline()
        self.refresh()

    def set_px_per_mm(self, px_per_mm: float) -> None:
        try:
            self._px_per_mm = max(0.0, float(px_per_mm))
        except Exception:
            self._px_per_mm = 0.0
        self._update_baseline()
        self.refresh()

    def set_axis_suffix(self, suffix: str = "s") -> None:
        self._axis_suffix = suffix or "s"
        self._update_axis_label()

    def _update_axis_label(self) -> None:
        try:
            self.plot.setLabel("bottom", f"时间 ({self._axis_suffix})", color=theme.TEXT_3,
                               **{"font-size": "10pt"})
            self.plot.setLabel("left", METRIC_LABELS[self._metric], color=theme.TEXT_3,
                               **{"font-size": "10pt"})
        except Exception:
            pass

    def _update_baseline(self) -> None:
        base = self._base_px
        if base is None or not np.isfinite(base) or base <= 0:
            self.baseline.hide()
            return
        m = self._metric
        if m == "px":
            self.baseline.setValue(float(base))
            self.baseline.label.setText(f"基线 {base:.1f} px")
            self.baseline.show()
        elif m == "pct":
            self.baseline.setValue(0.0)
            self.baseline.label.setText("基线 0 %")
            self.baseline.show()
        elif m == "mm":
            if self._px_per_mm > 0:
                self.baseline.setValue(float(base) / self._px_per_mm)
                self.baseline.label.setText(f"基线 {base / self._px_per_mm:.2f} mm")
                self.baseline.show()
            else:
                self.baseline.hide()
        else:
            self.baseline.hide()

    # ------------------------------------------------------------------ #
    # Live API
    # ------------------------------------------------------------------ #
    def reset(self, clear_events: bool = True) -> None:
        self._t.clear()
        self._w.clear()
        self._sw.clear()
        self._mm.clear()
        self._tmax = 0.0
        if clear_events:
            self._events = []
            self._rebuild_markers()
        self.refresh()

    def append(self, t: float, width: float, swelling_pct: float, width_mm: float) -> None:
        self._t.append(float(t))
        self._w.append(float(width))
        self._sw.append(float(swelling_pct))
        self._mm.append(float(width_mm))
        self._tmax = float(t)

    def add_event(self, t: float, label: str) -> None:
        self._events.append((float(t), str(label)))
        if len(self._events) > 24:
            self._events = self._events[-24:]
        self._rebuild_markers()

    def set_events(self, events: Sequence[tuple]) -> None:
        self._events = [(float(e[0]), str(e[1])) for e in events][-24:]
        self._rebuild_markers()

    # ------------------------------------------------------------------ #
    # Static API (records page)
    # ------------------------------------------------------------------ #
    def load_static(self, samples: Optional[Dict[str, np.ndarray]], events: Optional[Sequence[Dict[str, Any]]] = None,
                    events_key: str = "elapsed_s") -> None:
        self.live = False
        self._s = samples
        evs: List[tuple] = []
        for ev in (events or []):
            try:
                tt = float(ev.get(events_key, ev.get("elapsed_s", 0.0)))
                lab = str(ev.get("label") or ev.get("kind") or "事件")
                evs.append((tt, lab))
            except Exception:
                continue
        evs.sort(key=lambda x: x[0])
        self._events = evs[-24:]
        self._rebuild_markers()
        self.refresh()

    def _rebuild_markers(self) -> None:
        pi = self.plot.getPlotItem()
        for item in self._markers:
            try:
                pi.removeItem(item)
            except Exception:
                pass
        self._markers = []
        for k, (t, label) in enumerate(self._events[-14:]):
            line = pg.InfiniteLine(pos=t, angle=90, pen=_pen(theme.VIOLET, 1.0, 165, Qt.DashLine))
            line.setZValue(1)
            try:
                # Labels hang *below* the top edge, on two staggered rows so
                # closely spaced events stay readable inside the plot area.
                pos = 0.91 if k % 2 == 0 else 0.79
                line.label = pg.InfLineLabel(line, text=label[:10], position=pos,
                                             anchors=[(0.5, 0.0), (0.5, 0.0)],
                                             color="#C9B8FF", fill=(28, 22, 52, 215), movable=False)
            except Exception:
                pass
            pi.addItem(line)
            self._markers.append(line)

    # ------------------------------------------------------------------ #
    # Rendering
    # ------------------------------------------------------------------ #
    def _arrays(self, metric: str):
        if self.live:
            if not self._t:
                return np.empty(0), np.empty(0)
            t = np.fromiter(self._t, dtype=float, count=len(self._t))
            src = {"px": self._w, "pct": self._sw, "mm": self._mm}[metric]
            v = np.fromiter(src, dtype=float, count=len(src))
            return t, v
        if not self._s:
            return np.empty(0), np.empty(0)
        t = np.asarray(self._s.get("t", np.empty(0)), dtype=float)
        key = {"px": "width_px", "pct": "swelling_pct", "mm": "width_mm"}[metric]
        v = np.asarray(self._s.get(key, np.empty(0)), dtype=float)
        if v.size != t.size:
            return np.empty(0), np.empty(0)
        return t, v

    def _refresh_note(self, tmax: Optional[float] = None) -> None:
        msg = ""
        if self._metric == "pct" and self._base_px is None:
            msg = "尚未设置基线 · 设定后开始计算溶胀率并绘制曲线"
        elif self._metric == "mm" and self._px_per_mm <= 0:
            msg = "未标定 · 在「设置 → 像素标定」填写 px/mm 后显示毫米曲线"
        else:
            t, v = self._arrays(self._metric)
            if t.size == 0 or not np.any(np.isfinite(v)):
                msg = "等待有效测量数据…"
        if msg:
            self.note.setText(msg)
            self.note.show()
            self.note.raise_()
        else:
            self.note.hide()

    def refresh(self) -> None:
        metric = self._metric
        t, v = self._arrays(metric)
        if t.size == 0:
            self.curve.setData([], [])
            self._refresh_note()
            self._apply_range(0.0, None)
            return
        # Visible slice for the live window (keeps plotting cheap on long runs)
        if self.live and self._window_s > 0:
            tmax = float(t[-1]) if t.size else 0.0
            x0 = max(float(t[0]), tmax - self._window_s) if t.size else 0.0
            mask = t >= x0
            tv, vv = t[mask], v[mask]
        else:
            tv, vv = t, v
        # Decimate very long arrays for the plot
        if tv.size > 3600:
            idx = np.linspace(0, tv.size - 1, 3600).astype(int)
            tv, vv = tv[idx], vv[idx]
        finite = np.isfinite(vv)
        if tv.size:
            tv = tv.copy()
            vv = vv.copy()
            if not np.all(finite):
                vv[~finite] = np.nan
        self.curve.setData(tv, vv, connect="finite")
        self._refresh_note()
        if np.any(finite):
            yv = vv[finite]
            ymin, ymax = float(yv.min()), float(yv.max())
            if metric == "pct":
                ymin, ymax = min(ymin, 0.0), max(ymax, 0.0)
            self._apply_range(self._window_range(t[-1]), (ymin, ymax))
        else:
            self._apply_range(self._window_range(t[-1]), None)

    def _window_range(self, tmax: float):
        tmax = float(tmax)
        if self.live and self._window_s > 0:
            if tmax <= self._window_s:
                return -0.04 * max(10.0, tmax), max(10.0, tmax * 1.04)
            return tmax - self._window_s * 1.015, tmax + 0.02 * self._window_s
        t, _ = self._arrays(self._metric)
        if t.size == 0:
            return 0.0, 10.0
        t0, t1 = float(t[0]), float(t[-1])
        # A closing event (e.g. "停止记录") can lie a fraction of a second after
        # the last written row; keep event markers inside the static x-range.
        for ev_t, _lab in self._events:
            try:
                ev = float(ev_t)
            except Exception:
                continue
            if ev < t0:
                t0 = ev
            if ev > t1:
                t1 = ev
        if t1 - t0 < 1e-6:
            return t0 - 1.0, t1 + 1.0
        pad = 0.04 * (t1 - t0)
        return t0 - pad, t1 + pad

    def _apply_range(self, xr, yr) -> None:
        try:
            self.plot.setXRange(xr[0], xr[1], padding=0)
            if yr is None:
                self.plot.setYRange(0.0, 1.0, padding=0)
            else:
                ymin, ymax = yr
                span = ymax - ymin
                if span < 1e-6:
                    span = max(1.0, abs(ymax) * 0.05)
                pad = span * 0.12
                self.plot.setYRange(ymin - pad, ymax + pad, padding=0)
            self._place_marker_labels(xr)
        except Exception:
            pass

    def _place_marker_labels(self, xr) -> None:
        """Place event labels inside the plot: edge-aware and collision-free.

        Labels sit on up to three staggered rows just below the top edge.  A
        label that would overlap an already placed one on every row is hidden
        (its vertical marker line stays), so dense event bursts never turn
        into unreadable overprinted text.
        """
        try:
            x0, x1 = float(xr[0]), float(xr[1])
        except Exception:
            return
        span = x1 - x0
        if not (span > 0):
            return
        try:
            vb = self.plot.getViewBox()
            pw = max(80.0, float(vb.width()))
            ph = max(60.0, float(vb.height()))
        except Exception:
            pw, ph = 300.0, 200.0
        rows_y = (0.90, 0.79, 0.68)          # label row height, fraction from bottom
        row_right = [-1e9, -1e9, -1e9]
        items = []
        for line in self._markers:
            lbl = getattr(line, "label", None)
            if lbl is None:
                continue
            try:
                items.append((float(line.value()), lbl))
            except Exception:
                continue
        items.sort(key=lambda it: it[0])
        for t, lbl in items:
            try:
                frac = (t - x0) / span
                xp = max(0.0, min(1.0, frac)) * pw
                text = str(getattr(lbl, "format", "") or "")
                half = min(0.45 * pw, 5.8 * max(1, len(text)) + 10.0)
                if frac < 0.14:
                    ax, left, right = 0.0, xp, xp + 2.0 * half
                elif frac > 0.86:
                    ax, left, right = 1.0, xp - 2.0 * half, xp
                else:
                    ax, left, right = 0.5, xp - half, xp + half
                row = -1
                for r in range(len(rows_y)):
                    if left > row_right[r] + 6.0:
                        row = r
                        break
                if row < 0:
                    lbl.setVisible(False)
                    continue
                row_right[row] = right
                lbl.anchors = [(ax, 0.0), (ax, 0.0)]
                lbl.orthoPos = rows_y[row]
                lbl.setVisible(True)
                lbl.updatePosition()
            except Exception:
                continue

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.note.setGeometry(self.plot.geometry())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.note.setGeometry(self.plot.geometry())
