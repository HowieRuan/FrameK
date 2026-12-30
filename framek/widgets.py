# -*- coding: utf-8 -*-
"""Small, dependency-light widgets that define the FrameK look."""
from __future__ import annotations

import math
from typing import Iterable, List, Optional, Sequence, Tuple

from PySide6.QtCore import (QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer,
                            Signal)
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QFont, QIcon,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import (QAbstractSpinBox, QDoubleSpinBox, QFrame,
                               QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from qfluentwidgets import InfoBar, InfoBarPosition, Slider, SwitchButton

from . import theme


# --------------------------------------------------------------------------- #
# Brand mark & icon
# --------------------------------------------------------------------------- #
def logo_pixmap(size: int = 64) -> QPixmap:
    """Aperture + caliper mark: an iris split by a measuring line."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    s = float(size)
    # tile
    g = QLinearGradient(0, 0, s, s)
    g.setColorAt(0.0, QColor("#14303A"))
    g.setColorAt(1.0, QColor("#0A1620"))
    p.setPen(QPen(QColor("#23525A"), max(1.0, s / 34.0)))
    p.setBrush(QBrush(g))
    p.drawRoundedRect(QRectF(1, 1, s - 2, s - 2), s * 0.26, s * 0.26)
    # lens arcs (top / bottom halves)
    pen = QPen(QColor("#43DCC6"), max(1.6, s * 0.075))
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    r = QRectF(s * 0.28, s * 0.28, s * 0.44, s * 0.44)
    p.drawArc(r, 32 * 16, 116 * 16)
    p.drawArc(r, 212 * 16, 116 * 16)
    # caliper line with end stops
    pen = QPen(QColor("#B9F6EC"), max(1.4, s * 0.06))
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.drawLine(QPointF(s * 0.19, s * 0.5), QPointF(s * 0.81, s * 0.5))
    p.drawLine(QPointF(s * 0.19, s * 0.39), QPointF(s * 0.19, s * 0.61))
    p.drawLine(QPointF(s * 0.81, s * 0.39), QPointF(s * 0.81, s * 0.61))
    # amber centre dot
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(theme.AMBER))
    rr = s * 0.065
    p.drawEllipse(QPointF(s * 0.5, s * 0.5), rr, rr)
    p.end()
    return pm


def app_icon() -> QIcon:
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(logo_pixmap(sz))
    return icon


class BrandMark(QWidget):
    def __init__(self, size: int = 34, parent=None) -> None:
        super().__init__(parent)
        self._size = int(size)
        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.drawPixmap(0, 0, logo_pixmap(self._size))
        p.end()


# --------------------------------------------------------------------------- #
# Cards, pills, dots
# --------------------------------------------------------------------------- #
class Card(QFrame):
    def __init__(self, parent=None, margins=(15, 13, 15, 14), spacing: int = 9) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(*margins)
        self.body.setSpacing(spacing)

    def add_header(self, title: str, right: Optional[QWidget] = None, caption: Optional[str] = None) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        bar = QFrame()
        bar.setObjectName("AccentBar")
        bar.setFixedSize(3, 12)
        row.addWidget(bar)
        lbl = QLabel(title)
        lbl.setObjectName("CardTitle")
        row.addWidget(lbl)
        if caption:
            cap = QLabel(caption)
            cap.setObjectName("Muted")
            row.addWidget(cap)
        row.addStretch(1)
        if right is not None:
            row.addWidget(right)
        self.body.addLayout(row)
        return row


class Pill(QLabel):
    def __init__(self, text: str = "", tone: str = "muted", parent=None) -> None:
        super().__init__(text, parent)
        self.setObjectName("Pill")
        self.setProperty("tone", tone)
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.setMinimumHeight(20)

    def set(self, text: str, tone: str = "muted") -> None:
        self.setText(text)
        if self.property("tone") != tone:
            self.setProperty("tone", tone)
            theme.repolish(self)


class StatusDot(QWidget):
    def __init__(self, color: str = theme.TEXT_3, pulsing: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self._pulsing = bool(pulsing)
        self._phase = 0.0
        self.setFixedSize(18, 18)
        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._tick)
        self._sync_timer()

    def set_state(self, color: str, pulsing: bool = False) -> None:
        self._color = QColor(color)
        self._pulsing = bool(pulsing)
        self._sync_timer()
        self.update()

    def _sync_timer(self) -> None:
        if self._pulsing:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.09) % (2.0 * math.pi)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        c = QPointF(9, 9)
        if self._pulsing:
            k = 0.5 + 0.5 * math.sin(self._phase)
            glow = QColor(self._color)
            glow.setAlphaF(0.10 + 0.22 * k)
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(c, 7.5, 7.5)
            p.setBrush(QColor(self._color))
            p.drawEllipse(c, 3.4 + 0.4 * k, 3.4 + 0.4 * k)
        else:
            glow = QColor(self._color)
            glow.setAlphaF(0.16)
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(c, 6.5, 6.5)
            p.setBrush(self._color)
            p.drawEllipse(c, 3.2, 3.2)
        p.end()


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("HLine")
    line.setFixedHeight(1)
    return line


# --------------------------------------------------------------------------- #
# Segmented control
# --------------------------------------------------------------------------- #
class Segmented(QFrame):
    changed = Signal(str)

    def __init__(self, items: Sequence[Tuple[str, str]], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("Seg")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self._buttons = {}
        self._current = ""
        for key, label in items:
            b = QPushButton(label)
            b.setObjectName("SegBtn")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda checked=False, k=key: self._choose(k, emit=True))
            lay.addWidget(b, 1)
            self._buttons[key] = b
        if items:
            self._choose(items[0][0], emit=False)

    def _choose(self, key: str, emit: bool = False) -> None:
        if key not in self._buttons:
            return
        self._current = key
        for k, b in self._buttons.items():
            b.setChecked(k == key)
        if emit:
            self.changed.emit(key)

    def current(self) -> str:
        return self._current

    def set_current(self, key: str) -> None:
        self._choose(key, emit=False)

    def set_item_enabled(self, key: str, on: bool) -> None:
        b = self._buttons.get(key)
        if b is not None:
            b.setEnabled(on)


# --------------------------------------------------------------------------- #
# Drop-down select button (fully themeable replacement for QComboBox)
# --------------------------------------------------------------------------- #
class SelectButton(QPushButton):
    changed = Signal(str)

    def __init__(self, placeholder: str = "请选择", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("SelectBtn")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(34)
        self._menu = QMenu(self)
        self._items: List[Tuple[str, str]] = []
        self._current: Optional[str] = None
        self._placeholder = placeholder
        self.clicked.connect(self._show_menu)
        self._refresh()

    def _refresh(self) -> None:
        label = self._placeholder
        for k, text in self._items:
            if k == self._current:
                label = text
                break
        fm = self.fontMetrics()
        avail = max(60, self.width() - 30) if self.width() > 40 else 260
        self.setText(fm.elidedText(label, Qt.ElideMiddle, avail) + "   ▾")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh()

    def _show_menu(self) -> None:
        if not self.isEnabled() or not self._items:
            return
        self._menu.setMinimumWidth(max(220, self.width()))
        self._menu.exec(self.mapToGlobal(QPoint(0, self.height() + 4)))

    def set_items(self, items: Iterable[Tuple[str, str]], current: Optional[str] = None) -> None:
        self._items = list(items)
        self._menu.clear()
        keys = [k for k, _ in self._items]
        for key, label in self._items:
            act = self._menu.addAction(label)
            act.triggered.connect(lambda checked=False, k=key: self._select(k, emit=True))
        if current in keys:
            self._current = current
        elif self._current in keys:
            pass
        else:
            self._current = keys[0] if keys else None
        self._refresh()

    def _select(self, key: str, emit: bool = False) -> None:
        self._current = key
        self._refresh()
        if emit:
            self.changed.emit(key)

    def current(self) -> Optional[str]:
        return self._current

    def current_label(self) -> str:
        for k, text in self._items:
            if k == self._current:
                return text
        return self._placeholder

    def set_current(self, key: Optional[str], emit: bool = False) -> None:
        keys = [k for k, _ in self._items]
        if key in keys:
            self._select(key, emit=emit)


# --------------------------------------------------------------------------- #
# Slider + spin box pair
# --------------------------------------------------------------------------- #
class ParamSlider(QWidget):
    """Label + numeric spin box + slider, linear or logarithmic."""

    valueChanged = Signal(float)
    STEPS = 1000

    def __init__(self, label: str, lo: float, hi: float, step: float = 1.0, decimals: int = 0,
                 suffix: str = "", log: bool = False, value: Optional[float] = None, parent=None,
                 inline: bool = False) -> None:
        super().__init__(parent)
        self._lo, self._hi = float(lo), float(hi)
        self._step = float(step)
        self._decimals = int(decimals)
        self._log = bool(log)
        self._updating = True
        self._enabled = True
        self._inline = bool(inline)
        lay = QHBoxLayout(self) if inline else QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6 if inline else 2)
        self.label = QLabel(label)
        self.label.setObjectName("FieldLabel")
        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(self._decimals)
        self.spin.setRange(self._lo, self._hi)
        self.spin.setSingleStep(self._step)
        self.spin.setSuffix(suffix)
        self.spin.setKeyboardTracking(False)
        self.spin.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.spin.setFixedWidth(94 if inline else 128)
        self.spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.spin.setFocusPolicy(Qt.StrongFocus)
        self.spin.setToolTip(label)
        self.spin.installEventFilter(self)
        self.slider = Slider(Qt.Horizontal, self)
        self.slider.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.slider.setMinimumHeight(24)
        self.slider.setRange(0, self.STEPS)
        self.slider.setSingleStep(5)
        self.slider.setPageStep(50)
        self.slider.setFocusPolicy(Qt.StrongFocus)
        self.slider.installEventFilter(self)
        if inline:
            if self.label.text():
                self.label.setFixedWidth(54)
                self.label.setToolTip(label)
                lay.addWidget(self.label)
            else:
                self.label.hide()
            lay.addWidget(self.slider, 1)
            lay.addWidget(self.spin)
        else:
            top = QHBoxLayout()
            top.setContentsMargins(0, 0, 0, 0)
            top.setSpacing(6)
            top.addWidget(self.label)
            top.addStretch(1)
            top.addWidget(self.spin)
            lay.addLayout(top)
            lay.addWidget(self.slider)
        self.slider.valueChanged.connect(self._on_slider)
        self.spin.valueChanged.connect(self._on_spin)
        init = self._lo if value is None else float(value)
        self.set_value(init, emit=False)
        self._updating = False

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Wheel:
            # Let the side panel scroll instead of changing parameters by accident.
            event.ignore()
            return True
        return super().eventFilter(obj, event)

    def _quantize(self, v: float) -> float:
        v = min(self._hi, max(self._lo, float(v)))
        if self._step > 0:
            v = self._lo + round((v - self._lo) / self._step) * self._step
            v = min(self._hi, max(self._lo, v))
        return round(v, self._decimals) if self._decimals > 0 else float(round(v))

    def _pos_to_value(self, pos: int) -> float:
        t = min(1.0, max(0.0, pos / float(self.STEPS)))
        if self._log and self._lo > 0 and self._hi > self._lo:
            return math.exp(math.log(self._lo) + (math.log(self._hi) - math.log(self._lo)) * t)
        return self._lo + (self._hi - self._lo) * t

    def _value_to_pos(self, v: float) -> int:
        if self._hi <= self._lo:
            return 0
        v = min(self._hi, max(self._lo, float(v)))
        if self._log and self._lo > 0:
            t = (math.log(v) - math.log(self._lo)) / (math.log(self._hi) - math.log(self._lo))
        else:
            t = (v - self._lo) / (self._hi - self._lo)
        return int(round(min(1.0, max(0.0, t)) * self.STEPS))

    def _on_slider(self, pos: int) -> None:
        if self._updating:
            return
        v = self._quantize(self._pos_to_value(pos))
        self._updating = True
        self.spin.blockSignals(True)
        self.spin.setValue(v)
        self.spin.blockSignals(False)
        self._updating = False
        self.valueChanged.emit(float(v))

    def _on_spin(self, v: float) -> None:
        if self._updating:
            return
        v = self._quantize(v)
        self._updating = True
        self.spin.blockSignals(True)
        self.spin.setValue(v)
        self.spin.blockSignals(False)
        self.slider.blockSignals(True)
        self.slider.setValue(self._value_to_pos(v))
        self.slider.blockSignals(False)
        self._updating = False
        self.valueChanged.emit(float(v))

    def value(self) -> float:
        return float(self.spin.value())

    def set_value(self, v: float, emit: bool = False) -> None:
        v = self._quantize(v)
        self._updating = True
        self.spin.blockSignals(True)
        self.spin.setValue(v)
        self.spin.blockSignals(False)
        self.slider.blockSignals(True)
        self.slider.setValue(self._value_to_pos(v))
        self.slider.blockSignals(False)
        self._updating = False
        if emit:
            self.valueChanged.emit(float(v))

    def set_bounds(self, lo: float, hi: float, step: Optional[float] = None, value: Optional[float] = None) -> None:
        self._lo, self._hi = float(lo), float(hi)
        if step is not None and step > 0:
            self._step = float(step)
        self._updating = True
        self.spin.blockSignals(True)
        self.spin.setRange(self._lo, self._hi)
        self.spin.setSingleStep(self._step)
        self.spin.blockSignals(False)
        self._updating = False
        self.set_value(self.value() if value is None else value, emit=False)

    def set_ui_enabled(self, on: bool) -> None:
        self._enabled = bool(on)
        self.slider.setEnabled(self._enabled)
        self.spin.setEnabled(self._enabled)
        self.label.setEnabled(self._enabled)

    def set_tooltip(self, text: str) -> None:
        self.spin.setToolTip(text)
        self.slider.setToolTip(text)
        self.label.setToolTip(text)


# --------------------------------------------------------------------------- #
# Misc helpers
# --------------------------------------------------------------------------- #
def make_switch(checked: bool = False, parent=None) -> SwitchButton:
    sw = SwitchButton(parent)
    sw.setChecked(bool(checked))
    sw.setFocusPolicy(Qt.StrongFocus)
    return sw


def field_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("FieldLabel")
    return lbl


def muted(text: str = "", wrap: bool = False) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("Muted")
    lbl.setWordWrap(wrap)
    return lbl


def hline() -> QFrame:
    return divider()


class ValueRow(QWidget):
    """Compact key/value row used in info cards."""

    def __init__(self, key: str, value: str = "—", mono: bool = False, parent=None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        k = QLabel(key)
        k.setObjectName("Muted")
        lay.addWidget(k)
        lay.addStretch(1)
        self.val = QLabel(value)
        self.val.setObjectName("Mono" if mono else "FieldLabel")
        self.val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.val.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.val)

    def set(self, text: str) -> None:
        self.val.setText(text)


def toast(parent: QWidget, kind: str, title: str, content: str = "", duration: int = 2600) -> None:
    """Non-blocking Fluent InfoBar notification.

    A window may expose a ``toast_anchor`` widget (the live image view) so
    notifications appear over the image's top-right corner instead of covering
    the header's record button or the live read-outs.
    """
    try:
        fn = {"ok": InfoBar.success, "warn": InfoBar.warning, "error": InfoBar.error,
              "info": InfoBar.info}.get(kind, InfoBar.info)
        target = parent
        anchor = getattr(parent, "toast_anchor", None) if parent is not None else None
        if isinstance(anchor, QWidget) and anchor.isVisible():
            target = anchor
        fn(title=title, content=content, orient=Qt.Horizontal, isClosable=True,
           position=InfoBarPosition.TOP_RIGHT, duration=duration, parent=target)
    except Exception:
        pass
