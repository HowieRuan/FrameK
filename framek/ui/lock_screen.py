# -*- coding: utf-8 -*-
"""PIN lock screen — the only window that exists before authentication.

Design notes
------------
* Frameless, translucent, centered card with a custom-drawn lock emblem,
  PIN dots, on-screen keypad and physical keyboard support.
* The plaintext PIN is never stored, logged, painted or emitted.  Only the
  number of entered digits is visible (as dots).
* Progressive throttle is delegated to :mod:`framek.security` and persists
  across restarts.  The countdown ticks live on the lock screen.
* First run (no ``config/security.json``): offers importing a PIN text file or
  setting a PIN manually; both only write the salted scrypt record.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable, Optional, Tuple

from PySide6.QtCore import (QEasingCurve, QPoint, QPointF, QPropertyAnimation,
                            QRectF, QSize, Qt, QTimer, Signal)
from PySide6.QtGui import (QColor, QCursor, QFont, QGuiApplication,
                           QLinearGradient, QPainter, QPen, QRadialGradient)
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, __version__, security, theme
from ..paths import PIN_SOURCE_FILE
from ..widgets import BrandMark, Pill, logo_pixmap

LOCK_W, LOCK_H = 480, 690


class LockBadge(QWidget):
    """Round emblem with a hand-drawn padlock; colour reflects state."""

    def __init__(self, size: int = 64, parent=None) -> None:
        super().__init__(parent)
        self._size = int(size)
        self._color = QColor(theme.ACCENT)
        self._state = "locked"
        self.setFixedSize(self._size, self._size)

    def set_state(self, state: str) -> None:
        self._state = state
        self._color = QColor({"locked": theme.ACCENT, "error": theme.RED, "ok": theme.GREEN,
                              "setup": theme.AMBER}.get(state, theme.ACCENT))
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        s = float(self._size)
        c = QPointF(s * 0.5, s * 0.5)
        # glow
        glow = QRadialGradient(c, s * 0.5)
        gc = QColor(self._color)
        gc.setAlpha(46 if self._state != "error" else 70)
        glow.setColorAt(0.0, gc)
        gc2 = QColor(self._color)
        gc2.setAlpha(0)
        glow.setColorAt(1.0, gc2)
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(c, s * 0.5, s * 0.5)
        # disc
        disc = QColor("#0C1E29")
        p.setBrush(disc)
        p.setPen(QPen(QColor(self._color.red(), self._color.green(), self._color.blue(), 150), 1.4))
        p.drawEllipse(c, s * 0.37, s * 0.37)
        # shackle
        pen = QPen(self._color, max(3.0, s * 0.062))
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        sw = s * 0.24
        sh = QRectF(c.x() - sw * 0.5, s * 0.25, sw, s * 0.30)
        if self._state == "ok":
            # open shackle swings to the right
            p.drawArc(QRectF(sh.x() + s * 0.10, sh.y() - s * 0.02, sw, sh.height()), 0, 180 * 16)
            p.drawLine(QPointF(sh.x() + s * 0.10, sh.y() + sh.height() * 0.5 - s * 0.01),
                       QPointF(sh.x() + s * 0.10, sh.y() + sh.height() * 0.72))
            p.drawLine(QPointF(sh.x() + sw - s * 0.02, sh.y() + sh.height() * 0.5),
                       QPointF(sh.x() + sw - s * 0.02, sh.y() + sh.height() * 0.74))
        else:
            p.drawArc(sh, 0, 180 * 16)
            p.drawLine(QPointF(sh.left(), sh.center().y()), QPointF(sh.left(), sh.bottom() - s * 0.02))
            p.drawLine(QPointF(sh.right(), sh.center().y()), QPointF(sh.right(), sh.bottom() - s * 0.02))
        # body
        body = QRectF(c.x() - s * 0.23, s * 0.45, s * 0.46, s * 0.30)
        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        p.drawRoundedRect(body, s * 0.075, s * 0.075)
        # keyhole
        p.setBrush(QColor("#08202A"))
        p.drawEllipse(QPointF(c.x(), body.center().y() - s * 0.025), s * 0.045, s * 0.045)
        p.drawRoundedRect(QRectF(c.x() - s * 0.02, body.center().y() - s * 0.01, s * 0.04, s * 0.095), 2, 2)
        p.end()


class PinDots(QWidget):
    """Row of dots: filled = entered digit count.  Never shows digits."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._n = 4
        self._filled = 0
        self._state = "idle"
        self.setFixedHeight(46)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def configure(self, n: int, filled: int = 0, state: str = "idle") -> None:
        self._n = max(4, min(12, int(n)))
        self._filled = max(0, min(self._n, int(filled)))
        self._state = state
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        n = self._n
        d = 18.0 if n <= 6 else (15.0 if n <= 8 else 12.0)
        gap = 20.0 if n <= 8 else 12.0
        total = n * d + (n - 1) * gap
        x = (self.width() - total) * 0.5 + d * 0.5
        cy = self.height() * 0.5
        fill = QColor(theme.ACCENT)
        if self._state == "error":
            fill = QColor(theme.RED)
        elif self._state == "ok":
            fill = QColor(theme.GREEN)
        for i in range(n):
            c = QPointF(x + i * (d + gap), cy)
            if i < self._filled:
                glow = QColor(fill)
                glow.setAlpha(50)
                p.setPen(Qt.NoPen)
                p.setBrush(glow)
                p.drawEllipse(c, d * 0.5 + 5.0, d * 0.5 + 5.0)
                p.setBrush(fill)
                p.drawEllipse(c, d * 0.5, d * 0.5)
                inner = QColor("#FFFFFF")
                inner.setAlpha(110)
                p.setBrush(inner)
                p.drawEllipse(QPointF(c.x() - d * 0.14, c.y() - d * 0.14), d * 0.14, d * 0.14)
            else:
                p.setPen(QPen(QColor("#35516B"), 1.8))
                p.setBrush(QColor("#0A131C"))
                p.drawEllipse(c, d * 0.5, d * 0.5)
        p.end()


class LockScreen(QWidget):
    unlocked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("LockWindow")
        self.setWindowTitle(f"{APP_NAME} · 锁定")
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(LOCK_W, LOCK_H)
        self.setFocusPolicy(Qt.StrongFocus)

        self._mode = "unlock"          # "unlock" | "setup"
        self._pin_len = 4
        self._entry = ""
        self._busy = False
        self._failures = 0
        self._setup_manual = False
        self._drag_off: Optional[QPoint] = None
        self._reason = "startup"
        self._anim: Optional[QPropertyAnimation] = None
        # Background-recording indicator (experiment keeps recording while locked)
        self._bg_provider: Optional[Callable[[], Tuple[bool, float, str]]] = None
        self._bg_active = False

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        self._card = QFrame()
        self._card.setObjectName("LockCard")
        root.addWidget(self._card)

        lay = QVBoxLayout(self._card)
        lay.setContentsMargins(32, 20, 32, 16)
        lay.setSpacing(0)

        # -- brand row
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(9)
        top.addWidget(BrandMark(28))
        word = QLabel("FRAMEK")
        word.setObjectName("LockWord")
        top.addWidget(word)
        top.addStretch(1)
        self._pill = Pill("本机锁定", "muted")
        top.addWidget(self._pill)
        top.addSpacing(4)
        self.btn_min = QPushButton("−")
        self.btn_min.setObjectName("WinBtn")
        self.btn_min.setFixedSize(26, 26)
        self.btn_min.setCursor(Qt.PointingHandCursor)
        self.btn_min.setFocusPolicy(Qt.NoFocus)
        self.btn_min.setToolTip("最小化到任务栏（点击任务栏图标可恢复）")
        self.btn_min.clicked.connect(self.showMinimized)
        top.addWidget(self.btn_min)
        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("WinCloseBtn")
        self.btn_close.setFixedSize(26, 26)
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.setFocusPolicy(Qt.NoFocus)
        self.btn_close.setToolTip("退出程序")
        self.btn_close.clicked.connect(self.close)
        top.addWidget(self.btn_close)
        lay.addLayout(top)
        lay.addSpacing(12)

        # -- emblem + titles
        self._badge = LockBadge(56)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self._badge)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addSpacing(10)
        self._title = QLabel("已锁定")
        self._title.setObjectName("LockTitle")
        self._title.setAlignment(Qt.AlignCenter)
        lay.addWidget(self._title)
        lay.addSpacing(5)
        self._sub = QLabel("")
        self._sub.setObjectName("LockSub")
        self._sub.setAlignment(Qt.AlignCenter)
        self._sub.setWordWrap(True)
        self._sub.setMinimumHeight(30)
        lay.addWidget(self._sub)
        lay.addSpacing(6)

        # -- stacked pages
        self._stack = QStackedWidget()
        self._stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay.addWidget(self._stack, 1)

        # page 0: unlock
        page_unlock = QWidget()
        page_unlock.setObjectName("Transparent")
        ul = QVBoxLayout(page_unlock)
        ul.setContentsMargins(0, 0, 0, 0)
        ul.setSpacing(0)
        ul.addSpacing(8)
        self._dots = PinDots()
        ul.addWidget(self._dots)
        ul.addSpacing(4)
        self._msg = QLabel("")
        self._msg.setObjectName("LockMsg")
        self._msg.setAlignment(Qt.AlignCenter)
        self._msg.setMinimumHeight(22)
        self._msg.setWordWrap(True)
        ul.addWidget(self._msg)
        ul.addSpacing(12)
        self._keypad = QWidget()
        self._keypad.setObjectName("Transparent")
        grid = QGridLayout(self._keypad)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        self._digit_buttons = []
        layout_keys = [("1", 0, 0), ("2", 0, 1), ("3", 0, 2),
                       ("4", 1, 0), ("5", 1, 1), ("6", 1, 2),
                       ("7", 2, 0), ("8", 2, 1), ("9", 2, 2)]
        for text, r, c in layout_keys:
            b = QPushButton(text)
            b.setObjectName("KeyBtn")
            b.setFixedHeight(48)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda checked=False, d=text: self._on_digit(d))
            grid.addWidget(b, r, c)
            self._digit_buttons.append(b)
        self._btn_clear = QPushButton("清空")
        self._btn_clear.setObjectName("KeyAct")
        self._btn_clear.setFixedHeight(48)
        self._btn_clear.setFocusPolicy(Qt.NoFocus)
        self._btn_clear.setCursor(Qt.PointingHandCursor)
        self._btn_clear.clicked.connect(self._on_clear)
        grid.addWidget(self._btn_clear, 3, 0)
        self._btn_zero = QPushButton("0")
        self._btn_zero.setObjectName("KeyBtn")
        self._btn_zero.setFixedHeight(48)
        self._btn_zero.setFocusPolicy(Qt.NoFocus)
        self._btn_zero.setCursor(Qt.PointingHandCursor)
        self._btn_zero.clicked.connect(lambda: self._on_digit("0"))
        grid.addWidget(self._btn_zero, 3, 1)
        self._btn_back = QPushButton("退格")
        self._btn_back.setObjectName("KeyAct")
        self._btn_back.setFixedHeight(48)
        self._btn_back.setFocusPolicy(Qt.NoFocus)
        self._btn_back.setCursor(Qt.PointingHandCursor)
        self._btn_back.clicked.connect(self._on_backspace)
        grid.addWidget(self._btn_back, 3, 2)
        ul.addWidget(self._keypad)
        ul.addSpacing(12)
        self._btn_unlock = QPushButton("解  锁")
        self._btn_unlock.setObjectName("UnlockBtn")
        self._btn_unlock.setFixedHeight(44)
        self._btn_unlock.setFocusPolicy(Qt.NoFocus)
        self._btn_unlock.setCursor(Qt.PointingHandCursor)
        self._btn_unlock.clicked.connect(self._submit)
        ul.addWidget(self._btn_unlock)
        ul.addStretch(1)
        self._stack.addWidget(page_unlock)

        # page 1: first-run setup
        page_setup = QWidget()
        page_setup.setObjectName("Transparent")
        sl = QVBoxLayout(page_setup)
        sl.setContentsMargins(0, 2, 0, 0)
        sl.setSpacing(0)
        info = QLabel("尚未创建访问 PIN。FrameK 要求先设置 PIN，之后才会创建主窗口、连接相机并显示画面。")
        info.setObjectName("LockInfo")
        info.setWordWrap(True)
        sl.addWidget(info)
        sl.addSpacing(12)
        self._btn_import = QPushButton("导入 PIN 文件")
        self._btn_import.setObjectName("AccentBtn")
        self._btn_import.setFixedHeight(42)
        self._btn_import.setCursor(Qt.PointingHandCursor)
        self._btn_import.setFocusPolicy(Qt.NoFocus)
        self._btn_import.clicked.connect(self._import_default)
        sl.addWidget(self._btn_import)
        sl.addSpacing(5)
        path_lbl = QLabel(f"默认路径：{PIN_SOURCE_FILE}")
        path_lbl.setObjectName("Muted")
        path_lbl.setAlignment(Qt.AlignCenter)
        path_lbl.setWordWrap(True)
        sl.addWidget(path_lbl)
        sl.addSpacing(6)
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self._btn_choose = QPushButton("选择其他 PIN 文件…")
        self._btn_choose.setObjectName("GhostBtn")
        self._btn_choose.setFixedHeight(34)
        self._btn_choose.setCursor(Qt.PointingHandCursor)
        self._btn_choose.setFocusPolicy(Qt.NoFocus)
        self._btn_choose.clicked.connect(self._import_choose)
        row2.addWidget(self._btn_choose, 1)
        self._btn_manual = QPushButton("手动设置 PIN…")
        self._btn_manual.setObjectName("GhostBtn")
        self._btn_manual.setFixedHeight(34)
        self._btn_manual.setCursor(Qt.PointingHandCursor)
        self._btn_manual.setFocusPolicy(Qt.NoFocus)
        self._btn_manual.clicked.connect(lambda: self._set_manual(True))
        row2.addWidget(self._btn_manual, 1)
        sl.addLayout(row2)
        sl.addSpacing(10)
        self._setup_msg = QLabel("")
        self._setup_msg.setObjectName("LockMsg")
        self._setup_msg.setAlignment(Qt.AlignCenter)
        self._setup_msg.setMinimumHeight(20)
        self._setup_msg.setWordWrap(True)
        sl.addWidget(self._setup_msg)
        sl.addSpacing(6)

        self._manual_box = QWidget()
        self._manual_box.setObjectName("Transparent")
        mb = QVBoxLayout(self._manual_box)
        mb.setContentsMargins(0, 0, 0, 0)
        mb.setSpacing(8)
        self._pin_new = QLineEdit()
        self._pin_new.setObjectName("PinField")
        self._pin_new.setPlaceholderText("新 PIN（4–12 位）")
        self._pin_new.setEchoMode(QLineEdit.Password)
        self._pin_new.setMaxLength(12)
        self._pin_new.setFixedHeight(38)
        self._pin_new.setAlignment(Qt.AlignCenter)
        self._pin_new.setStyleSheet(f"letter-spacing: 8px; font-family: '{theme.num_family()}'; font-size: 16px;")
        self._pin_new.textEdited.connect(self._on_setup_text)
        mb.addWidget(self._pin_new)
        self._pin_confirm = QLineEdit()
        self._pin_confirm.setObjectName("PinField")
        self._pin_confirm.setPlaceholderText("再次输入以确认")
        self._pin_confirm.setEchoMode(QLineEdit.Password)
        self._pin_confirm.setMaxLength(12)
        self._pin_confirm.setFixedHeight(38)
        self._pin_confirm.setAlignment(Qt.AlignCenter)
        self._pin_confirm.setStyleSheet(f"letter-spacing: 8px; font-family: '{theme.num_family()}'; font-size: 16px;")
        self._pin_confirm.textEdited.connect(self._on_setup_text)
        self._pin_confirm.returnPressed.connect(self._create_manual)
        mb.addWidget(self._pin_confirm)
        mrow = QHBoxLayout()
        mrow.setSpacing(8)
        self._btn_manual_back = QPushButton("返回")
        self._btn_manual_back.setObjectName("GhostBtn")
        self._btn_manual_back.setFixedHeight(40)
        self._btn_manual_back.setCursor(Qt.PointingHandCursor)
        self._btn_manual_back.clicked.connect(lambda: self._set_manual(False))
        mrow.addWidget(self._btn_manual_back, 1)
        self._btn_create = QPushButton("创建 PIN")
        self._btn_create.setObjectName("AccentBtn")
        self._btn_create.setFixedHeight(40)
        self._btn_create.setCursor(Qt.PointingHandCursor)
        self._btn_create.clicked.connect(self._create_manual)
        mrow.addWidget(self._btn_create, 2)
        mb.addLayout(mrow)
        sl.addWidget(self._manual_box)
        sl.addStretch(1)
        self._stack.addWidget(page_setup)

        # -- footer
        lay.addSpacing(10)
        foot = QLabel("PIN 仅以加盐哈希（scrypt）保存，不写入日志或配置文件明文\n连续输错将递增等待时间，冷却状态跨重启保持")
        foot.setObjectName("LockFoot")
        foot.setAlignment(Qt.AlignCenter)
        lay.addWidget(foot)
        lay.addSpacing(4)
        ver = QLabel(f"{APP_NAME} v{__version__}  ·  原位观测工作站")
        ver.setObjectName("LockFoot")
        ver.setAlignment(Qt.AlignCenter)
        lay.addWidget(ver)

        # lockout countdown timer
        self._lock_timer = QTimer(self)
        self._lock_timer.setInterval(100)
        self._lock_timer.timeout.connect(self._tick_lockout)

        # ticks only while a recording continues behind the lock screen
        self._bg_timer = QTimer(self)
        self._bg_timer.setInterval(500)
        self._bg_timer.timeout.connect(self._tick_bg)

        self._set_manual(False)
        self.reload("startup")

    # ------------------------------------------------------------------ #
    # Public
    # ------------------------------------------------------------------ #
    def reload(self, reason: str = "startup") -> None:
        """Re-read security state and prepare the screen (call before showing)."""
        self._reason = reason
        self._entry = ""
        self._busy = False
        self._anim = None
        self._bg_active = False
        try:
            self._bg_timer.stop()
        except Exception:
            pass
        self._lock_timer.stop()
        self._set_manual(False)
        self._setup_msg.setText("")
        rec = None
        try:
            rec = security.load_security()
        except Exception:
            rec = None
        if rec is None:
            # First run / broken security file -> setup mode
            self._mode = "setup"
            self._stack.setCurrentIndex(1)
            self._title.setText("首次运行 · 创建访问 PIN")
            self._sub.setText("PIN 门禁是 FrameK 的默认入口：验证通过前不会采集或显示任何画面。")
            self._pill.set("等待设置", "warn")
            self._badge.set_state("setup")
            self._dots.configure(4, 0, "idle")
            self._pin_new.clear()
            self._pin_confirm.clear()
            try:
                self._lock_timer.stop()
            except Exception:
                pass
            self._refresh_keypad_enabled()
            return
        self._mode = "unlock"
        self._pin_len = max(4, min(12, int(rec.get("pin_len", 4) or 4)))
        self._stack.setCurrentIndex(0)
        self._title.setText("已锁定")
        self._sub.setText(self._unlock_base_sub(reason))
        self._pill.set("本机锁定", "muted")
        self._badge.set_state("locked")
        self._dots.configure(self._pin_len, 0, "idle")
        self._msg.setText("")
        self._msg.setStyleSheet(f"color: {theme.TEXT_3};")
        self._sync_throttle()
        self._refresh_keypad_enabled()
        self._sync_bg()

    # ------------------------------------------------------------------ #
    # Background recording indicator
    # ------------------------------------------------------------------ #
    def set_background_provider(self, fn: Optional[Callable[[], Tuple[bool, float, str]]]) -> None:
        """Controller hook: returns (recording_in_background, elapsed_s, reason)."""
        self._bg_provider = fn

    def _unlock_base_sub(self, reason: str) -> str:
        if reason == "idle":
            return "因空闲已自动锁定 · 相机流已关闭，输入 PIN 继续。"
        if reason == "manual":
            return "已手动锁定 · 输入访问 PIN 以继续观测。"
        return "输入访问 PIN 以进入原位观测工作站。"

    def _apply_bg_text(self, active: bool, elapsed: float = 0.0, reason: str = "") -> None:
        if self._mode != "unlock":
            return
        if active:
            sec = max(0, int(elapsed))
            h, r = divmod(sec, 3600)
            m, s = divmod(r, 60)
            txt = f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
            lead = "因空闲已自动锁定" if reason == "idle" else "已锁定"
            self._sub.setText(f"{lead} · 实验记录后台进行中 {txt}\n画面已隐藏；采集、CSV 与快照继续写入，输入 PIN 解锁查看。")
            self._pill.set("后台记录中", "warn")
        else:
            self._sub.setText(self._unlock_base_sub(self._reason))
            self._pill.set("本机锁定", "muted")

    def _sync_bg(self) -> None:
        if self._mode != "unlock" or self._bg_provider is None:
            return
        try:
            active, elapsed, reason = self._bg_provider()
        except Exception:
            active, elapsed, reason = False, 0.0, ""
        active = bool(active)
        self._bg_active = active
        self._apply_bg_text(active, float(elapsed or 0.0), str(reason or ""))
        if active:
            if not self._bg_timer.isActive():
                self._bg_timer.start()
        else:
            self._bg_timer.stop()

    def _tick_bg(self) -> None:
        if not self.isVisible():
            self._bg_timer.stop()
            return
        self._sync_bg()

    def _show_reason_message(self, text: str, tone: str = "muted") -> None:
        """Optional note for tests/manual relock, never contains sensitive data."""
        color = {"muted": theme.TEXT_3, "ok": theme.GREEN, "warn": theme.AMBER, "bad": theme.RED}.get(tone, theme.TEXT_3)
        self._msg.setText(text)
        self._msg.setStyleSheet(f"color: {color};")

    # ------------------------------------------------------------------ #
    # First-run setup
    # ------------------------------------------------------------------ #
    def _set_manual(self, on: bool) -> None:
        self._setup_manual = bool(on)
        self._manual_box.setVisible(self._setup_manual)
        self._btn_manual.setVisible(not self._setup_manual)
        self._btn_import.setVisible(not self._setup_manual)
        self._btn_choose.setVisible(not self._setup_manual)
        self._setup_msg.setText("")
        if self._setup_manual:
            self._pin_new.clear()
            self._pin_confirm.clear()
            self.setFocus(Qt.OtherFocusReason)
            QTimer.singleShot(0, self._pin_new.setFocus)
        else:
            self.setFocus(Qt.OtherFocusReason)

    def _on_setup_text(self, text: str) -> None:
        # keep only digits (max 12)
        clean = "".join(ch for ch in text if ch.isdigit())[:12]
        le = self.sender()
        if isinstance(le, QLineEdit) and clean != text:
            le.setText(clean)

    def _setup_error(self, text: str) -> None:
        self._setup_msg.setStyleSheet(f"color: {theme.RED};")
        self._setup_msg.setText(text)

    def _after_security_ready(self, message: str) -> None:
        self.reload("startup")
        self._show_reason_message(message, "ok")

    def _import_default(self) -> None:
        path = Path(PIN_SOURCE_FILE)
        if not path.exists():
            self._setup_error(f"未找到 PIN 文件：{path}。请选择其他文件，或手动设置 PIN。")
            return
        self._import_path(path)

    def _import_choose(self) -> None:
        start = str(PIN_SOURCE_FILE.parent if PIN_SOURCE_FILE.parent.exists() else Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "选择包含 PIN 的文本文件", start, "文本文件 (*.txt);;所有文件 (*)")
        if path:
            self._import_path(Path(path))

    def _import_path(self, path: Path) -> None:
        self._setup_msg.setText("")
        try:
            security.import_pin_file(path)
        except Exception as e:
            self._setup_error(f"导入失败：{e}")
            return
        self._after_security_ready("PIN 哈希已创建 · 请输入 PIN 解锁")

    def _create_manual(self) -> None:
        if self._mode != "setup":
            return
        p1 = self._pin_new.text()
        p2 = self._pin_confirm.text()
        if not security.validate_pin(p1):
            self._setup_error("PIN 需为 4–12 位纯数字")
            return
        if p1 != p2:
            self._setup_error("两次输入的 PIN 不一致")
            return
        try:
            rec = security.hash_pin(p1)
            security.save_security(rec)
            security.reset_throttle()
        except Exception as e:
            self._setup_error(f"无法保存安全配置：{e}")
            return
        # drop local references to plaintext as soon as possible
        self._pin_new.clear()
        self._pin_confirm.clear()
        p1 = p2 = ""
        self._after_security_ready("访问 PIN 已创建 · 请输入 PIN 解锁")

    # ------------------------------------------------------------------ #
    # Unlock flow
    # ------------------------------------------------------------------ #
    def _locked_out(self) -> bool:
        try:
            return security.lock_remaining() > 0.0
        except Exception:
            return False

    def _sync_throttle(self) -> None:
        remaining = security.lock_remaining()
        if remaining > 0:
            self._failures = security.failure_count()
            if not self._lock_timer.isActive():
                self._lock_timer.start()
            self._tick_lockout()
        else:
            self._lock_timer.stop()
            self._failures = security.failure_count()
            self._refresh_keypad_enabled()
            if self._msg.text() == "":
                self._show_reason_message("请输入访问 PIN", "muted")

    def _refresh_keypad_enabled(self) -> None:
        locked = self._locked_out() or self._busy
        for b in self._digit_buttons + [self._btn_zero, self._btn_clear, self._btn_back, self._btn_unlock]:
            b.setEnabled(not locked)

    def _tick_lockout(self) -> None:
        remaining = security.lock_remaining()
        if remaining <= 0:
            self._lock_timer.stop()
            self._refresh_keypad_enabled()
            if self._mode == "unlock" and not self._busy:
                self._show_reason_message("冷却结束 · 可再次输入 PIN", "warn")
            return
        self._refresh_keypad_enabled()
        secs = int(math.ceil(remaining))
        mm, ss = divmod(secs, 60)
        txt = f"尝试次数过多 · 请在 {mm:02d}:{ss:02d} 后重试"
        self._msg.setStyleSheet(f"color: {theme.AMBER};")
        self._msg.setText(txt)
        self._badge.set_state("error")

    def _on_digit(self, d: str) -> None:
        if self._mode != "unlock" or self._busy or self._locked_out():
            return
        if len(self._entry) >= self._pin_len:
            return
        self._entry += d
        self._dots.configure(self._pin_len, len(self._entry), "idle")
        self._badge.set_state("locked")
        self._show_reason_message("请输入访问 PIN", "muted")
        if len(self._entry) == self._pin_len:
            QTimer.singleShot(60, self._submit)

    def _on_backspace(self) -> None:
        if self._mode != "unlock" or self._busy or self._locked_out():
            return
        if self._entry:
            self._entry = self._entry[:-1]
            self._dots.configure(self._pin_len, len(self._entry), "idle")

    def _on_clear(self) -> None:
        if self._mode != "unlock" or self._busy or self._locked_out():
            return
        self._entry = ""
        self._dots.configure(self._pin_len, 0, "idle")

    def _submit(self) -> None:
        if self._mode != "unlock" or self._busy or self._locked_out():
            return
        if len(self._entry) != self._pin_len:
            self._show_reason_message(f"请输入完整的 {self._pin_len} 位 PIN", "warn")
            return
        pin = self._entry
        self._entry = ""
        self._busy = True
        self._refresh_keypad_enabled()
        try:
            res = security.verify_pin(pin)
        except Exception:
            res = {"ok": False, "failures": 0, "wait": 0.0, "error": "error"}
        finally:
            pin = ""
        self._busy = False
        if res.get("ok"):
            self._dots.configure(self._pin_len, self._pin_len, "ok")
            self._badge.set_state("ok")
            self._show_reason_message("验证通过", "ok")
            self._refresh_keypad_enabled()
            for b in self._digit_buttons + [self._btn_zero, self._btn_clear, self._btn_back, self._btn_unlock]:
                b.setEnabled(False)
            QTimer.singleShot(160, self._finish_ok)
            return
        self._dots.configure(self._pin_len, 0, "error")
        self._badge.set_state("error")
        self._failures = int(res.get("failures", 0) or 0)
        wait = float(res.get("wait", 0.0) or 0.0)
        if wait > 0:
            self._lock_timer.start()
            self._tick_lockout()
        else:
            next_wait = security.THROTTLE_SECONDS.get(self._failures + 1, security.MAX_THROTTLE)
            self._show_reason_message(f"PIN 不正确，请重试（再失败一次将等待 {int(next_wait)} 秒）", "bad")
        self._refresh_keypad_enabled()
        self._shake()
        QTimer.singleShot(1200, self._reset_dot_state)

    def _reset_dot_state(self) -> None:
        if self._mode != "unlock" or self._busy:
            return
        if self._dots._state == "error" and self._entry == "":
            locked = self._locked_out()
            self._dots.configure(self._pin_len, 0, "idle")
            if not locked:
                self._badge.set_state("locked")

    def _finish_ok(self) -> None:
        if self._mode != "unlock":
            return
        self.unlocked.emit()

    def _shake(self) -> None:
        try:
            if self._anim is not None:
                self._anim.stop()
            start = self.pos()
            anim = QPropertyAnimation(self, b"pos", self)
            anim.setDuration(400)
            anim.setEasingCurve(QEasingCurve.OutQuad)
            offsets = [(0.0, 0), (0.12, 11), (0.28, -9), (0.44, 7), (0.6, -5), (0.76, 3), (0.9, -1), (1.0, 0)]
            for frac, dx in offsets:
                anim.setKeyValueAt(frac, QPoint(start.x() + dx, start.y()))
            anim.start()
            self._anim = anim
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # Qt events
    # ------------------------------------------------------------------ #
    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._center_on_screen()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.OtherFocusReason)
        self._sync_bg()

    def hideEvent(self, event) -> None:
        try:
            self._bg_timer.stop()
        except Exception:
            pass
        super().hideEvent(event)

    def _center_on_screen(self) -> None:
        """Centre the lock card on the screen under the cursor (fallback: primary)."""
        try:
            scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            if scr is None:
                return
            geo = scr.availableGeometry()
            x = geo.x() + max(0, (geo.width() - self.width()) // 2)
            y = geo.y() + max(0, (geo.height() - self.height()) // 2)
            if self.height() > geo.height():
                y = geo.y()
            self.move(x, y)
        except Exception:
            pass

    def keyPressEvent(self, event) -> None:
        if self._mode == "setup":
            fw = QApplication.focusWidget()
            if isinstance(fw, QLineEdit):
                super().keyPressEvent(event)
                return
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self._setup_manual:
                self._create_manual()
            event.accept()
            return
        k = event.key()
        # Keypad digits arrive with the same Qt.Key_0..Key_9 codes (plus the
        # KeypadModifier) on Windows/Linux, so this covers both keyboards.
        if Qt.Key_0 <= k <= Qt.Key_9:
            self._on_digit(chr(ord("0") + (k - Qt.Key_0)))
            event.accept()
            return
        if k == Qt.Key_Backspace:
            self._on_backspace()
            event.accept()
            return
        if k in (Qt.Key_Return, Qt.Key_Enter):
            if len(self._entry) == self._pin_len:
                self._submit()
            else:
                self._show_reason_message(f"请输入完整的 {self._pin_len} 位 PIN", "warn")
            event.accept()
            return
        if k == Qt.Key_Escape:
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_off = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_off is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_off)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_off = None
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        # soft drop shadow / edge glow behind the rounded card
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        rect = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        for i, alpha in ((9, 26), (6, 40), (3, 60)):
            c = QColor(0, 0, 0, alpha)
            p.setBrush(c)
            p.drawRoundedRect(rect.adjusted(-i, -i + 4, i, i + 5), 22 + i * 2, 22 + i * 2)
        # subtle teal aura at the top edge
        g = QLinearGradient(0, 10, 0, 210)
        g.setColorAt(0.0, QColor(54, 214, 191, 30))
        g.setColorAt(1.0, QColor(54, 214, 191, 0))
        p.setBrush(g)
        p.drawRoundedRect(rect.adjusted(24, 12, -24, 0), 20, 20)
        p.end()
