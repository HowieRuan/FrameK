# -*- coding: utf-8 -*-
"""Live image canvas with the interactive virtual-micrometer overlay.

Responsibilities
----------------
* Paint the current (optionally display-enhanced) frame, aspect-fit or zoomed.
* Draw the measurement rail: band, search windows, detected edges, handles and
  the width read-out chip.
* Let the operator drag the two edge handles, move the strip, resize the band,
  or arm "redraw" mode and sketch a new rail directly on the image.
* Show truthful state labels: no signal / connecting / paused / simulated.

The widget never touches camera hardware; the workbench feeds it frames and
measurement results.
"""
from __future__ import annotations

import math
from typing import Optional, Tuple

import numpy as np
from PySide6.QtCore import (QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer,
                            Signal)
from PySide6.QtGui import (QBrush, QColor, QCursor, QFont, QFontMetricsF,
                           QImage, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QWidget)

from .. import theme
from ..analysis import AXIS_H, EdgeResult, Rail
from ..cameras.base import FramePacket
from ..widgets import logo_pixmap

PAD = 14


def _col(hex_rgb: str, alpha: int = 255) -> QColor:
    c = QColor(hex_rgb)
    c.setAlpha(int(max(0, min(255, alpha))))
    return c


class ViewToolBar(QFrame):
    """Floating glass strip over the bottom of the image."""

    def __init__(self, parent: "ImageView") -> None:
        super().__init__(parent)
        self.setObjectName("ViewBar")
        self.view = parent
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(1)
        self.btn_enhance = self._btn("增强", "低照度显示增强（仅影响显示，测量与存档始终使用原始灰度）", checkable=True)
        self.btn_overlay = self._btn("叠加", "显示 / 隐藏测量轨叠加层", checkable=True)
        lay.addWidget(self.btn_enhance)
        lay.addWidget(self.btn_overlay)
        sep = QFrame()
        sep.setObjectName("VLine")
        sep.setFixedSize(1, 18)
        lay.addSpacing(3)
        lay.addWidget(sep)
        lay.addSpacing(3)
        self.btn_fit = self._btn("适应", "适应窗口（双击画面亦可）")
        self.btn_out = self._btn("−", "缩小")
        self.zoom_lbl = QLabel("100%")
        self.zoom_lbl.setObjectName("Mono")
        self.zoom_lbl.setAlignment(Qt.AlignCenter)
        self.zoom_lbl.setFixedWidth(46)
        self.btn_in = self._btn("+", "放大")
        lay.addWidget(self.btn_fit)
        lay.addWidget(self.btn_out)
        lay.addWidget(self.zoom_lbl)
        lay.addWidget(self.btn_in)
        self.adjustSize()

    def _btn(self, text: str, tip: str, checkable: bool = False) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("IconBtn")
        b.setCheckable(checkable)
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)
        b.setFixedHeight(26)
        b.setToolTip(tip)
        return b


class ImageView(QWidget):
    railEdited = Signal(str)          # "handles" | "move" | "band" | "draw"
    drawModeChanged = Signal(bool)
    enhanceToggled = Signal(bool)
    overlayToggled = Signal(bool)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ImageView")
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(360, 240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAttribute(Qt.WA_OpaquePaintEvent, False)

        # -- content state
        self._qimage: Optional[QImage] = None
        self._pkt: Optional[FramePacket] = None
        self._rail: Optional[Rail] = None
        self._res: Optional[EdgeResult] = None
        self._swelling_pct: Optional[float] = None
        self._source_tag: str = ""
        self._simulated: bool = False
        self._enhance: bool = True
        self._overlay: bool = True
        self._px_per_mm: float = 0.0
        self._placeholder = ("未连接输入设备", "在左侧选择输入源并点击「连接」，或选择合成演示体验完整流程", "idle")
        self._spinner_t = 0.0

        # -- view transform
        self._fit_mode: bool = True
        self._scale: float = 1.0
        self._pan: QPointF = QPointF(0.0, 0.0)

        # -- interaction state
        self._drag: Optional[str] = None
        self._drag_last_widget: QPointF = QPointF()
        self._drag_last_img: Tuple[float, float] = (0.0, 0.0)
        self._band_edge0: float = 0.0
        self._draw_armed: bool = False
        self._draw_p0: Optional[Tuple[float, float]] = None
        self._draw_p1: Optional[Tuple[float, float]] = None
        self._hover: str = ""

        # -- floating toolbar
        self.toolbar = ViewToolBar(self)
        self.toolbar.btn_enhance.setChecked(self._enhance)
        self.toolbar.btn_overlay.setChecked(self._overlay)
        self.toolbar.btn_enhance.toggled.connect(self.set_enhance)
        self.toolbar.btn_overlay.toggled.connect(self._on_overlay_toggle)
        self.toolbar.btn_fit.clicked.connect(self.reset_view)
        self.toolbar.btn_out.clicked.connect(lambda: self._zoom_step(1.0 / 1.25))
        self.toolbar.btn_in.clicked.connect(lambda: self._zoom_step(1.25))
        self._update_zoom_label()

        self._spin_timer = QTimer(self)
        self._spin_timer.setInterval(40)
        self._spin_timer.timeout.connect(self._tick_spinner)

    # ------------------------------------------------------------------ #
    # Public content API
    # ------------------------------------------------------------------ #
    def set_frame(self, pkt: FramePacket, qimage: QImage) -> None:
        old_size = self._pkt.gray.shape[:2] if self._pkt is not None else None
        new_size = pkt.gray.shape[:2]
        self._pkt = pkt
        self._qimage = qimage
        self._simulated = bool(pkt.simulated)
        if not self._fit_mode and old_size is not None and old_size != new_size:
            self._fit_mode = True
            self._pan = QPointF(0.0, 0.0)
            self._update_zoom_label()
        if self._placeholder[2] == "loading":
            self._stop_spinner()
        self.update()

    def set_measurement(self, rail: Optional[Rail], res: Optional[EdgeResult],
                        swelling_pct: Optional[float] = None) -> None:
        self._rail = rail
        self._res = res
        self._swelling_pct = swelling_pct
        self.update()

    def set_source_tag(self, text: str, simulated: bool = False) -> None:
        self._source_tag = text
        self._simulated = bool(simulated)
        self.update()

    def set_px_per_mm(self, value: float) -> None:
        try:
            self._px_per_mm = max(0.0, float(value))
        except Exception:
            self._px_per_mm = 0.0
        self.update()

    def set_enhance(self, on: bool) -> None:
        on = bool(on)
        if self.toolbar.btn_enhance.isChecked() != on:
            self.toolbar.btn_enhance.blockSignals(True)
            self.toolbar.btn_enhance.setChecked(on)
            self.toolbar.btn_enhance.blockSignals(False)
        if on != self._enhance:
            self._enhance = on
            self.enhanceToggled.emit(on)
            self.update()

    def enhance_enabled(self) -> bool:
        return self._enhance

    def overlay_enabled(self) -> bool:
        return self._overlay

    def _on_overlay_toggle(self, checked: bool) -> None:
        self._overlay = bool(checked)
        self.overlayToggled.emit(self._overlay)
        self.update()

    def set_overlay(self, on: bool) -> None:
        on = bool(on)
        if self.toolbar.btn_overlay.isChecked() != on:
            self.toolbar.btn_overlay.blockSignals(True)
            self.toolbar.btn_overlay.setChecked(on)
            self.toolbar.btn_overlay.blockSignals(False)
        self._overlay = on
        self.update()

    def set_draw_armed(self, armed: bool) -> None:
        armed = bool(armed)
        if armed == self._draw_armed:
            return
        self._draw_armed = armed
        if not armed:
            self._draw_p0 = None
            self._draw_p1 = None
        self.setCursor(Qt.CrossCursor if armed else Qt.ArrowCursor)
        self.drawModeChanged.emit(armed)
        self.update()

    def is_draw_armed(self) -> bool:
        return self._draw_armed

    def clear_frame(self, title: str, sub: str = "", mode: str = "idle") -> None:
        """Show a placeholder (no signal / paused / connecting)."""
        self._pkt = None
        self._qimage = None
        self._res = None
        self._placeholder = (title, sub, mode)
        if mode == "loading":
            self._spin_timer.start()
        else:
            self._stop_spinner()
        self._update_zoom_label()
        self.update()

    def placeholder_mode(self) -> str:
        return self._placeholder[2]

    def _start_spinner(self) -> None:
        self._placeholder = (self._placeholder[0], self._placeholder[1], "loading")
        self._spin_timer.start()

    def _stop_spinner(self) -> None:
        self._spin_timer.stop()
        title, sub, mode = self._placeholder
        if mode == "loading":
            self._placeholder = (title, sub, "idle")

    def _tick_spinner(self) -> None:
        self._spinner_t += 0.14
        self.update()

    # ------------------------------------------------------------------ #
    # Transform helpers
    # ------------------------------------------------------------------ #
    def _img_size(self) -> Tuple[int, int]:
        if self._pkt is not None:
            h, w = self._pkt.gray.shape[:2]
            return int(w), int(h)
        return 0, 0

    def _fit_scale(self) -> float:
        iw, ih = self._img_size()
        if iw <= 0 or ih <= 0:
            return 1.0
        W = max(60, self.width() - 2 * PAD)
        H = max(60, self.height() - 2 * PAD - 18)
        return max(0.02, min(W / float(iw), H / float(ih)))

    def _scale_now(self) -> float:
        return self._fit_scale() if self._fit_mode else float(self._scale)

    def _origin(self, scale: float) -> Tuple[float, float]:
        iw, ih = self._img_size()
        ox = (self.width() - iw * scale) * 0.5 + (0.0 if self._fit_mode else self._pan.x())
        oy = (self.height() - ih * scale) * 0.5 + (0.0 if self._fit_mode else self._pan.y())
        return ox, oy

    def _to_widget(self, ix: float, iy: float) -> Tuple[float, float]:
        s = self._scale_now()
        ox, oy = self._origin(s)
        return ox + (ix + 0.5) * s, oy + (iy + 0.5) * s

    def _to_image(self, wx: float, wy: float) -> Tuple[float, float]:
        s = self._scale_now()
        ox, oy = self._origin(s)
        return (wx - ox) / s - 0.5, (wy - oy) / s - 0.5

    def _clamp_pan(self) -> None:
        iw, ih = self._img_size()
        if self._fit_mode or iw <= 0:
            return
        s = self._scale
        mx = max(40.0, (iw * s - self.width()) * 0.5 + 60.0)
        my = max(40.0, (ih * s - self.height()) * 0.5 + 60.0)
        self._pan = QPointF(min(mx, max(-mx, self._pan.x())), min(my, max(-my, self._pan.y())))

    def reset_view(self) -> None:
        self._fit_mode = True
        self._pan = QPointF(0.0, 0.0)
        self._update_zoom_label()
        self.update()

    def _zoom_step(self, factor: float) -> None:
        self._zoom_at(QPointF(self.width() * 0.5, self.height() * 0.5), factor)

    def _zoom_at(self, anchor: QPointF, factor: float) -> None:
        iw, ih = self._img_size()
        if iw <= 0:
            return
        fit = self._fit_scale()
        cur = self._scale_now()
        new = min(max(fit * 0.5, 32.0), max(fit * 0.5, cur * factor))
        if abs(new - cur) < 1e-6:
            return
        ix, iy = self._to_image(anchor.x(), anchor.y())
        self._fit_mode = False
        self._scale = new
        ox0 = (self.width() - iw * new) * 0.5
        oy0 = (self.height() - ih * new) * 0.5
        px = anchor.x() - ox0 - (ix + 0.5) * new
        py = anchor.y() - oy0 - (iy + 0.5) * new
        self._pan = QPointF(px, py)
        self._clamp_pan()
        self._update_zoom_label()
        self.update()

    def _update_zoom_label(self) -> None:
        if not self._qimage or self._pkt is None:
            self.toolbar.zoom_lbl.setText("—")
            return
        s = self._scale_now()
        pct = int(round(s * 90.0))  # approximate: fit fills ~90 % -> show fit % as 100
        if self._fit_mode:
            self.toolbar.zoom_lbl.setText("适应")
        else:
            self.toolbar.zoom_lbl.setText(f"{int(round(s * 100))}%")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._fit_mode:
            self._pan = QPointF(0.0, 0.0)
        else:
            self._clamp_pan()
        self.toolbar.adjustSize()
        self.toolbar.move((self.width() - self.toolbar.width()) // 2,
                          max(4, self.height() - self.toolbar.height() - 12))
        self._update_zoom_label()

    # ------------------------------------------------------------------ #
    # Painting
    # ------------------------------------------------------------------ #
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        W, H = self.width(), self.height()
        # canvas background
        g = QLinearGradient(0, 0, 0, H)
        g.setColorAt(0.0, QColor("#05090D"))
        g.setColorAt(1.0, QColor("#070C12"))
        p.fillRect(self.rect(), QBrush(g))

        if self._qimage is None or self._pkt is None:
            self._paint_placeholder(p, W, H)
            p.end()
            return

        iw, ih = self._img_size()
        s = self._scale_now()
        ox, oy = self._origin(s)
        target = QRectF(ox, oy, iw * s, ih * s)
        p.setRenderHint(QPainter.SmoothPixmapTransform, s < 1.0)
        p.drawImage(target, self._qimage)
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)

        # thin frame around the image
        p.setPen(QPen(_col(theme.ACCENT, 46), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawRect(target.adjusted(-0.5, -0.5, 0.5, 0.5))

        if self._overlay:
            self._paint_rail(p, W, H, iw, ih, s, ox, oy)
        self._paint_hud(p, W, H, iw, ih, s, ox, oy)
        if self._draw_armed:
            self._paint_draw_hint(p, W, H)
        p.end()

    def _paint_placeholder(self, p: QPainter, W: int, H: int) -> None:
        title, sub, mode = self._placeholder
        # faint instrument grid
        p.setPen(QPen(_col("#16283A", 70), 1.0))
        step = 36
        x = (W % step) // 2
        while x < W:
            p.drawLine(x, 0, x, H)
            x += step
        y = (H % step) // 2
        while y < H:
            p.drawLine(0, y, W, y)
            y += step
        cx, cy = W * 0.5, H * 0.5 - 26
        glow = QRadialGradient(QPointF(cx, cy), 240)
        glow.setColorAt(0.0, _col(theme.ACCENT, 22))
        glow.setColorAt(1.0, _col(theme.ACCENT, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(glow))
        p.drawEllipse(QPointF(cx, cy), 240, 200)

        # mark
        pm = logo_pixmap(76)
        if mode == "loading":
            p.save()
            p.translate(cx, cy - 6)
            p.rotate((self._spinner_t * 57.2958) % 360.0)
            p.setOpacity(0.95)
            p.drawPixmap(-38, -38, pm)
            p.restore()
        else:
            p.setOpacity(0.92)
            p.drawPixmap(int(cx - 38), int(cy - 44), pm)
            p.setOpacity(1.0)

        p.setPen(QColor(theme.TEXT if mode != "loading" else theme.TEXT_2))
        p.setFont(theme.font(18, QFont.DemiBold))
        r = QRectF(24, cy + 48, W - 48, 30)
        p.drawText(r, Qt.AlignHCenter | Qt.AlignVCenter, title)
        if sub:
            p.setPen(QColor(theme.TEXT_3))
            p.setFont(theme.font(12))
            r2 = QRectF(max(40, W * 0.5 - 290), cy + 82, min(W - 80, 580), 46)
            p.drawText(r2, Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, sub)

        if mode == "loading":
            # animated dots under title
            dots = int(self._spinner_t * 2.2) % 4
            p.setPen(QColor(theme.ACCENT_HI))
            p.setFont(theme.font(14, QFont.DemiBold))
            p.drawText(QRectF(0, cy + 76, W, 20), Qt.AlignHCenter, "·" * (dots + 1))

    # -- rail overlay ---------------------------------------------------- #
    def _paint_rail(self, p: QPainter, W: int, H: int, iw: int, ih: int, s: float, ox: float, oy: float) -> None:
        rail = self._rail
        if rail is None:
            return
        res = self._res
        horiz = rail.axis == AXIS_H
        enabled = bool(rail.enabled)
        a_col = theme.ACCENT if enabled else "#7A8FA3"
        a_col_l = theme.AMBER

        # ----- geometry in widget pixels
        def wpt(ix: float, iy: float) -> Tuple[float, float]:
            return ox + (ix + 0.5) * s, oy + (iy + 0.5) * s

        c_lo = rail.center - rail.band * 0.5
        c_hi = rail.center + rail.band * 0.5
        if horiz:
            x0, y0 = wpt(-0.5, c_lo - 0.5)
            x1, y1 = wpt(iw - 0.5, c_hi - 0.5)
        else:
            x0, y0 = wpt(c_lo - 0.5, -0.5)
            x1, y1 = wpt(c_hi - 0.5, ih - 0.5)
        strip = QRectF(QPointF(x0, y0), QPointF(x1, y1)).normalized()
        # clip to image rect
        img_rect = QRectF(ox, oy, iw * s, ih * s)
        p.save()
        p.setClipRect(img_rect.adjusted(-14, -14, 14, 14))

        # band fill + border
        p.setPen(QPen(_col(a_col, 110), 1.0, Qt.DashLine))
        p.setBrush(_col(a_col, 22 if enabled else 14))
        p.drawRect(strip)

        # centre dashed line
        pen = QPen(_col(a_col, 80), 1.0, Qt.DashDotLine)
        p.setPen(pen)
        if horiz:
            cy = oy + (rail.center + 0.5) * s
            p.drawLine(QPointF(img_rect.left(), cy), QPointF(img_rect.right(), cy))
        else:
            cx = ox + (rail.center + 0.5) * s
            p.drawLine(QPointF(cx, img_rect.top()), QPointF(cx, img_rect.bottom()))

        # search windows (only when automatic edge capture is enabled)
        if enabled and rail.detect and rail.search > 0:
            a1, a2 = sorted((rail.a1, rail.a2))
            ext = (iw - 1.0) if horiz else (ih - 1.0)
            s_eff = min(float(rail.search), max(2.0, (a2 - a1) - 2.5))
            for c in (a1, a2):
                lo = max(0.0, c - s_eff)
                hi = min(ext, c + s_eff)
                if horiz:
                    r0 = wpt(lo - 0.5, c_lo - 0.5)
                    r1 = wpt(hi + 0.5, c_hi - 0.5)
                else:
                    r0 = wpt(c_lo - 0.5, lo - 0.5)
                    r1 = wpt(c_hi - 0.5, hi + 0.5)
                rect = QRectF(QPointF(*r0), QPointF(*r1)).normalized()
                p.setPen(QPen(_col(a_col_l, 135), 1.0, Qt.DashLine))
                p.setBrush(_col(a_col_l, 26))
                p.drawRect(rect)

        # detected edges
        if res is not None and res.ok and enabled and math.isfinite(res.left) and math.isfinite(res.right):
            pen_e = QPen(QColor("#FFD166"), max(1.4, min(2.2, s * 1.2)))
            pen_e.setCapStyle(Qt.RoundCap)
            for edge in (res.left, res.right):
                if horiz:
                    a = wpt(edge, c_lo - 0.5)
                    b = wpt(edge, c_hi - 0.5)
                    p.setPen(pen_e)
                    p.drawLine(QPointF(a[0], a[1] - 7), QPointF(b[0], b[1] + 7))
                    p.setPen(QPen(QColor("#FFD166"), 1.2))
                    p.drawLine(QPointF(a[0] - 4, a[1] - 7), QPointF(a[0] + 4, a[1] - 7))
                    p.drawLine(QPointF(b[0] - 4, b[1] + 7), QPointF(b[0] + 4, b[1] + 7))
                else:
                    a = wpt(c_lo - 0.5, edge)
                    b = wpt(c_hi - 0.5, edge)
                    p.setPen(pen_e)
                    p.drawLine(QPointF(a[0] - 7, a[1]), QPointF(b[0] + 7, b[1]))
                    p.setPen(QPen(QColor("#FFD166"), 1.2))
                    p.drawLine(QPointF(a[0] - 7, a[1] - 4), QPointF(a[0] - 7, a[1] + 4))
                    p.drawLine(QPointF(b[0] + 7, b[1] - 4), QPointF(b[0] + 7, b[1] + 4))

        # width chip
        if enabled and res is not None and res.ok and math.isfinite(res.width):
            txt = f"{res.width:.2f} px"
            if self._swelling_pct is not None and math.isfinite(self._swelling_pct):
                txt += f"   {self._swelling_pct:+.2f}%"
            f = theme.num_font(12, QFont.DemiBold, 0.2)
            fm = QFontMetricsF(f)
            tw = fm.horizontalAdvance(txt)
            ch_w, ch_h = tw + 22, fm.height() + 10
            if horiz:
                mid_x = (wpt(res.left, rail.center)[0] + wpt(res.right, rail.center)[0]) * 0.5
                ch_y = strip.top() - ch_h - 10
                if ch_y < img_rect.top() + 4:
                    ch_y = strip.bottom() + 10
            else:
                mid_x = strip.center().x() + 14
                ch_y = (wpt(rail.center, res.left)[1] + wpt(rail.center, res.right)[1]) * 0.5 - ch_h * 0.5
            ch_x = min(max(img_rect.left() + 6, mid_x - ch_w * 0.5), max(img_rect.left() + 6, img_rect.right() - ch_w - 6))
            ch = QRectF(ch_x, ch_y, ch_w, ch_h)
            p.setPen(QPen(_col(theme.ACCENT, 130), 1.0))
            p.setBrush(QColor(5, 11, 16, 225))
            p.drawRoundedRect(ch, 7, 7)
            p.setFont(f)
            p.setPen(QColor(theme.ACCENT_HI))
            p.drawText(ch, Qt.AlignCenter, txt)
        elif enabled:
            msg = (res.message if res is not None and res.message else "等待测量")
            f = theme.font(11, QFont.DemiBold)
            fm = QFontMetricsF(f)
            cw, chh = fm.horizontalAdvance(msg) + 20, fm.height() + 9
            if horiz:
                mid_x = (wpt(rail.a1, rail.center)[0] + wpt(rail.a2, rail.center)[0]) * 0.5
                cy_pos = strip.top() - chh - 10
                if cy_pos < img_rect.top() + 4:
                    cy_pos = strip.bottom() + 10
            else:
                mid_x = strip.center().x() + 14
                cy_pos = (wpt(rail.center, rail.a1)[1] + wpt(rail.center, rail.a2)[1]) * 0.5 - chh * 0.5
            ch = QRectF(min(max(img_rect.left() + 6, mid_x - cw * 0.5), max(img_rect.left() + 6, img_rect.right() - cw - 6)), cy_pos, cw, chh)
            p.setPen(QPen(_col(theme.AMBER, 120), 1.0))
            p.setBrush(QColor(12, 10, 5, 220))
            p.drawRoundedRect(ch, 7, 7)
            p.setFont(f)
            p.setPen(QColor(theme.AMBER))
            p.drawText(ch, Qt.AlignCenter, msg)
        elif not enabled:
            f = theme.font(11, QFont.DemiBold)
            fm = QFontMetricsF(f)
            msg = "测量轨已关闭"
            cw, chh = fm.horizontalAdvance(msg) + 20, fm.height() + 9
            ch = QRectF(strip.center().x() - cw * 0.5, strip.center().y() - chh * 0.5, cw, chh)
            p.setPen(QPen(_col("#7A8FA3", 130), 1.0))
            p.setBrush(QColor(8, 13, 19, 220))
            p.drawRoundedRect(ch, 7, 7)
            p.setFont(f)
            p.setPen(QColor("#A8BED2"))
            p.drawText(ch, Qt.AlignCenter, msg)

        # handles (edge grips + centre grip)
        def grip(px: float, py: float, r: float, fill: str, border: str, active: bool = False) -> None:
            p.setPen(QPen(QColor(border), 2.2 if active else 1.8))
            p.setBrush(QColor(fill))
            p.drawEllipse(QPointF(px, py), r, r)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(border))
            p.drawEllipse(QPointF(px, py), r * 0.34, r * 0.34)

        def railpt(a: float, c: float) -> Tuple[float, float]:
            # (a, center) for a horizontal rail, (center, a) for a vertical one.
            return wpt(a, c) if horiz else wpt(c, a)

        if self._overlay and not self._draw_armed:
            for key, a in (("a1", rail.a1), ("a2", rail.a2)):
                px, py = railpt(a, rail.center)
                if img_rect.adjusted(-30, -30, 30, 30).contains(QPointF(px, py)):
                    grip(px, py, 6.5 if self._hover == key or self._drag == key else 5.5,
                         "#0A1620", a_col if enabled else "#8AA0B5", active=self._drag == key)
            # centre move grip (small capsule with three bars)
            cx, cy = railpt(0.5 * (rail.a1 + rail.a2), rail.center)
            gw, gh = 26.0, 16.0
            gr = QRectF(cx - gw * 0.5, cy - gh * 0.5, gw, gh)
            p.setPen(QPen(_col(a_col, 170 if self._hover in ("move",) or self._drag == "move" else 100), 1.0))
            p.setBrush(QColor(8, 14, 20, 200))
            p.drawRoundedRect(gr, 8, 8)
            p.setPen(QPen(_col(a_col, 210), 1.4, Qt.SolidLine, Qt.RoundCap))
            if horiz:
                for k in (-1, 0, 1):
                    p.drawLine(QPointF(cx + k * 5, cy - 4), QPointF(cx + k * 5, cy + 4))
            else:
                for k in (-1, 0, 1):
                    p.drawLine(QPointF(cx - 4, cy + k * 5), QPointF(cx + 4, cy + k * 5))
        p.restore()

        # draw-mode preview
        if self._draw_p0 is not None and self._draw_p1 is not None:
            self._paint_draw_preview(p, W, H, rail, img_rect)

    def _paint_draw_preview(self, p: QPainter, W: int, H: int, rail: Rail, img_rect: QRectF) -> None:
        horiz = rail.axis == AXIS_H
        a0 = self._draw_p0[0 if horiz else 1]
        a1 = self._draw_p1[0 if horiz else 1]
        c = self._draw_p0[1 if horiz else 0]
        lo, hi = sorted((a0, a1))
        band = rail.band
        x0, y0 = self._to_widget(lo if horiz else c - band * 0.5, c - band * 0.5 if horiz else lo)
        x1, y1 = self._to_widget(hi if horiz else c + band * 0.5, c + band * 0.5 if horiz else hi)
        rect = QRectF(QPointF(x0, y0), QPointF(x1, y1)).normalized()
        p.setPen(QPen(QColor(theme.ACCENT_HI), 1.4, Qt.DashLine))
        p.setBrush(_col(theme.ACCENT, 34))
        p.drawRect(rect)
        p.setPen(QPen(QColor("#FFD166"), 2.0, Qt.SolidLine, Qt.RoundCap))
        if horiz:
            p.drawLine(QPointF(x0, (y0 + y1) * 0.5), QPointF(x1, (y0 + y1) * 0.5))
        else:
            p.drawLine(QPointF((x0 + x1) * 0.5, y0), QPointF((x0 + x1) * 0.5, y1))
        txt = f"{abs(hi - lo):.1f} px"
        f = theme.num_font(12, QFont.DemiBold)
        fm = QFontMetricsF(f)
        cw, ch = fm.horizontalAdvance(txt) + 18, fm.height() + 8
        cx = min(max(rect.left(), img_rect.left() + 4), img_rect.right() - cw - 4)
        cy = rect.top() - ch - 8
        if cy < img_rect.top() + 4:
            cy = rect.bottom() + 8
        chip = QRectF(cx, cy, cw, ch)
        p.setPen(QPen(_col(theme.ACCENT, 130), 1.0))
        p.setBrush(QColor(5, 11, 16, 230))
        p.drawRoundedRect(chip, 7, 7)
        p.setFont(f)
        p.setPen(QColor(theme.ACCENT_HI))
        p.drawText(chip, Qt.AlignCenter, txt)

    def _paint_draw_hint(self, p: QPainter, W: int, H: int) -> None:
        txt = "在画面中拖动以重画测量轨（Esc 取消）"
        f = theme.font(12, QFont.DemiBold)
        fm = QFontMetricsF(f)
        cw, ch = fm.horizontalAdvance(txt) + 26, fm.height() + 14
        r = QRectF((W - cw) * 0.5, 14, cw, ch)
        p.setPen(QPen(_col(theme.ACCENT, 150), 1.0))
        p.setBrush(QColor(6, 16, 22, 235))
        p.drawRoundedRect(r, 9, 9)
        p.setFont(f)
        p.setPen(QColor(theme.ACCENT_HI))
        p.drawText(r, Qt.AlignCenter, txt)

    def _paint_hud(self, p: QPainter, W: int, H: int, iw: int, ih: int, s: float, ox: float, oy: float) -> None:
        # top-left source tag
        if self._source_tag:
            sim = self._simulated
            f = theme.font(11, QFont.DemiBold, spacing=0.6)
            fm = QFontMetricsF(f)
            tw = fm.horizontalAdvance(self._source_tag)
            r = QRectF(12, 12, tw + 34, 24)
            p.setPen(QPen(_col(theme.AMBER if sim else theme.ACCENT, 150), 1.0))
            p.setBrush(QColor(5, 11, 16, 215))
            p.drawRoundedRect(r, 7, 7)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(theme.AMBER if sim else "#FF5D6C"))
            p.drawEllipse(QPointF(r.left() + 13, r.center().y()), 3.4, 3.4)
            p.setFont(f)
            p.setPen(QColor(theme.AMBER if sim else theme.TEXT))
            p.drawText(r.adjusted(24, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft, self._source_tag)

        # top-right zoom / resolution chip
        f2 = theme.font(11, QFont.DemiBold)
        fm2 = QFontMetricsF(f2)
        zoom_txt = "适应窗口" if self._fit_mode else f"{int(round(s * 100))}%"
        txt = f"{iw}×{ih}  ·  {zoom_txt}"
        r2 = QRectF(W - fm2.horizontalAdvance(txt) - 34, 12, fm2.horizontalAdvance(txt) + 22, 24)
        p.setPen(QPen(_col("#2A4158", 210), 1.0))
        p.setBrush(QColor(5, 11, 16, 200))
        p.drawRoundedRect(r2, 7, 7)
        p.setFont(f2)
        p.setPen(QColor(theme.TEXT_2))
        p.drawText(r2, Qt.AlignCenter, txt)

        # bottom-left mode note
        note = "显示增强 · 仅影响观看" if self._enhance else "原始灰度显示"
        f3 = theme.font(10)
        fm3 = QFontMetricsF(f3)
        r3 = QRectF(12, H - 30, fm3.horizontalAdvance(note) + 18, 20)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(5, 11, 16, 150))
        p.drawRoundedRect(r3, 6, 6)
        p.setFont(f3)
        p.setPen(QColor(theme.TEXT_3))
        p.drawText(r3, Qt.AlignCenter, note)

        # bottom-right scale bar
        if self._px_per_mm > 0:
            px_per_mm = self._px_per_mm
            target_px = 96.0
            mm = target_px / max(1e-9, s * px_per_mm)
            exp = math.floor(math.log10(max(1e-9, mm)))
            base = mm / (10 ** exp)
            nice = 1.0 if base < 1.5 else (2.0 if base < 3.5 else (5.0 if base < 7.5 else 10.0))
            mm_n = nice * (10 ** exp)
            bar_px = mm_n * px_per_mm * s
            x1 = W - 16
            x0 = x1 - bar_px
            y0 = H - 30
            p.setPen(QPen(QColor(theme.TEXT), 2.0, Qt.SolidLine, Qt.SquareCap))
            p.drawLine(QPointF(x0, y0), QPointF(x1, y0))
            p.drawLine(QPointF(x0, y0 - 4), QPointF(x0, y0 + 4))
            p.drawLine(QPointF(x1, y0 - 4), QPointF(x1, y0 + 4))
            lbl = f"{mm_n:g} mm"
            p.setFont(theme.num_font(11, QFont.DemiBold))
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(x0 - 30, y0 - 22, bar_px + 60, 16), Qt.AlignCenter, lbl)
            # move note chip up if it would collide with the scale bar
        elif self._enhance is False:
            pass

    # ------------------------------------------------------------------ #
    # Hit testing / mouse interaction
    # ------------------------------------------------------------------ #
    def _hit_test(self, wx: float, wy: float) -> str:
        rail = self._rail
        if rail is None or self._pkt is None or not self._overlay or self._draw_armed:
            return ""
        horiz = rail.axis == AXIS_H
        iw, ih = self._img_size()
        s = self._scale_now()
        ox, oy = self._origin(s)
        img_rect = QRectF(ox, oy, iw * s, ih * s)
        if not img_rect.adjusted(-10, -10, 10, 10).contains(QPointF(wx, wy)):
            return ""
        # handles
        for key, a in (("a1", rail.a1), ("a2", rail.a2)):
            # Horizontal rail: edge handles sit along x at the strip's y centre.
            # Vertical rail: edge handles sit along y at the strip's x centre.
            hx, hy = self._to_widget(a, rail.center) if horiz else self._to_widget(rail.center, a)
            if (hx - wx) ** 2 + (hy - wy) ** 2 <= 11.0 ** 2:
                return key
        # strip
        c_lo = rail.center - rail.band * 0.5
        c_hi = rail.center + rail.band * 0.5
        if horiz:
            sx0, sy0 = self._to_widget(-0.5, c_lo - 0.5)
            sx1, sy1 = self._to_widget(iw - 0.5, c_hi - 0.5)
        else:
            sx0, sy0 = self._to_widget(c_lo - 0.5, -0.5)
            sx1, sy1 = self._to_widget(c_hi - 0.5, ih - 0.5)
        strip = QRectF(QPointF(sx0, sy0), QPointF(sx1, sy1)).normalized()
        if horiz:
            if strip.left() <= wx <= strip.right():
                if abs(wy - strip.top()) <= 5.0:
                    return "band_lo"
                if abs(wy - strip.bottom()) <= 5.0:
                    return "band_hi"
                if strip.top() <= wy <= strip.bottom():
                    if rail.enabled:
                        return "move"
        else:
            if strip.top() <= wy <= strip.bottom():
                if abs(wx - strip.left()) <= 5.0:
                    return "band_lo"
                if abs(wx - strip.right()) <= 5.0:
                    return "band_hi"
                if strip.left() <= wx <= strip.right():
                    if rail.enabled:
                        return "move"
        return ""

    def _cursor_for(self, hit: str):
        rail = self._rail
        if self._draw_armed:
            return Qt.CrossCursor
        if rail is None:
            return Qt.ArrowCursor
        horiz = rail.axis == AXIS_H
        if hit in ("a1", "a2"):
            return Qt.SizeHorCursor if horiz else Qt.SizeVerCursor
        if hit in ("band_lo", "band_hi"):
            return Qt.SizeVerCursor if horiz else Qt.SizeHorCursor
        if hit == "move":
            return Qt.OpenHandCursor
        return Qt.ArrowCursor

    def mousePressEvent(self, event) -> None:
        self.setFocus(Qt.MouseFocusReason)
        pos = event.position()
        if event.button() == Qt.MiddleButton:
            self._drag = "pan"
            self._drag_last_widget = QPointF(pos)
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        if event.button() != Qt.LeftButton or self._pkt is None:
            event.ignore()
            return
        if self._draw_armed:
            ix, iy = self._to_image(pos.x(), pos.y())
            iw, ih = self._img_size()
            ix = min(max(ix, 0.0), iw - 1.0)
            iy = min(max(iy, 0.0), ih - 1.0)
            self._draw_p0 = (ix, iy)
            self._draw_p1 = (ix, iy)
            self._drag = "draw"
            self.update()
            event.accept()
            return
        hit = self._hit_test(pos.x(), pos.y())
        if hit in ("a1", "a2", "move", "band_lo", "band_hi") and self._rail is not None:
            self._drag = hit
            self._drag_last_img = self._to_image(pos.x(), pos.y())
            rail = self._rail
            if hit == "move":
                self.setCursor(Qt.ClosedHandCursor)
            elif hit in ("band_lo", "band_hi"):
                self._band_edge0 = rail.center - rail.band * 0.5 if hit == "band_lo" else rail.center + rail.band * 0.5
            self.update()
            event.accept()
            return
        # pan (left drag on empty area)
        self._drag = "pan"
        self._drag_last_widget = QPointF(pos)
        self.setCursor(Qt.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if self._drag is None:
            hit = self._hit_test(pos.x(), pos.y())
            if hit != self._hover:
                self._hover = hit
                self.setCursor(self._cursor_for(hit))
                self.update()
            return
        rail = self._rail
        if self._drag == "pan":
            dx = pos.x() - self._drag_last_widget.x()
            dy = pos.y() - self._drag_last_widget.y()
            self._drag_last_widget = QPointF(pos)
            if self._pkt is not None:
                if self._fit_mode:
                    self._scale = self._fit_scale()
                    self._fit_mode = False
                    self._pan = QPointF(0.0, 0.0)
                self._pan = QPointF(self._pan.x() + dx, self._pan.y() + dy)
                self._clamp_pan()
                self._update_zoom_label()
                self.update()
            return
        if self._drag == "draw":
            ix, iy = self._to_image(pos.x(), pos.y())
            iw, ih = self._img_size()
            self._draw_p1 = (min(max(ix, 0.0), iw - 1.0), min(max(iy, 0.0), ih - 1.0))
            self.update()
            return
        if rail is None or self._pkt is None:
            return
        iw, ih = self._img_size()
        horiz = rail.axis == AXIS_H
        ix, iy = self._to_image(pos.x(), pos.y())
        along = ix if horiz else iy
        perp = iy if horiz else ix
        ext = (iw - 1.0) if horiz else (ih - 1.0)
        cext = (ih - 1.0) if horiz else (iw - 1.0)
        changed = False
        if self._drag in ("a1", "a2"):
            if self._drag == "a1":
                new = min(max(along, 0.0), max(0.0, rail.a2 - 4.0))
                if abs(new - rail.a1) > 1e-6:
                    rail.a1 = new
                    changed = True
            else:
                new = max(min(along, ext), min(ext, rail.a1 + 4.0))
                if abs(new - rail.a2) > 1e-6:
                    rail.a2 = new
                    changed = True
        elif self._drag == "move":
            # _drag_last_img is always (image x, image y).  For a horizontal rail
            # "along" the rail is x and the strip centre moves in y; for a vertical
            # rail it is the other way round (y along the edges, x = strip centre).
            if horiz:
                da = ix - self._drag_last_img[0]
                dc = iy - self._drag_last_img[1]
            else:
                da = iy - self._drag_last_img[1]
                dc = ix - self._drag_last_img[0]
            n1 = rail.a1 + da
            n2 = rail.a2 + da
            # keep both ends inside
            da_eff = da
            if n1 < 0.0:
                da_eff = -rail.a1
            elif n2 > ext:
                da_eff = ext - rail.a2
            rail.a1 += da_eff
            rail.a2 += da_eff
            rail.center = min(max(rail.center + dc, 0.0), cext)
            changed = True
            self._drag_last_img = (ix, iy)
        elif self._drag in ("band_lo", "band_hi"):
            lo = rail.center - rail.band * 0.5
            hi = rail.center + rail.band * 0.5
            if self._drag == "band_lo":
                lo = min(perp, hi - 6.0)
            else:
                hi = max(perp, lo + 6.0)
            lo = max(lo, -0.5)
            hi = min(hi, cext + 0.5)
            if hi - lo >= 6.0:
                rail.center = 0.5 * (lo + hi)
                rail.band = hi - lo
                changed = True
        if changed:
            rail.clamp(iw, ih)
            self.update()
            self.railEdited.emit("handles" if self._drag in ("a1", "a2") else ("move" if self._drag == "move" else "band"))

    def mouseReleaseEvent(self, event) -> None:
        drag, self._drag = self._drag, None
        if drag is None:
            return
        if drag == "draw":
            rail = self._rail
            if rail is not None and self._draw_p0 is not None and self._draw_p1 is not None:
                iw, ih = self._img_size()
                horiz = rail.axis == AXIS_H
                a0 = self._draw_p0[0 if horiz else 1]
                a1 = self._draw_p1[0 if horiz else 1]
                perp0 = self._draw_p0[1 if horiz else 0]
                perp1 = self._draw_p1[1 if horiz else 0]
                ext = (iw - 1.0) if horiz else (ih - 1.0)
                cext = (ih - 1.0) if horiz else (iw - 1.0)
                if abs(a1 - a0) >= 8.0:
                    rail.a1, rail.a2 = sorted((min(max(a0, 0.0), ext), min(max(a1, 0.0), ext)))
                    rail.center = min(max(0.5 * (perp0 + perp1), 0.0), cext)
                    rail.clamp(iw, ih)
                    self.railEdited.emit("draw")
            self._draw_p0 = None
            self._draw_p1 = None
            self._draw_armed = False
            self.setCursor(Qt.ArrowCursor)
            self.drawModeChanged.emit(False)
            self.update()
            return
        if drag in ("a1", "a2", "move", "band_lo", "band_hi") and self._rail is not None:
            self.railEdited.emit("final")
        hit = self._hit_test(event.position().x(), event.position().y())
        self._hover = hit
        self.setCursor(self._cursor_for(hit))
        self.update()

    def wheelEvent(self, event) -> None:
        if self._pkt is None:
            return
        dy = event.angleDelta().y()
        if dy == 0:
            return
        factor = 1.0016 ** dy
        self._zoom_at(event.position(), factor)
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._pkt is not None and not self._draw_armed:
            # double click inside strip should not reset zoom accidentally
            if self._hit_test(event.position().x(), event.position().y()) in ("", "move"):
                self.reset_view()
            event.accept()

    def leaveEvent(self, event) -> None:
        if self._drag is None and self._hover:
            self._hover = ""
            self.setCursor(Qt.CrossCursor if self._draw_armed else Qt.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            if self._draw_armed:
                self.set_draw_armed(False)
                event.accept()
                return
        if event.key() in (Qt.Key_Plus, Qt.Key_Equal) and self._pkt is not None:
            self._zoom_step(1.25)
            event.accept()
            return
        if event.key() == Qt.Key_Minus and self._pkt is not None:
            self._zoom_step(1.0 / 1.25)
            event.accept()
            return
        if event.key() == Qt.Key_0:
            self.reset_view()
            event.accept()
            return
        super().keyPressEvent(event)
