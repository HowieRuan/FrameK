# -*- coding: utf-8 -*-
"""Main application window: header, page stack and instrument-style footer."""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QEvent, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel,
                               QMainWindow, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from .. import APP_NAME, APP_NAME_CN, __version__, theme
from ..widgets import (BrandMark, StatusDot, app_icon, toast)
from .records_page import RecordsPage
from .settings_page import SettingsPage
from .workbench import WorkbenchPage, fmt_clock

PAGES = [("workbench", "工作台"), ("records", "记录"), ("settings", "设置")]


class MainWindow(QMainWindow):
    lockRequested = Signal()
    closeRequested = Signal()
    quitRequested = Signal()

    def __init__(self, settings: Dict[str, Any], save_settings: Callable[[], None],
                 prefer_source: Optional[str] = None, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self._save_settings = save_settings
        self._prefer_source = prefer_source
        self._force_close = False
        self._recording = False
        self._rec_elapsed = 0.0
        self._record_avail = False
        self._status: Dict[str, Any] = {}
        self._sessions_dirty = True
        self._current_page = 0
        self._last_device_text = ""

        self.setObjectName("MainWindow")
        self.setWindowTitle(f"{APP_NAME} · {APP_NAME_CN}")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(1280, 760)

        root = QWidget()
        root.setObjectName("Transparent")
        self.setCentralWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        lay.addWidget(self._build_header())
        self.stack = QStackedWidget()
        self.stack.setObjectName("Transparent")
        self.workbench = WorkbenchPage(settings, save_settings)
        self.records = RecordsPage(settings, save_settings)
        self.settings_page = SettingsPage(settings, save_settings)
        self.toast_anchor = self.workbench.image_view
        self.stack.addWidget(self.workbench)
        self.stack.addWidget(self.records)
        self.stack.addWidget(self.settings_page)
        lay.addWidget(self.stack, 1)
        lay.addWidget(self._build_footer())

        # ---- signals
        self.workbench.statusChanged.connect(self._on_workbench_status)
        self.workbench.recordAvailableChanged.connect(self._on_record_available)
        self.workbench.recordingChanged.connect(self._on_recording_changed)
        self.workbench.sessionsChanged.connect(self._on_sessions_changed)
        self.records.sessionsChanged.connect(self._on_sessions_changed)
        self.settings_page.settingsChanged.connect(self._on_settings_changed)

        # ---- shortcuts
        self._shortcuts: List[QShortcut] = []
        for idx in range(len(PAGES)):
            sc = QShortcut(QKeySequence(f"Ctrl+{idx + 1}"), self)
            sc.activated.connect(lambda i=idx: self.go_page(i))
            self._shortcuts.append(sc)
        sc_lock = QShortcut(QKeySequence("Ctrl+L"), self)
        sc_lock.activated.connect(self._request_lock)
        self._shortcuts.append(sc_lock)
        sc_quit = QShortcut(QKeySequence("Ctrl+Q"), self)
        sc_quit.activated.connect(self.quitRequested.emit)
        self._shortcuts.append(sc_quit)

        # ---- clocks / initial state
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._update_clock)
        self._clock_timer.start()
        self._update_clock()

        self._sync_record_button()
        self._set_page_checked(0)
        self._update_footer(self._status)
        QTimer.singleShot(0, self._start_workbench)

    # ================================================================== #
    # Construction
    # ================================================================== #
    def _build_header(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("HeaderBar")
        bar.setFixedHeight(52)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 0, 14, 0)
        lay.setSpacing(10)

        lay.addWidget(BrandMark(28), 0, Qt.AlignVCenter)
        word = QLabel("FRAMEK")
        word.setObjectName("Wordmark")
        lay.addWidget(word, 0, Qt.AlignVCenter)
        cap = QLabel(APP_NAME_CN)
        cap.setObjectName("Muted")
        lay.addWidget(cap, 0, Qt.AlignVCenter)

        sep = QFrame()
        sep.setObjectName("VLine")
        sep.setFixedSize(1, 22)
        lay.addSpacing(8)
        lay.addWidget(sep, 0, Qt.AlignVCenter)
        lay.addSpacing(8)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self.nav_buttons: List[QPushButton] = []
        for idx, (_, label) in enumerate(PAGES):
            b = QPushButton(label)
            b.setObjectName("NavTab")
            b.setCheckable(True)
            b.setFixedHeight(32)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setToolTip(f"{label}  ·  Ctrl+{idx + 1}")
            b.clicked.connect(lambda checked=False, i=idx: self.go_page(i))
            self._nav_group.addButton(b, idx)
            self.nav_buttons.append(b)
            lay.addWidget(b, 0, Qt.AlignVCenter)
        lay.addStretch(1)

        self.btn_record = QPushButton("● 开始记录")
        self.btn_record.setObjectName("RecordBtn")
        self.btn_record.setProperty("recording", "false")
        self.btn_record.setFixedHeight(34)
        self.btn_record.setMinimumWidth(148)
        self.btn_record.setCursor(Qt.PointingHandCursor)
        self.btn_record.setFocusPolicy(Qt.NoFocus)
        self.btn_record.clicked.connect(self._on_record_clicked)
        lay.addWidget(self.btn_record, 0, Qt.AlignVCenter)

        # clock block
        clock_box = QWidget()
        clock_box.setObjectName("Transparent")
        clock_box.setMinimumWidth(104)
        cl = QVBoxLayout(clock_box)
        cl.setContentsMargins(8, 0, 8, 0)
        cl.setSpacing(0)
        self.lbl_clock_time = QLabel("--:--:--")
        self.lbl_clock_time.setObjectName("ClockTime")
        self.lbl_clock_time.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lbl_clock_date = QLabel("")
        self.lbl_clock_date.setObjectName("ClockDate")
        self.lbl_clock_date.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        cl.addStretch(1)
        cl.addWidget(self.lbl_clock_time)
        cl.addWidget(self.lbl_clock_date)
        cl.addStretch(1)
        lay.addWidget(clock_box, 0, Qt.AlignVCenter)

        self.btn_lock = QPushButton("锁定")
        self.btn_lock.setObjectName("IconBtn")
        self.btn_lock.setFixedHeight(32)
        self.btn_lock.setCursor(Qt.PointingHandCursor)
        self.btn_lock.setFocusPolicy(Qt.NoFocus)
        self.btn_lock.setToolTip("立即锁定（Ctrl+L）：正在记录时仅隐藏界面回到锁屏，实验在后台继续采集、写入数据与快照；未记录时关闭相机流并释放设备")
        self.btn_lock.clicked.connect(self._request_lock)
        lay.addWidget(self.btn_lock, 0, Qt.AlignVCenter)
        return bar

    def _build_footer(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("FooterBar")
        bar.setFixedHeight(30)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 0, 16, 0)
        lay.setSpacing(12)

        self.dot_state = StatusDot(theme.TEXT_3, pulsing=False)
        self.dot_state.setFixedSize(16, 16)
        lay.addWidget(self.dot_state, 0, Qt.AlignVCenter)
        self.f_state = QLabel("未连接")
        self.f_state.setObjectName("FooterText")
        self.f_state.setFixedWidth(68)
        lay.addWidget(self.f_state, 0, Qt.AlignVCenter)
        self.f_device = QLabel("在「工作台」选择输入源")
        self.f_device.setObjectName("FooterText")
        self.f_device.setMinimumWidth(160)
        self.f_device.setMaximumWidth(330)
        lay.addWidget(self.f_device, 0, Qt.AlignVCenter)

        sep = QLabel("│")
        sep.setStyleSheet("color: #1B2C3E; font-size: 11px;")
        lay.addWidget(sep, 0, Qt.AlignVCenter)

        self.f_fps = QLabel("FPS —")
        self.f_fps.setObjectName("FooterMono")
        self.f_fps.setFixedWidth(88)
        lay.addWidget(self.f_fps, 0, Qt.AlignVCenter)
        self.f_mbps = QLabel("吞吐 —")
        self.f_mbps.setObjectName("FooterMono")
        self.f_mbps.setFixedWidth(126)
        lay.addWidget(self.f_mbps, 0, Qt.AlignVCenter)
        self.f_lost = QLabel("丢帧 0")
        self.f_lost.setObjectName("FooterMono")
        self.f_lost.setFixedWidth(72)
        lay.addWidget(self.f_lost, 0, Qt.AlignVCenter)

        sep2 = QLabel("│")
        sep2.setStyleSheet("color: #1B2C3E; font-size: 11px;")
        lay.addWidget(sep2, 0, Qt.AlignVCenter)

        self.f_measure = QLabel("测量 —")
        self.f_measure.setObjectName("FooterText")
        self.f_measure.setStyleSheet(f"color: {theme.TEXT_3}; font-size: 11px; font-weight: 600;")
        lay.addWidget(self.f_measure, 0, Qt.AlignVCenter)
        self.f_sim = QLabel("")
        self.f_sim.setObjectName("Pill")
        self.f_sim.setProperty("tone", "warn")
        self.f_sim.setText("合成演示 · 非实测")
        self.f_sim.setFixedHeight(18)
        self.f_sim.setStyleSheet("font-size: 10px; padding: 1px 7px;")
        self.f_sim.hide()
        lay.addWidget(self.f_sim, 0, Qt.AlignVCenter)
        lay.addStretch(1)

        self.f_countdown = QLabel("自动锁定 —")
        self.f_countdown.setObjectName("FooterText")
        lay.addWidget(self.f_countdown, 0, Qt.AlignVCenter)
        return bar

    # ================================================================== #
    # Lifecycle / controller API
    # ================================================================== #
    def _start_workbench(self) -> None:
        try:
            self.workbench.startup(self._prefer_source)
        except Exception as e:
            toast(self, "error", "初始化失败", str(e), 4200)

    def shutdown(self, note: str = "应用退出") -> None:
        """Flush pending settings and stop all acquisition/recording threads."""
        for t in (self._clock_timer,):
            try:
                t.stop()
            except Exception:
                pass
        try:
            self.settings_page.flush_settings()
        except Exception:
            pass
        try:
            self.workbench.shutdown(note)
        except Exception:
            pass

    def prepare_forced_close(self, note: str = "应用退出") -> None:
        self.shutdown(note)
        self._force_close = True

    def set_lock_countdown(self, seconds: Optional[float]) -> None:
        if seconds is None:
            self.f_countdown.setText("自动锁定 —")
            self.f_countdown.setStyleSheet("")
            return
        sec = max(0, int(round(seconds)))
        m, s = divmod(sec, 60)
        self.f_countdown.setText(f"自动锁定 {m:02d}:{s:02d}")
        if sec <= 60:
            self.f_countdown.setStyleSheet(f"color: {theme.AMBER}; font-size: 11px; font-weight: 600;")
        else:
            self.f_countdown.setStyleSheet("")

    # ================================================================== #
    # Header / footer actions
    # ================================================================== #
    def _set_page_checked(self, idx: int) -> None:
        btn = self._nav_group.button(idx)
        if btn is not None:
            btn.setChecked(True)

    def go_page(self, idx: int) -> None:
        if idx < 0 or idx >= self.stack.count():
            return
        if self._current_page == 2 and idx != 2:
            try:
                self.settings_page.flush_settings()
            except Exception:
                pass
        if idx == 2:
            self.settings_page.reload()
        self._current_page = idx
        self.stack.setCurrentIndex(idx)
        self._set_page_checked(idx)
        if idx == 1:
            self._sessions_dirty = False
            try:
                self.records.refresh(keep_selection=True)
            except Exception:
                pass
        if idx == 0:
            try:
                self.workbench.image_view.setFocus(Qt.OtherFocusReason)
            except Exception:
                pass

    def _request_lock(self) -> None:
        self.lockRequested.emit()

    def _on_record_clicked(self) -> None:
        try:
            self.workbench.toggle_recording()
        except Exception as e:
            toast(self, "error", "记录操作失败", str(e), 3600)

    def _update_clock(self) -> None:
        now = time.localtime()
        self.lbl_clock_time.setText(time.strftime("%H:%M:%S", now))
        wd = "一二三四五六日"[now.tm_wday]
        self.lbl_clock_date.setText(time.strftime("%m月%d日", now) + f"  周{wd}")

    # ================================================================== #
    # Workbench / settings signal handlers
    # ================================================================== #
    def _on_workbench_status(self, st: Dict[str, Any]) -> None:
        self._status = dict(st or {})
        self._update_footer(self._status)

    def _elide(self, text: str, width: int) -> str:
        try:
            return self.f_device.fontMetrics().elidedText(text, Qt.ElideRight, width)
        except Exception:
            return text

    def _update_footer(self, st: Dict[str, Any]) -> None:
        state = str(st.get("state") or "disconnected")
        device = str(st.get("device") or "")
        sim = bool(st.get("simulated"))
        streaming = state == "streaming"
        if state == "streaming":
            state_txt = "演示取流" if sim else "取流中"
            color, pulse = (theme.AMBER if sim else theme.ACCENT), True
        elif state == "connecting":
            state_txt, color, pulse = "连接中", theme.AMBER, True
        elif state == "starting":
            state_txt, color, pulse = "启动中", theme.AMBER, True
        elif state == "paused":
            state_txt, color, pulse = "已暂停", theme.AMBER, False
        else:
            state_txt, color, pulse = "未连接", theme.TEXT_3, False
        self.dot_state.set_state(color, pulsing=pulse)
        self.f_state.setText(state_txt)
        if device:
            txt = device
            if streaming and sim and "合成" not in txt and "演示" not in txt:
                txt += "  ·  合成演示"
            self._last_device_text = txt
            self.f_device.setText(self._elide(txt, 320))
            self.f_device.setToolTip(txt)
        else:
            self._last_device_text = ""
            self.f_device.setText("在「工作台」选择输入源")
            self.f_device.setToolTip("")
        self.f_sim.setVisible(bool(streaming and sim))

        if streaming:
            self.f_fps.setText(f"FPS {float(st.get('fps', 0.0) or 0.0):5.1f}")
            self.f_mbps.setText(f"吞吐 {float(st.get('mbps', 0.0) or 0.0):6.1f} MB/s")
            self.f_lost.setText(f"丢帧 {int(st.get('lost', 0) or 0)}")
        else:
            self.f_fps.setText("FPS —")
            self.f_mbps.setText("吞吐 —")
            self.f_lost.setText(f"丢帧 {int(st.get('lost', 0) or 0)}")

        measure = str(st.get("measure") or "idle")
        mmap = {
            "locked": ("边缘锁定", theme.ACCENT_HI),
            "unlocked": ("未锁定", theme.AMBER),
            "waiting": ("等待锁定", theme.TEXT_2),
            "off": ("测量轨已关闭", theme.TEXT_3),
            "idle": ("测量 —", theme.TEXT_3),
        }
        mtxt, mcol = mmap.get(measure, ("测量 —", theme.TEXT_3))
        self.f_measure.setText(mtxt)
        self.f_measure.setStyleSheet(f"color: {mcol}; font-size: 11px; font-weight: 600;")

    def _on_record_available(self, avail: bool) -> None:
        self._record_avail = bool(avail)
        self._sync_record_button()

    def _on_recording_changed(self, recording: bool, elapsed: float) -> None:
        self._recording = bool(recording)
        self._rec_elapsed = max(0.0, float(elapsed or 0.0))
        self._sync_record_button()

    def _sync_record_button(self) -> None:
        b = self.btn_record
        if self._recording:
            b.setText(f"■ 停止记录  {fmt_clock(self._rec_elapsed)}")
            b.setProperty("recording", "true")
            b.setEnabled(True)
            b.setToolTip("停止当前记录并保存会话（CSV、事件、快照与元数据）")
        else:
            b.setText("● 开始记录")
            b.setProperty("recording", "false")
            b.setEnabled(bool(self._record_avail))
            if self._record_avail:
                b.setToolTip("开始一个带事件标记、自动快照与 CSV 时序的新会话")
            else:
                b.setToolTip("请先在「工作台」连接输入源并开始取流，等待测量轨建立后再记录")
        theme.repolish(b)

    def _on_sessions_changed(self) -> None:
        self._sessions_dirty = True
        if self._current_page == 1:
            self._sessions_dirty = False
            try:
                self.records.refresh(keep_selection=True)
            except Exception:
                pass

    def _on_settings_changed(self) -> None:
        try:
            self.workbench.apply_settings()
        except Exception:
            pass

    # ================================================================== #
    # Qt events
    # ================================================================== #
    def closeEvent(self, event) -> None:
        if self._force_close:
            event.accept()
            return
        # Closing the main window always returns to the PIN gate instead of
        # leaving acquisition or the application running unlocked.
        event.ignore()
        self.closeRequested.emit()

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence("Ctrl+Q")):
            self.quitRequested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._last_device_text:
            self.f_device.setText(self._elide(self._last_device_text, self.f_device.width() if self.f_device.width() > 80 else 320))
