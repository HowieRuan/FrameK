# -*- coding: utf-8 -*-
"""Workbench page: input → acquisition → live measurement → evidence recording.

This is the operational heart of FrameK.  It owns the capture worker, the
analysis timer, the virtual micrometer state, the live trend and the session
writer.  All hardware access is delegated to :class:`CaptureWorker` so the GUI
thread never touches vendor SDK objects.
"""
from __future__ import annotations

import html
import math
import sys
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QImage
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from .. import __version__, theme
from ..analysis import (AXIS_H, AXIS_V, EdgeResult, Rail, detect_edges,
                        follow_edges, make_rail, profile_for_rail, rail_from_config,
                        rail_to_config, reacquire_edges, snap_edges)
from ..cameras import BACKEND_LABELS, scan_sources
from ..cameras.base import CameraError, CameraSource, FramePacket, friendly_error
from ..cameras.worker import CaptureWorker, DeviceScanner
from ..paths import DEFAULT_RAIL, sessions_dir
from ..session import SessionWriter, save_gray_png
from ..widgets import (Card, ParamSlider, Pill, Segmented, SelectButton,
                       StatusDot, ValueRow, divider, field_label, make_switch,
                       muted, toast)
from .dialogs import StartSessionDialog, confirm, get_text
from .image_view import ImageView
from .plot_views import HistogramView, ProfileView
from .trend import TrendPlot

ANALYSIS_ALPHA = 0.25
EVENT_PRESETS = [
    ("开始溶胀", "标记溶胀起始点（自动保存快照）"),
    ("溶胀平衡", "标记达到溶胀平衡（自动保存快照）"),
    ("溶液更换", "标记溶液更换 / 介质切换（自动保存快照）"),
    ("异常干扰", "标记振动、气泡、照明变化等干扰（自动保存快照）"),
]
LOCK_RATE_WINDOW_S = 5.0

# Windows SetThreadExecutionState flags: keep the system awake (the display may
# still power off) while a recording session is running, so an unattended or
# background-recorded experiment is not paused by the OS going to sleep.
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def _keep_system_awake(on: bool) -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if on else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags))
    except Exception:
        pass


def fmt_clock(sec: float) -> str:
    sec = int(max(0.0, float(sec)))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def build_lut(lo: int, hi: int) -> np.ndarray:
    """Display-only linear stretch LUT: [lo, hi] -> [0, 255]."""
    lo = max(0, min(254, int(lo)))
    hi = max(lo + 1, min(255, int(hi)))
    x = np.arange(256, dtype=np.float32)
    y = np.clip((x - lo) * 255.0 / float(hi - lo), 0.0, 255.0)
    return y.astype(np.uint8)


def _robust_levels(hist: np.ndarray, low_frac: float = 0.004, high_frac: float = 0.996) -> Tuple[int, int]:
    """Pick display black/white points from the frame histogram (0.4 % / 99.6 %)."""
    cdf = np.cumsum(hist.astype(np.float64))
    total = float(cdf[-1]) if cdf.size else 0.0
    if total <= 0:
        return 0, 255
    lo = int(np.searchsorted(cdf, total * low_frac, side="left"))
    hi = int(np.searchsorted(cdf, total * high_frac, side="left"))
    lo = max(0, min(255, lo))
    hi = max(0, min(255, hi))
    if hi - lo < 8:
        mid = (lo + hi) // 2
        lo = max(0, mid - 4)
        hi = min(255, lo + 8)
        lo = max(0, hi - 8)
    return int(lo), int(hi)


class WorkbenchPage(QWidget):
    recordingChanged = Signal(bool, float)      # recording, elapsed seconds
    recordAvailableChanged = Signal(bool)
    statusChanged = Signal(dict)
    sessionsChanged = Signal()

    def __init__(self, settings: Dict[str, Any], save_settings_cb, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("RootPage")
        self.settings = settings
        self._save_settings = save_settings_cb

        # -- source / connection state
        self.sources: List[CameraSource] = []
        self._scan_status: List[Dict[str, Any]] = []
        self._selected_key: str = ""
        self._scanner: Optional[DeviceScanner] = None
        self._worker: Optional[CaptureWorker] = None
        self._active_source: Optional[CameraSource] = None
        self._prefer_key: Optional[str] = None
        self._auto_attempted: bool = False
        self._info: Dict[str, Any] = {}
        self._state: Dict[str, Any] = {}
        self._caps: Dict[str, Any] = {}
        self._has: Dict[str, bool] = {}
        self._connected = False
        self._connecting = False
        self._want_stream = False
        self._streaming = False
        self._stats: Dict[str, Any] = {}
        self._roi_items: List[Tuple[str, str]] = []

        # -- measurement state
        self._rail: Optional[Rail] = None
        self._rail_size: Tuple[int, int] = (0, 0)
        self._res: Optional[EdgeResult] = None
        self._last_seq = -1
        self._last_gray: Optional[np.ndarray] = None
        self._last_hist: Optional[np.ndarray] = None
        self._last_mean: float = 0.0
        self._last_lo, self._last_hi = 0, 255
        self._base_px: Optional[float] = None
        self._base_auto: bool = True
        self._lock_ok = 0
        self._lock_total = 0
        self._lock_clock: Deque[Tuple[float, int]] = deque(maxlen=1200)  # (t, locked) for rolling rate
        self._chart_t0 = time.monotonic()
        self._chart_dirty = False
        self._syncing = False
        self._syncing_rail = False
        self._rail_ui_on = False
        self._miss_frames = 0
        self._last_auto_threshold = 0.0
        self._persist_geom_pending = False
        self._persist_params_pending = False
        self._last_geom_edit = True
        self._last_measure_state = ""
        self._pending_params: Dict[str, Any] = {}
        self._fps_mode_guard_until = 0.0
        self._syncing_roi = False
        self._enhance = bool(settings.get("display_enhance", True))
        self._curr_swell: Optional[float] = None
        self._curr_width: Optional[float] = None
        self._curr_mm: Optional[float] = None

        # -- recording state
        self._session: Optional[SessionWriter] = None
        self._rec_t0 = 0.0
        self._rec_name = ""
        self._next_snap_t = 0.0
        self._recent_events: List[Dict[str, Any]] = []

        # -- timers
        self._persist_timer = QTimer(self)
        self._persist_timer.setSingleShot(True)
        self._persist_timer.setInterval(320)
        self._persist_timer.timeout.connect(self._persist_rail_now)

        self._param_timer = QTimer(self)
        self._param_timer.setSingleShot(True)
        self._param_timer.setInterval(140)
        self._param_timer.timeout.connect(self._flush_params)

        rate = float(settings.get("analysis_rate_hz", 10.0) or 10.0)
        rate = min(30.0, max(2.0, rate))
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(max(25, int(round(1000.0 / rate))))
        self._tick_timer.timeout.connect(self._on_tick)
        self._tick_timer.start()

        self._chart_timer = QTimer(self)
        self._chart_timer.setInterval(230)
        self._chart_timer.timeout.connect(self._on_chart_timer)
        self._chart_timer.start()

        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(500)
        self._rec_timer.timeout.connect(self._on_rec_timer)

        self._build_ui()
        self._apply_initial_ui()

    # ================================================================== #
    # UI construction
    # ================================================================== #
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # -------- left column (scrollable controls)
        left_scroll = QScrollArea()
        left_scroll.setObjectName("PanelScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left_scroll.setFixedWidth(322)
        left_w = QWidget()
        left_w.setObjectName("Transparent")
        ll = QVBoxLayout(left_w)
        ll.setContentsMargins(0, 0, 8, 0)
        ll.setSpacing(10)
        ll.addWidget(self._build_source_card())
        ll.addWidget(self._build_capture_card())
        ll.addWidget(self._build_rail_card())
        ll.addStretch(1)
        left_scroll.setWidget(left_w)
        root.addWidget(left_scroll)

        # -------- centre column (image + profile/histogram)
        centre = QWidget()
        centre.setObjectName("Transparent")
        cl = QVBoxLayout(centre)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(10)
        frame = QFrame()
        frame.setObjectName("ImageFrame")
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(0, 0, 0, 0)
        self.image_view = ImageView()
        self.image_view.set_enhance(self._enhance)
        self.image_view.railEdited.connect(self._on_rail_edited)
        self.image_view.drawModeChanged.connect(self._on_draw_mode)
        self.image_view.enhanceToggled.connect(self._on_enhance_toggled)
        fl.addWidget(self.image_view)
        cl.addWidget(frame, 1)

        pc = Card(margins=(14, 9, 14, 9), spacing=6)
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(8)
        bar = QFrame()
        bar.setObjectName("AccentBar")
        bar.setFixedSize(3, 12)
        hdr.addWidget(bar)
        title = QLabel("灰度剖面")
        title.setObjectName("CardTitle")
        hdr.addWidget(title)
        legend = QLabel('<span style="color:#6FE9D8;">━</span> 灰度&nbsp;&nbsp;'
                        '<span style="color:#A78BFA;">┅</span> 梯度&nbsp;&nbsp;'
                        '<span style="color:#F4B740;">▮</span> 搜索窗&nbsp;&nbsp;'
                        '<span style="color:#FFD166;">┃</span> 边缘')
        legend.setObjectName("Muted")
        legend.setTextFormat(Qt.RichText)
        hdr.addWidget(legend)
        hdr.addStretch(1)
        hint = QLabel("测量带内均值 · 梯度亚像素拟合")
        hint.setObjectName("Muted")
        hdr.addWidget(hint)
        pc.body.addLayout(hdr)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)
        self.profile_view = ProfileView()
        self.hist_view = HistogramView()
        body.addWidget(self.profile_view, 5)
        body.addWidget(self.hist_view, 2)
        pc.body.addLayout(body)
        cl.addWidget(pc, 0)
        root.addWidget(centre, 1)

        # -------- right column (readout + trend + events)
        right = QWidget()
        right.setObjectName("Transparent")
        right.setFixedWidth(376)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(10)

        # readout card
        rc = Card(margins=(16, 11, 16, 12), spacing=5)
        self.pill_meas = Pill("未开始", "muted")
        rc.add_header("实时测量", self.pill_meas)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.lbl_width = QLabel("—")
        self.lbl_width.setObjectName("BigValue")
        self.lbl_unit = QLabel("px")
        self.lbl_unit.setObjectName("BigUnit")
        row.addWidget(self.lbl_width)
        row.addWidget(self.lbl_unit, 0, Qt.AlignBottom)
        row.addStretch(1)
        self.btn_base = QPushButton("设基准")
        self.btn_base.setObjectName("GhostBtn")
        self.btn_base.setFixedHeight(30)
        self.btn_base.setCursor(Qt.PointingHandCursor)
        self.btn_base.setToolTip("把当前宽度设为基线（宽度变化百分比以此为 0 %）")
        self.btn_base.clicked.connect(self._on_base_clicked)
        row.addWidget(self.btn_base, 0, Qt.AlignBottom)
        rc.body.addLayout(row)
        self.lbl_edges = QLabel("等待画面")
        self.lbl_edges.setObjectName("Mono")
        rc.body.addWidget(self.lbl_edges)
        srow = QHBoxLayout()
        srow.setContentsMargins(0, 0, 0, 0)
        srow.setSpacing(6)
        self.lbl_swell = QLabel("—")
        self.lbl_swell.setObjectName("DeltaValue")
        self.lbl_swell_cap = QLabel("相对基线")
        self.lbl_swell_cap.setObjectName("Muted")
        srow.addWidget(self.lbl_swell)
        srow.addWidget(self.lbl_swell_cap, 0, Qt.AlignBottom)
        srow.addStretch(1)
        self.btn_clear_base = QPushButton("清除基准")
        self.btn_clear_base.setObjectName("LinkBtn")
        self.btn_clear_base.setCursor(Qt.PointingHandCursor)
        self.btn_clear_base.setToolTip("清除基线；下次开始记录或重新取流前不会自动重设")
        self.btn_clear_base.setEnabled(False)
        self.btn_clear_base.clicked.connect(self._on_clear_base_clicked)
        srow.addWidget(self.btn_clear_base, 0, Qt.AlignVCenter)
        rc.body.addLayout(srow)
        self.lbl_base = QLabel("尚未设置基线")
        self.lbl_base.setObjectName("Muted")
        rc.body.addWidget(self.lbl_base)
        tiles = QHBoxLayout()
        tiles.setContentsMargins(0, 2, 0, 0)
        tiles.setSpacing(7)
        self.tile_lock = self._make_tile("锁定率", "—")
        self.tile_gray = self._make_tile("灰度均值", "—")
        self.tile_grad = self._make_tile("最小梯度", "—")
        for t in (self.tile_lock, self.tile_gray, self.tile_grad):
            tiles.addWidget(t, 1)
        rc.body.addLayout(tiles)
        rl.addWidget(rc)

        # trend card
        tc = Card(margins=(14, 10, 10, 9), spacing=5)
        self.seg_metric = Segmented([("pct", "溶胀率"), ("px", "宽度"), ("mm", "毫米")])
        self.seg_metric.setFixedWidth(168)
        self.seg_metric.set_current("pct")
        self.seg_metric.changed.connect(self._on_metric_changed)
        tc.add_header("溶胀趋势", self.seg_metric)
        trow = QHBoxLayout()
        trow.setContentsMargins(0, 0, 0, 0)
        trow.setSpacing(8)
        wl = QLabel("时间窗")
        wl.setObjectName("Muted")
        trow.addWidget(wl)
        self.seg_window = Segmented([("60", "60 s"), ("300", "5 min"), ("0", "全部")])
        self.seg_window.setFixedWidth(170)
        self.seg_window.changed.connect(self._on_window_changed)
        trow.addWidget(self.seg_window)
        trow.addStretch(1)
        tc.body.addLayout(trow)
        self.trend = TrendPlot(live=True)
        self.trend.set_metric("pct")
        tc.body.addWidget(self.trend, 1)
        rl.addWidget(tc, 1)

        # events card
        ec = Card(margins=(14, 10, 14, 11), spacing=8)
        ec.add_header("事件与快照", caption="随记录写入证据链")
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        self._event_buttons: List[QPushButton] = []
        for i, (txt, tip) in enumerate(EVENT_PRESETS):
            b = self._event_btn(txt, tip, "EventBtn")
            b.clicked.connect(lambda checked=False, lbl=txt: self._add_preset_event(lbl))
            grid.addWidget(b, i // 3, i % 3)
            self._event_buttons.append(b)
        b_custom = self._event_btn("自定义…", "输入自定义事件说明（自动保存快照）", "EventBtn")
        b_custom.clicked.connect(self._custom_event)
        grid.addWidget(b_custom, 1, 1)
        self._event_buttons.append(b_custom)
        b_snap = self._event_btn("保存快照", "保存当前原始灰度帧；记录中同时写入会话快照目录", "EventBtn", tone="snap")
        b_snap.clicked.connect(self._on_snapshot_clicked)
        grid.addWidget(b_snap, 1, 2)
        self._event_buttons.append(b_snap)
        ec.body.addLayout(grid)
        self.recent_box = QVBoxLayout()
        self.recent_box.setContentsMargins(0, 0, 0, 0)
        self.recent_box.setSpacing(3)
        ec.body.addLayout(self.recent_box)
        rl.addWidget(ec, 0)
        root.addWidget(right)

    def _make_tile(self, key: str, val: str) -> QFrame:
        f = QFrame()
        f.setObjectName("Tile")
        lay = QVBoxLayout(f)
        lay.setContentsMargins(9, 5, 9, 6)
        lay.setSpacing(1)
        k = QLabel(key)
        k.setObjectName("MetricKey")
        v = QLabel(val)
        v.setObjectName("MetricVal")
        lay.addWidget(k)
        lay.addWidget(v)
        f._value_label = v  # type: ignore[attr-defined]
        return f

    def _event_btn(self, text: str, tip: str, obj: str, tone: str = "") -> QPushButton:
        b = QPushButton(text)
        b.setObjectName(obj)
        if tone:
            b.setProperty("tone", tone)
        b.setFixedHeight(30)
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)
        b.setToolTip(tip)
        return b

    def _build_source_card(self) -> Card:
        card = Card(margins=(16, 12, 16, 14), spacing=8)
        self.src_pill = Pill("待机", "muted")
        card.add_header("输入源", self.src_pill)
        self.src_select = SelectButton("未发现输入源")
        self.src_select.setToolTip("选择工业相机、USB 视频设备、图像/视频文件或合成演示")
        self.src_select.changed.connect(self._on_source_selected)
        card.body.addWidget(self.src_select)
        self.row_model = ValueRow("设备", "—")
        self.row_serial = ValueRow("序列号", "—", mono=True)
        self.row_channel = ValueRow("通道", "—")
        card.body.addWidget(self.row_model)
        card.body.addWidget(self.row_serial)
        card.body.addWidget(self.row_channel)
        row = QHBoxLayout()
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(8)
        self.btn_scan = QPushButton("扫描设备")
        self.btn_scan.setObjectName("GhostBtn")
        self.btn_scan.setMinimumHeight(34)
        self.btn_scan.setCursor(Qt.PointingHandCursor)
        self.btn_scan.setToolTip("扫描所有已安装的相机后端（大恒 / 海康 / 通用 GenTL / UVC）；扫描在后台进行")
        self.btn_scan.clicked.connect(self._scan)
        row.addWidget(self.btn_scan, 1)
        self.btn_connect = QPushButton("连接并开始")
        self.btn_connect.setObjectName("AccentBtn")
        self.btn_connect.setMinimumHeight(34)
        self.btn_connect.setCursor(Qt.PointingHandCursor)
        self.btn_connect.setToolTip("打开所选输入源并自动开始取流")
        self.btn_connect.clicked.connect(self._on_connect_clicked)
        row.addWidget(self.btn_connect, 2)
        card.body.addLayout(row)
        self.btn_open_file = QPushButton("打开图像 / 视频文件…")
        self.btn_open_file.setObjectName("LinkBtn")
        self.btn_open_file.setCursor(Qt.PointingHandCursor)
        self.btn_open_file.setFocusPolicy(Qt.NoFocus)
        self.btn_open_file.setToolTip("离线回放：把单张图像（PNG / JPG / TIFF）或视频当作输入源，用于方法验证与复现分析")
        self.btn_open_file.clicked.connect(self._open_media_file)
        card.body.addWidget(self.btn_open_file, 0, Qt.AlignRight)
        return card

    def _open_media_file(self) -> None:
        if self._session is not None:
            toast(self.window(), "warn", "正在记录", "请先停止当前记录，再打开其他图像或视频文件。", 3000)
            return
        start = str(self.settings.get("media_dir") or Path.home())
        path, _ = QFileDialog.getOpenFileName(
            self, "打开图像或视频文件", start,
            "图像 / 视频 (*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp *.mp4 *.avi *.mov *.mkv *.wmv);;所有文件 (*)")
        if not path:
            return
        from ..cameras.opencv_backend import media_source
        src = media_source(path)
        if src is None:
            toast(self.window(), "warn", "不支持的格式",
                  "请选择常见图像（PNG / JPG / BMP / TIFF / WebP）或视频（MP4 / AVI / MOV / MKV / WMV）。", 3600)
            return
        self.settings["media_dir"] = str(Path(path).parent)
        # Keep at most one media file in the list and refresh its display info.
        self.sources = [s for s in self.sources if s.backend != "file"] + [src]
        self._selected_key = src.key
        self._populate_sources(src.key)
        self._update_source_meta()
        self._idle_source_pill()
        self._emit_status()
        self._connect_source(src)

    def _build_capture_card(self) -> Card:
        card = Card(margins=(16, 12, 16, 12), spacing=7)
        self.stream_pill = Pill("未连接", "muted")
        card.add_header("采集与相机", self.stream_pill)
        self.btn_stream = QPushButton("开始取流")
        self.btn_stream.setObjectName("AccentBtn")
        self.btn_stream.setFixedHeight(34)
        self.btn_stream.setCursor(Qt.PointingHandCursor)
        self.btn_stream.setToolTip("开始 / 停止实时取流")
        self.btn_stream.clicked.connect(self._toggle_stream)
        card.body.addWidget(self.btn_stream)

        self.exposure_ps = ParamSlider("曝光", 8.0, 1_000_000.0, 1.0, 0, " µs", log=True, inline=True)
        self.exposure_ps.setToolTip("曝光时间 ExposureTime（微秒，对数滑尺）")
        self.exposure_ps.valueChanged.connect(lambda v: self._queue_param("ExposureTime", float(v)))
        card.body.addWidget(self.exposure_ps)

        self.gain_ps = ParamSlider("增益", 0.0, 16.0, 0.1, 1, " dB", inline=True)
        self.gain_ps.setToolTip("模拟增益 Gain（dB）")
        self.gain_ps.valueChanged.connect(lambda v: self._queue_param("Gain", float(v)))
        card.body.addWidget(self.gain_ps)

        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 1, 0, 0)
        mode_row.setSpacing(6)
        ml = field_label("限帧模式")
        ml.setToolTip("开启：按指定帧率上限取流；关闭：以链路与曝光允许的最高帧率运行")
        mode_row.addWidget(ml)
        mode_row.addStretch(1)
        self.sw_fps_mode = make_switch(False)
        self.sw_fps_mode.setOnText("开")
        self.sw_fps_mode.setOffText("关")
        self.sw_fps_mode.setToolTip("AcquisitionFrameRateMode：开 = 限帧生效；关 = 最高帧率")
        self.sw_fps_mode.checkedChanged.connect(self._on_fps_mode_changed)
        mode_row.addWidget(self.sw_fps_mode)
        card.body.addLayout(mode_row)

        self.fps_ps = ParamSlider("帧率", 0.1, 150.0, 0.1, 1, " fps", inline=True)
        self.fps_ps.setToolTip("帧率上限 AcquisitionFrameRate（需开启限帧模式）")
        self.fps_ps.valueChanged.connect(lambda v: self._queue_param("AcquisitionFrameRate", float(v)))
        card.body.addWidget(self.fps_ps)

        self.tput_ps = ParamSlider("带宽", 35.0, 400.0, 1.0, 0, " MB/s", inline=True)
        self.tput_ps.setToolTip("设备链路带宽上限 DeviceLinkThroughputLimit（MB/s）")
        self.tput_ps.valueChanged.connect(lambda v: self._queue_param("DeviceLinkThroughputLimit", float(v)))
        card.body.addWidget(self.tput_ps)

        roi_row = QHBoxLayout()
        roi_row.setContentsMargins(0, 1, 0, 0)
        roi_row.setSpacing(6)
        rl = field_label("ROI 区域")
        rl.setToolTip("改变相机的采集窗口尺寸（Width × Height）；提高帧率、减小文件体积，测量轨按比例自适应")
        roi_row.addWidget(rl)
        roi_row.addStretch(1)
        self.roi_select = SelectButton("—")
        self.roi_select.setFixedWidth(196)
        self.roi_select.setMinimumHeight(32)
        self.roi_select.changed.connect(self._on_roi_changed)
        roi_row.addWidget(self.roi_select)
        card.body.addLayout(roi_row)
        return card

    def _build_rail_card(self) -> Card:
        card = Card(margins=(16, 12, 16, 12), spacing=8)
        card.add_header("测量轨 · 虚拟千分尺", caption="自跟踪")
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        l1 = field_label("方向")
        l1.setFixedWidth(54)
        row.addWidget(l1)
        self.seg_axis = Segmented([(AXIS_H, "水平 · 量宽"), (AXIS_V, "垂直 · 量高")])
        self.seg_axis.changed.connect(self._on_axis_changed)
        row.addWidget(self.seg_axis, 1)
        card.body.addLayout(row)
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.setSpacing(6)
        l2 = field_label("对比")
        l2.setFixedWidth(54)
        l2.setToolTip("自动：逐帧比较暗样品 / 亮样品两种假设并选用更强的一对；也可手动指定")
        row2.addWidget(l2)
        self.seg_polarity = Segmented([("auto", "自动"), ("dark", "暗样品"), ("bright", "亮样品")])
        self.seg_polarity.changed.connect(self._on_polarity_changed)
        row2.addWidget(self.seg_polarity, 1)
        card.body.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setContentsMargins(0, 0, 0, 0)
        row3.setSpacing(6)
        l3 = field_label("捕捉")
        l3.setFixedWidth(54)
        l3.setToolTip("自动捕捉：每帧在搜索窗内自动寻找边缘并测量（默认）。\n固定卡尺：不做边缘检测，宽度就是两条把手之间的距离")
        row3.addWidget(l3)
        self.seg_detect = Segmented([("auto", "自动捕捉"), ("fixed", "固定卡尺")])
        self.seg_detect.setToolTip("自动捕捉：每帧自动寻边，适合会随溶胀 / 收缩移动的边界\n固定卡尺：不检测边缘，宽度 = 两把手间距，适合对准已知刻度或纯手动量取")
        self.seg_detect.changed.connect(self._on_detect_changed)
        row3.addWidget(self.seg_detect, 1)
        card.body.addLayout(row3)

        row4 = QHBoxLayout()
        row4.setContentsMargins(0, 0, 0, 0)
        row4.setSpacing(6)
        l4 = field_label("阈值")
        l4.setFixedWidth(54)
        l4.setToolTip("自动阈值：按当前帧梯度剖面的噪声水平（4 × MAD）实时计算，无需调参\n手动阈值：使用下方「手动阈值」数值作为最小边缘梯度")
        row4.addWidget(l4)
        self.seg_threshold = Segmented([("auto", "自动阈值"), ("manual", "手动阈值")])
        self.seg_threshold.setToolTip("自动阈值：随噪声 / 照明自适应（推荐，先试它）\n手动阈值：切到「手动阈值」后，用下方滑尺 / 数字框自行指定最小梯度")
        self.seg_threshold.changed.connect(self._on_threshold_mode_changed)
        row4.addWidget(self.seg_threshold, 1)
        card.body.addLayout(row4)

        trow = QHBoxLayout()
        trow.setContentsMargins(0, 1, 0, 1)
        trow.setSpacing(6)
        al = field_label("启用测量")
        trow.addWidget(al)
        self.sw_rail_enabled = make_switch(True)
        self.sw_rail_enabled.setToolTip("关闭后保留测量轨位置，但暂停边缘检测与宽度读数")
        self.sw_rail_enabled.checkedChanged.connect(self._on_rail_enabled_changed)
        trow.addWidget(self.sw_rail_enabled)
        trow.addSpacing(10)
        tl = field_label("自动跟随")
        tl.setToolTip("锁定后平滑移动搜索窗，跟随大幅溶胀 / 收缩的边缘")
        trow.addWidget(tl)
        self.sw_rail_track = make_switch(True)
        self.sw_rail_track.setToolTip("自动跟随：检测有效时让测量轨的搜索窗中心平滑跟踪边缘位置")
        self.sw_rail_track.checkedChanged.connect(self._on_rail_track_changed)
        trow.addWidget(self.sw_rail_track)
        trow.addStretch(1)
        card.body.addLayout(trow)

        self.band_ps = ParamSlider("测量带", 8.0, 1024.0, 2.0, 0, " px", value=80.0, inline=True)
        self.band_ps.setToolTip("测量带宽度（像素）：带内取均值得到灰度剖面；也可在画面中拖动测量带上下边缘")
        self.band_ps.valueChanged.connect(lambda v: self._on_rail_param("band", float(v)))
        card.body.addWidget(self.band_ps)
        self.search_ps = ParamSlider("搜索窗", 4.0, 120.0, 1.0, 0, " px", value=24.0, inline=True)
        self.search_ps.setToolTip("搜索半径（像素）：在把手两侧多大范围内寻找边缘")
        self.search_ps.valueChanged.connect(lambda v: self._on_rail_param("search", float(v)))
        card.body.addWidget(self.search_ps)
        self.smooth_ps = ParamSlider("平滑", 0.0, 6.0, 0.1, 1, " px", value=1.5, inline=True)
        self.smooth_ps.setToolTip("灰度剖面的高斯平滑 σ（像素）；噪声大时适当增大")
        self.smooth_ps.valueChanged.connect(lambda v: self._on_rail_param("smooth", float(v)))
        card.body.addWidget(self.smooth_ps)
        self.min_strength_ps = ParamSlider("手动阈值", 0.1, 50.0, 0.1, 2, "", value=1.0, inline=True)
        self.min_strength_ps.setToolTip("手动阈值：边缘有效所需的最小灰度梯度（灰度/像素）。阈值模式为「自动阈值」时此处只读显示当前自动阈值")
        self.min_strength_ps.valueChanged.connect(lambda v: self._on_rail_param("min_strength", float(v)))
        card.body.addWidget(self.min_strength_ps)

        self.lbl_rail_info = QLabel("")
        self.lbl_rail_info.setObjectName("Muted")
        self.lbl_rail_info.setWordWrap(True)
        self.lbl_rail_info.setStyleSheet("font-size: 11px;")
        card.body.addWidget(self.lbl_rail_info)

        brow = QHBoxLayout()
        brow.setContentsMargins(0, 2, 0, 0)
        brow.setSpacing(8)
        self.btn_auto_locate = QPushButton("自动寻边")
        self.btn_auto_locate.setObjectName("GhostBtn")
        self.btn_auto_locate.setMinimumHeight(32)
        self.btn_auto_locate.setCursor(Qt.PointingHandCursor)
        self.btn_auto_locate.setToolTip("在当前画面的测量带内自动寻找最强的一对边界（按当前对比模式），并把两条把手吸附过去；之后再自动捕捉或固定卡尺都可以")
        self.btn_auto_locate.clicked.connect(self._on_auto_locate_clicked)
        brow.addWidget(self.btn_auto_locate, 2)
        self.btn_redraw = QPushButton("重画")
        self.btn_redraw.setObjectName("GhostBtn")
        self.btn_redraw.setCheckable(True)
        self.btn_redraw.setMinimumHeight(32)
        self.btn_redraw.setCursor(Qt.PointingHandCursor)
        self.btn_redraw.setToolTip("激活后在画面中按住拖动，直接画出新的测量区间（Esc 取消）")
        self.btn_redraw.clicked.connect(self._on_redraw_clicked)
        brow.addWidget(self.btn_redraw, 2)
        self.btn_rail_reset = QPushButton("重置")
        self.btn_rail_reset.setObjectName("GhostBtn")
        self.btn_rail_reset.setMinimumHeight(32)
        self.btn_rail_reset.setCursor(Qt.PointingHandCursor)
        self.btn_rail_reset.setToolTip("把测量轨恢复到画面中央的默认位置与尺寸")
        self.btn_rail_reset.clicked.connect(self._on_rail_reset)
        brow.addWidget(self.btn_rail_reset, 1)
        card.body.addLayout(brow)
        return card

    def _apply_initial_ui(self) -> None:
        self.image_view.clear_frame("未连接输入设备",
                                    "在左侧选择输入源并点击「连接并开始」，或选择“合成演示”体验完整流程")
        self._set_capture_enabled(False)
        self._set_rail_enabled(False)
        self.roi_select.setEnabled(False)
        self.btn_stream.setEnabled(False)
        self.btn_stream.setText("开始取流")
        self._set_event_buttons_enabled(False)
        self._refresh_recent()
        self._update_base_ui()
        self.trend.set_px_per_mm(float(self.settings.get("px_per_mm", 0.0) or 0.0))
        self.image_view.set_px_per_mm(float(self.settings.get("px_per_mm", 0.0) or 0.0))

    # ================================================================== #
    # Device scanning & source selection
    # ================================================================== #
    def startup(self, prefer_key: Optional[str] = None) -> None:
        self._prefer_key = prefer_key or None
        self._auto_attempted = False
        self._scan()

    def _scan(self) -> None:
        if self._scanner is not None and self._scanner.isRunning():
            return
        skip: Tuple[str, ...] = ()
        if self._worker is not None and self._active_source is not None:
            skip = (self._active_source.backend,)
        sc = DeviceScanner(skip)
        self._scanner = sc
        sc.scanned.connect(lambda sources, status, sc=sc: self._on_scanned(sc, sources, status))
        self.btn_scan.setEnabled(False)
        self.btn_scan.setText("扫描中…")
        if not self._connected and not self._connecting:
            self.src_pill.set("扫描中", "info")
        sc.start()

    def _on_scanned(self, sc, sources: List[CameraSource], status: List[Dict[str, Any]]) -> None:
        if sc is not self._scanner:
            return
        self._scanner = None
        try:
            sc.deleteLater()
        except Exception:
            pass
        self.btn_scan.setEnabled(True)
        self.btn_scan.setText("刷新设备" if self._worker is not None else "扫描设备")
        sources = list(sources or [])
        # The active backend is skipped during a scan; keep its device visible.
        if self._worker is not None and self._active_source is not None:
            if all(s.key != self._active_source.key for s in sources):
                sources = [self._active_source] + sources
        self.sources = sources
        self._scan_status = list(status or [])
        keys = [s.key for s in sources]
        desired = self._selected_key if self._selected_key in keys else None
        if desired is None:
            last = str(self.settings.get("last_source") or "")
            if self._prefer_key and self._prefer_key in keys:
                desired = self._prefer_key
            elif last and last in keys:
                desired = last
            else:
                real = [s for s in sources if not s.simulated and s.kind in ("camera", "uvc")]
                desired = real[0].key if real else None
        self._populate_sources(desired or "")
        self._update_source_meta()
        if not self._connected and not self._connecting:
            self._idle_source_pill()
        self._emit_status()

        if self._worker is None and not self._auto_attempted:
            target: Optional[CameraSource] = None
            if self._prefer_key:
                self._auto_attempted = True
                for s in sources:
                    if s.key == self._prefer_key:
                        target = s
                        break
                if target is None:
                    toast(self.window(), "info", "上次使用的输入源不在线",
                          "已列出当前可用设备，请重新选择后连接。", 3200)
            elif not str(self.settings.get("last_source") or ""):
                # Fresh start: auto-connect the first real device.  The synthetic
                # demo is only ever used when the operator picks it explicitly.
                self._auto_attempted = True
                for s in sources:
                    if not s.simulated and s.kind in ("camera", "uvc"):
                        target = s
                        break
            self._prefer_key = None
            if target is not None:
                QTimer.singleShot(0, lambda t=target: self._maybe_auto_connect(t))

    def _maybe_auto_connect(self, target: CameraSource) -> None:
        if self._worker is not None:
            return
        if not any(s.key == target.key for s in self.sources):
            return
        self._selected_key = target.key
        self.src_select.set_current(target.key)
        self._connect_source(target)

    def _populate_sources(self, current_key: str) -> None:
        items: List[Tuple[str, str]] = []
        for s in self.sources:
            extra = "" if s.simulated or not s.detail else f"  ·  {s.detail}"
            label = s.label + extra
            items.append((s.key, label))
        self.src_select.set_items(items, current_key if current_key else None)
        self._selected_key = self.src_select.current() or ""

    def _source_by_key(self, key: str) -> Optional[CameraSource]:
        for s in self.sources:
            if s.key == key:
                return s
        return None

    def _idle_source_pill(self) -> None:
        if self._worker is not None:
            return
        real = [s for s in self.sources if not s.simulated]
        if not self.sources:
            self.src_pill.set("未发现设备", "warn")
        elif real:
            self.src_pill.set(f"{len(real)} 台设备", "muted")
        else:
            self.src_pill.set("仅演示可用", "warn")

    def _channel_text(self, info: Dict[str, Any]) -> str:
        backend = str(info.get("backend") or "")
        label = BACKEND_LABELS.get(backend, backend or "未知")
        if info.get("simulated"):
            return "合成演示 · 非实测数据"
        if backend == "file":
            return "媒体文件回放"
        if backend == "opencv":
            return f"{label} · UVC"
        return f"{label} · 相机"

    def _update_source_meta(self) -> None:
        if self._connected and self._info:
            info = self._info
            model = str(info.get("model") or info.get("label") or "—")
            vendor = str(info.get("vendor") or "")
            if vendor and vendor.lower() not in model.lower() and not info.get("simulated"):
                model = f"{vendor} {model}"
            self.row_model.set(model)
            self.row_serial.set(str(info.get("serial") or "—"))
            self.row_channel.set(self._channel_text(info))
            return
        src = self._source_by_key(self._selected_key)
        if src is not None:
            self.row_model.set(src.model or src.label or "—")
            self.row_serial.set(src.serial or "—")
            self.row_channel.set(src.detail or BACKEND_LABELS.get(src.backend, src.backend))
        else:
            self.row_model.set("—")
            self.row_serial.set("—")
            self.row_channel.set("—")

    def _is_sim(self) -> bool:
        return bool(self._info.get("simulated") or (self._active_source is not None and self._active_source.simulated))

    def _hud_tag(self) -> str:
        info = self._info
        model = str(info.get("model") or info.get("label") or "")
        backend = str(info.get("backend") or "")
        if info.get("simulated"):
            return "SIMULATED · 合成演示（非实测）"
        if backend == "file":
            return f"FILE · {model}"
        if backend == "opencv":
            return f"UVC · {model}"
        return f"LIVE · {model}" if model else "LIVE"

    def _on_source_selected(self, key: str) -> None:
        src = self._source_by_key(key)
        if src is None:
            return
        prev = self._selected_key
        self._selected_key = key
        if self._worker is not None:
            if self._active_source is None or key != self._active_source.key:
                self._connect_source(src)          # switching input reconnects
            return
        if key != prev:
            self._update_source_meta()
            self._idle_source_pill()
            self._emit_status()

    def _set_btn(self, btn: QPushButton, obj_name: str) -> None:
        if btn.objectName() != obj_name:
            btn.setObjectName(obj_name)
            theme.repolish(btn)

    # ================================================================== #
    # Connect / disconnect
    # ================================================================== #
    def _on_connect_clicked(self) -> None:
        if self._worker is not None:
            self._disconnect("手动断开")
            return
        src = self._source_by_key(self._selected_key)
        if src is None:
            toast(self.window(), "warn", "未选择输入源", "请先点击「扫描设备」并选择一个输入源。", 2800)
            return
        self._connect_source(src)

    def _connect_source(self, src: CameraSource) -> None:
        if self._worker is not None:
            self._disconnect("切换输入源")
        self._info = {}
        self._state = {}
        self._caps = {}
        self._stats = {}
        self._rail = None
        self._rail_size = (0, 0)
        self._res = None
        self._last_seq = -1
        self._last_gray = None
        self._last_hist = None
        self._base_px = None
        self._base_auto = True
        self._miss_frames = 0
        self._last_auto_threshold = 0.0
        self._lock_ok = 0
        self._lock_total = 0
        self._lock_clock = deque(maxlen=1200)
        self._curr_swell = None
        self._curr_width = None
        self._curr_mm = None
        self._pending_params.clear()
        self._param_timer.stop()
        self._recent_events = []
        self._refresh_recent()
        self._chart_t0 = time.monotonic()
        self.trend.reset(clear_events=True)
        self.trend.set_baseline(None)
        self._last_measure_state = ""
        self.profile_view.clear()
        self.hist_view.clear()
        self._reset_readout_ui()
        self._selected_key = src.key
        self.src_select.set_current(src.key)
        self._update_source_meta()
        self._update_base_ui()
        self.src_pill.set("连接中", "info")
        self.stream_pill.set("连接中", "info")

        w = CaptureWorker(src)
        w.opened.connect(lambda d, w=w: self._on_opened(w, d))
        w.failed.connect(lambda msg, w=w: self._on_open_failed(w, msg))
        w.stream_failed.connect(lambda msg, w=w: self._on_stream_failed(w, msg))
        w.state_changed.connect(lambda st, w=w: self._on_state(w, st))
        w.stats.connect(lambda st, w=w: self._on_stats(w, st))
        w.params_failed.connect(lambda msg, w=w: self._on_params_failed(w, msg))
        self._worker = w
        self._active_source = src
        self._connecting = True
        self._connected = False
        self._want_stream = False
        self._streaming = False

        self.btn_connect.setEnabled(True)
        self._set_btn(self.btn_connect, "GhostBtn")
        self.btn_connect.setText("取消连接")
        self.btn_scan.setEnabled(False)
        self.btn_stream.setEnabled(False)
        self.btn_stream.setText("开始取流")
        self._set_btn(self.btn_stream, "AccentBtn")
        self._set_capture_enabled(False)
        self._set_rail_enabled(False)
        self.roi_select.set_items([], None)
        self.roi_select.setEnabled(False)
        self._set_event_buttons_enabled(False)
        self.btn_base.setEnabled(False)
        self.btn_clear_base.setEnabled(False)
        self.image_view.set_draw_armed(False)
        self.btn_redraw.setChecked(False)
        self.image_view.set_measurement(None, None)
        self.image_view.set_source_tag("")
        self.image_view.clear_frame("正在连接输入源…", f"{src.label} · {src.detail}", "loading")
        self._emit_status()
        self._emit_record_avail()
        w.start()

    def _on_open_failed(self, w: CaptureWorker, msg: str) -> None:
        if w is not self._worker:
            return
        self._worker = None
        try:
            w.deleteLater()
        except Exception:
            pass
        self._connecting = False
        self._connected = False
        self._active_source = None
        self._info = {}
        self.btn_connect.setEnabled(True)
        self._set_btn(self.btn_connect, "AccentBtn")
        self.btn_connect.setText("连接并开始")
        self.btn_scan.setEnabled(True)
        self.btn_scan.setText("扫描设备")
        self.src_pill.set("连接失败", "bad")
        self.stream_pill.set("未连接", "muted")
        self._update_source_meta()
        self._reset_readout_ui()
        self._update_base_ui()
        self.image_view.clear_frame("连接失败", msg)
        toast(self.window(), "error", "无法打开输入源", msg, 5200)
        self._emit_status()
        self._emit_record_avail()

    def _on_opened(self, w: CaptureWorker, d: Dict[str, Any]) -> None:
        if w is not self._worker:
            return
        self._connecting = False
        self._connected = True
        self._info = dict(d.get("info") or {})
        self._state = dict(d.get("state") or {})
        self._caps = dict(d.get("caps") or {})
        src = self._active_source
        sim = bool(self._info.get("simulated"))
        if src is not None:
            self._selected_key = src.key
        self.btn_connect.setEnabled(True)
        self._set_btn(self.btn_connect, "GhostBtn")
        self.btn_connect.setText("断开连接")
        self.btn_scan.setEnabled(True)
        self.btn_scan.setText("刷新设备")
        self.src_pill.set("演示 · 非实测" if sim else "已连接", "warn" if sim else "ok")
        self._update_source_meta()
        self._setup_capture_controls(self._state, self._caps)
        self._setup_rail_from_settings(self._state)
        self.image_view.set_enhance(self._enhance)
        self.image_view.set_source_tag(self._hud_tag(), sim)
        self.image_view.clear_frame("正在启动取流…", "等待首帧画面与测量数据", "loading")
        self._reset_readout_ui()
        self._set_rail_enabled(True)
        self._update_base_ui()
        if src is not None:
            self.settings["last_source"] = src.key
            self._save_settings()
        self._start_stream()
        vendor = str(self._info.get("vendor") or "")
        model = str(self._info.get("model") or "")
        name = (f"{vendor} {model}".strip()) if vendor and vendor.lower() not in model.lower() else model
        toast(self.window(), "ok", "已连接输入源", name or (src.label if src else ""), 2200)
        self._emit_status()
        self._emit_record_avail()

    def _on_state(self, w: CaptureWorker, st: Dict[str, Any]) -> None:
        if w is not self._worker or not st:
            return
        self._state.update(st)
        skip = set(self._pending_params.keys())
        if time.monotonic() < self._fps_mode_guard_until:
            skip.add("AcquisitionFrameRateMode")
        self._sync_capture_controls(self._state, skip)

    def _on_params_failed(self, w: CaptureWorker, msg: str) -> None:
        if w is not self._worker:
            return
        toast(self.window(), "warn", "参数未生效", msg, 3600)

    def _on_stream_failed(self, w: CaptureWorker, msg: str) -> None:
        if w is not self._worker:
            return
        if self._session is not None:
            self._stop_recording("取流中断", silent=True)
        self._want_stream = False
        self._streaming = False
        self.stream_pill.set("取流中断", "bad")
        self.btn_stream.setText("开始取流")
        self._set_btn(self.btn_stream, "AccentBtn")
        self.btn_stream.setEnabled(self._connected)
        self.image_view.set_measurement(None, None)
        self.image_view.clear_frame("取流中断", msg)
        self.profile_view.clear()
        self.hist_view.clear()
        self._reset_readout_ui()
        toast(self.window(), "error", "取流中断", msg, 5200)
        self._emit_status()
        self._emit_record_avail()

    def _disconnect(self, note: str = "断开连接") -> None:
        if self._session is not None:
            self._stop_recording(note or "断开连接", silent=True)
        self._connecting = False
        self._connected = False
        self._want_stream = False
        self._streaming = False
        w = self._worker
        self._worker = None
        if w is not None:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                w.request_stop()
                if not w.wait(6000):
                    w.requestInterruption()
                    w.wait(3000)
            except Exception:
                pass
            finally:
                QApplication.restoreOverrideCursor()
            try:
                w.deleteLater()
            except Exception:
                pass
        self._active_source = None
        self._info = {}
        self._state = {}
        self._caps = {}
        self._stats = {}
        self._has = {}
        self._rail = None
        self._rail_size = (0, 0)
        self._res = None
        self._last_seq = -1
        self._last_gray = None
        self._last_hist = None
        self._base_px = None
        self._base_auto = True
        self._miss_frames = 0
        self._lock_ok = 0
        self._lock_total = 0
        self._lock_clock = deque(maxlen=1200)
        self._curr_swell = None
        self._curr_width = None
        self._curr_mm = None
        self._pending_params.clear()
        self._param_timer.stop()
        self._recent_events = []
        self._refresh_recent()
        self.btn_connect.setEnabled(True)
        self._set_btn(self.btn_connect, "AccentBtn")
        self.btn_connect.setText("连接并开始")
        self.btn_scan.setEnabled(True)
        self.btn_scan.setText("扫描设备")
        self.btn_stream.setEnabled(False)
        self.btn_stream.setText("开始取流")
        self._set_btn(self.btn_stream, "AccentBtn")
        self.stream_pill.set("未连接", "muted")
        self.src_pill.set("待机", "muted")
        self._set_capture_enabled(False)
        self._set_rail_enabled(False)
        self.roi_select.set_items([], None)
        self.roi_select.setEnabled(False)
        self._set_event_buttons_enabled(False)
        self.image_view.set_draw_armed(False)
        self.btn_redraw.setChecked(False)
        self.image_view.set_source_tag("")
        self.image_view.set_measurement(None, None)
        self.image_view.clear_frame("未连接输入设备",
                                    "在左侧选择输入源并点击「连接并开始」，或选择“合成演示”体验完整流程")
        self.profile_view.clear()
        self.hist_view.clear()
        self.trend.reset(clear_events=True)
        self.trend.set_baseline(None)
        self._update_source_meta()
        self._reset_readout_ui()
        self._update_base_ui()
        self._idle_source_pill()
        self._emit_status()
        self._emit_record_avail()

    # ================================================================== #
    # Capture controls
    # ================================================================== #
    def _caps_range(self, caps: Dict[str, Any], key: str) -> Optional[Tuple[float, float, float]]:
        r = caps.get(key)
        if not r or len(r) < 2:
            return None
        try:
            return float(r[0]), float(r[1]), float(r[2] if len(r) > 2 else 0.0)
        except Exception:
            return None

    def _setup_capture_controls(self, state: Dict[str, Any], caps: Dict[str, Any]) -> None:
        self._has = {}

        def clamp(v: Any, lo: float, hi: float, default: float) -> float:
            try:
                x = float(v)
                if not math.isfinite(x):
                    x = default
            except Exception:
                x = default
            return min(hi, max(lo, x))

        exp = self._caps_range(caps, "exposure_us")
        self._has["exposure_us"] = exp is not None
        if exp is not None:
            lo, hi, inc = exp
            lo = max(1.0, lo)
            hi = max(lo + 1.0, hi)
            step = inc if inc > 0 else (1.0 if hi > 100.0 else 0.1)
            val = clamp(state.get("ExposureTime"), lo, hi, min(hi, max(lo, 10000.0)))
            self.exposure_ps.set_bounds(lo, hi, step, val)
            self.exposure_ps.set_tooltip(f"曝光时间 ExposureTime（µs，对数滑尺） · 范围 {lo:g}–{hi:g}")
        gain = self._caps_range(caps, "gain_db")
        self._has["gain_db"] = gain is not None
        if gain is not None:
            lo, hi, inc = gain
            hi = max(lo + 0.1, hi)
            step = inc if inc > 0 else 0.1
            val = clamp(state.get("Gain"), lo, hi, lo)
            self.gain_ps.set_bounds(lo, hi, step, val)
            self.gain_ps.set_tooltip(f"模拟增益 Gain（dB） · 范围 {lo:g}–{hi:g}")
        fps = self._caps_range(caps, "fps")
        self._has["fps"] = fps is not None
        if fps is not None:
            lo, hi, inc = fps
            lo = max(0.1, lo)
            hi = min(max(hi, lo + 1.0), 1000.0)
            step = inc if inc > 0 else 0.1
            val = clamp(state.get("AcquisitionFrameRate"), lo, hi, min(hi, max(lo, 30.0)))
            self.fps_ps.set_bounds(lo, hi, step, val)
            self.fps_ps.set_tooltip(f"帧率上限 AcquisitionFrameRate（fps） · 范围 {lo:g}–{hi:g}，需开启限帧模式")
        tput = self._caps_range(caps, "throughput")
        self._has["throughput"] = tput is not None
        if tput is not None:
            lo, hi, inc = tput
            lo_m = max(1.0, lo / 1e6)
            hi_m = max(lo_m + 1.0, hi / 1e6)
            step = max(1.0, (inc if inc > 0 else 1e6) / 1e6)
            try:
                raw = float(state.get("DeviceLinkThroughputLimit", lo))
            except Exception:
                raw = lo
            val = clamp(raw / 1e6, lo_m, hi_m, lo_m)
            self.tput_ps.set_bounds(lo_m, hi_m, step, val)
            self.tput_ps.set_tooltip(f"设备链路带宽上限 DeviceLinkThroughputLimit（MB/s） · 范围 {lo_m:g}–{hi_m:g}")
        self._has["fps_mode"] = bool(caps.get("fps_mode")) and state.get("AcquisitionFrameRateMode") is not None
        self._roi_items = self._compute_roi_items(caps)
        self._sync_capture_controls(state)
        self._set_capture_enabled(True)

    def _compute_roi_items(self, caps: Dict[str, Any]) -> List[Tuple[str, str]]:
        w = self._caps_range(caps, "width")
        h = self._caps_range(caps, "height")
        if w is None or h is None:
            return []
        wlo, whi, winc = w
        hlo, hhi, hinc = h
        winc = max(1.0, winc or 1.0)
        hinc = max(1.0, hinc or 1.0)
        out: List[Tuple[str, str]] = []
        for frac in (1.0, 0.75, 0.5, 0.25):
            ww = int(max(wlo, math.floor((whi * frac) / winc) * winc))
            hh = int(max(hlo, math.floor((hhi * frac) / hinc) * hinc))
            key = f"{ww}x{hh}"
            if any(k == key for k, _ in out):
                continue
            pct = int(round(frac * 100))
            label = f"{ww}×{hh}  ·  {'全幅 100%' if frac == 1.0 else f'{pct}%'}"
            out.append((key, label))
        return out

    def _refresh_roi_select(self, w: int, h: int) -> None:
        if w <= 0 or h <= 0:
            self.roi_select.set_items([], None)
            self.roi_select.setEnabled(False)
            return
        items = list(self._roi_items)
        cur = f"{w}x{h}"
        if all(k != cur for k, _ in items):
            items = [(cur, f"{w}×{h}  ·  当前")] + items
        self.roi_select.set_items(items, cur)
        self.roi_select.setEnabled(bool(self._connected and items))

    def _sync_capture_controls(self, state: Dict[str, Any], skip: Optional[set] = None) -> None:
        skip = skip or set()
        self._syncing = True
        try:
            if self._has.get("exposure_us") and "ExposureTime" not in skip and state.get("ExposureTime") is not None:
                self.exposure_ps.set_value(float(state["ExposureTime"]))
            if self._has.get("gain_db") and "Gain" not in skip and state.get("Gain") is not None:
                self.gain_ps.set_value(float(state["Gain"]))
            if self._has.get("fps") and "AcquisitionFrameRate" not in skip and state.get("AcquisitionFrameRate") is not None:
                self.fps_ps.set_value(float(state["AcquisitionFrameRate"]))
            if self._has.get("throughput") and "DeviceLinkThroughputLimit" not in skip and state.get("DeviceLinkThroughputLimit") is not None:
                self.tput_ps.set_value(float(state["DeviceLinkThroughputLimit"]) / 1e6)
            if self._has.get("fps_mode") and "AcquisitionFrameRateMode" not in skip and state.get("AcquisitionFrameRateMode") is not None:
                self.sw_fps_mode.setChecked(int(state.get("AcquisitionFrameRateMode") or 0) == 1)
            self.fps_ps.set_ui_enabled(bool(self._connected and self._has.get("fps") and self._has.get("fps_mode")
                                            and self.sw_fps_mode.isChecked()))
            if self._has.get("width") and self._has.get("height"):
                try:
                    w = int(state.get("Width") or 0)
                    h = int(state.get("Height") or 0)
                except Exception:
                    w = h = 0
                if w > 0 and h > 0:
                    self._refresh_roi_select(w, h)
        finally:
            self._syncing = False

    def _set_capture_enabled(self, on: bool) -> None:
        self._syncing = True
        try:
            has = self._has if on else {}
            self.exposure_ps.set_ui_enabled(bool(on and has.get("exposure_us")))
            self.gain_ps.set_ui_enabled(bool(on and has.get("gain_db")))
            self.tput_ps.set_ui_enabled(bool(on and has.get("throughput")))
            self.sw_fps_mode.setEnabled(bool(on and has.get("fps_mode")))
            self.fps_ps.set_ui_enabled(bool(on and has.get("fps") and has.get("fps_mode") and self.sw_fps_mode.isChecked()))
            if not on:
                self.roi_select.setEnabled(False)
        finally:
            self._syncing = False

    def _set_rail_enabled(self, on: bool) -> None:
        """Remember whether a rail may be edited (connected) and apply control states."""
        self._rail_ui_on = bool(on)
        self._refresh_rail_mode()

    def _refresh_rail_mode(self) -> None:
        """Enable / disable rail controls according to connection, capture mode and threshold mode."""
        rail = self._rail
        base = bool(getattr(self, "_rail_ui_on", False))
        if rail is None:
            return
        on = bool(base and rail.enabled)
        det = bool(on and rail.detect)
        try:
            self.sw_rail_enabled.setEnabled(base)
            self.seg_axis.setEnabled(base)
            self.btn_rail_reset.setEnabled(base)
            self.seg_detect.setEnabled(on)
            self.btn_redraw.setEnabled(on)
            self.btn_auto_locate.setEnabled(bool(on and self._connected))
            self.sw_rail_track.setEnabled(det)
            self.seg_polarity.setEnabled(det)
            self.seg_threshold.setEnabled(det)
            self.band_ps.set_ui_enabled(on)
            self.search_ps.set_ui_enabled(det)
            self.smooth_ps.set_ui_enabled(det)
            self.min_strength_ps.set_ui_enabled(bool(det and not rail.auto_threshold))
            if not rail.auto_threshold:
                self.min_strength_ps.set_tooltip("手动阈值：可拖动滑尺或直接输入数值；低于该梯度的边缘判为未锁定")
            else:
                self.min_strength_ps.set_tooltip("自动阈值（只读显示）：按当前帧梯度噪声 4 × MAD 实时估算；切到「手动阈值」后可自行输入")
        except Exception:
            pass

    def _queue_param(self, name: str, value: Any) -> None:
        if self._syncing or not self._connected or self._worker is None:
            return
        self._pending_params[name] = value
        self._param_timer.start()

    def _flush_params(self) -> None:
        if not self._pending_params or self._worker is None or not self._connected:
            self._pending_params.clear()
            return
        params = dict(self._pending_params)
        self._pending_params.clear()
        self._worker.enqueue("set", params)

    def _on_fps_mode_changed(self, checked: bool) -> None:
        if self._syncing:
            return
        self.fps_ps.set_ui_enabled(bool(self._connected and self._has.get("fps") and checked))
        if not self._connected or self._worker is None:
            return
        self._fps_mode_guard_until = time.monotonic() + 0.9
        self._pending_params.pop("AcquisitionFrameRateMode", None)
        self._worker.enqueue("set", {"AcquisitionFrameRateMode": 1 if checked else 0})

    def _on_roi_changed(self, key: str) -> None:
        if self._syncing or not self._connected or self._worker is None or not key:
            return
        try:
            w, h = (int(x) for x in str(key).split("x"))
        except Exception:
            return
        if (w, h) == self._rail_size:
            return
        self.stream_pill.set("调整 ROI…", "info")
        self._worker.enqueue("set_roi", {"width": w, "height": h})

    def _toggle_stream(self) -> None:
        if not self._connected or self._worker is None:
            return
        if self._want_stream:
            self._stop_stream()
        else:
            self._start_stream()

    def _start_stream(self) -> None:
        if not self._connected or self._worker is None:
            return
        self._want_stream = True
        self._lock_ok = 0
        self._lock_total = 0
        self._lock_clock = deque(maxlen=1200)
        self._res = None
        self._last_measure_state = ""
        self._worker.enqueue("start")
        self.btn_stream.setText("停止取流")
        self._set_btn(self.btn_stream, "GhostBtn")
        self.stream_pill.set("启动中", "info")
        if self._last_gray is None:
            self.image_view.clear_frame("正在启动取流…", "等待首帧画面与测量数据", "loading")
        self._emit_status()
        self._emit_record_avail()

    def _stop_stream(self) -> None:
        if self._worker is None:
            return
        if self._session is not None:
            self._stop_recording("停止取流", silent=True)
        self._want_stream = False
        self._worker.enqueue("stop")
        self.btn_stream.setText("开始取流")
        self._set_btn(self.btn_stream, "AccentBtn")
        self.stream_pill.set("停止中…", "muted")
        self._emit_status()
        self._emit_record_avail()

    def _on_stats(self, w: CaptureWorker, st: Dict[str, Any]) -> None:
        if w is not self._worker:
            return
        self._stats = dict(st or {})
        streaming = bool(self._stats.get("streaming"))
        if streaming:
            if not self._streaming:
                self._streaming = True
                self.stream_pill.set("演示取流中" if self._is_sim() else "取流中", "warn" if self._is_sim() else "ok")
                self.btn_stream.setText("停止取流")
                self._set_btn(self.btn_stream, "GhostBtn")
            self.btn_stream.setEnabled(True)
        else:
            if self._streaming:
                self._enter_paused()
            elif self._want_stream:
                self.stream_pill.set("启动中", "info")
            elif self._connected and self._stats and ("received" in self._stats):
                if self.stream_pill.property("tone") != "bad":
                    self.stream_pill.set("已暂停", "warn")
        self._emit_status()
        self._emit_record_avail()

    def _enter_paused(self) -> None:
        self._streaming = False
        self.stream_pill.set("已暂停", "warn")
        self.btn_stream.setText("开始取流")
        self._set_btn(self.btn_stream, "AccentBtn")
        self._res = None
        self._last_measure_state = ""
        self._lock_ok = 0
        self._lock_total = 0
        self._lock_clock = deque(maxlen=1200)
        self.image_view.set_measurement(None, None)
        self.image_view.clear_frame("画面已暂停", "点击「开始取流」或按空格键继续。")
        self.profile_view.clear()
        self.hist_view.clear()
        self._reset_readout_ui()
        self._curr_swell = None
        self._curr_width = None
        self._curr_mm = None
        self._emit_record_avail()

    def _emit_status(self) -> None:
        if self._worker is None:
            state = "disconnected"
        elif self._connecting:
            state = "connecting"
        elif self._streaming:
            state = "streaming"
        elif self._want_stream:
            state = "starting"
        elif self._connected:
            state = "paused"
        else:
            state = "disconnected"
        src = self._active_source
        info = self._info
        st = self._stats or {}
        if not self._connected or self._rail is None:
            measure = "idle"
        elif not self._rail.enabled:
            measure = "off"
        elif self._res is not None and self._res.ok:
            measure = "locked"
        elif self._res is not None:
            measure = "unlocked"
        else:
            measure = "waiting"
        self._last_measure_state = measure
        rec = self._session is not None
        self.statusChanged.emit({
            "state": state,
            "device": str(info.get("label") or (src.label if src else "")),
            "mode": str(info.get("backend") or (src.backend if src else "")),
            "simulated": self._is_sim(),
            "fps": float(st.get("fps", 0.0) or 0.0),
            "mbps": float(st.get("throughput_mbps", 0.0) or 0.0),
            "lost": int(st.get("lost", 0) or 0),
            "received": int(st.get("received", 0) or 0),
            "measure": measure,
            "recording": rec,
            "rec_elapsed": self.recording_elapsed() if rec else 0.0,
            "auto_base": bool(self._base_auto),
        })

    def _record_available(self) -> bool:
        return bool(self._connected and self._streaming and self._worker is not None
                    and self._rail is not None and self._session is None)

    def _emit_record_avail(self) -> None:
        # Recording stays available while a session is active so the header
        # button can be used to stop it.
        avail = self._record_available() or self._session is not None
        if getattr(self, "_last_rec_avail", None) != avail:
            self._last_rec_avail = avail
            self.recordAvailableChanged.emit(avail)

    # ================================================================== #
    # Public lifecycle / settings API
    # ================================================================== #
    def shutdown(self, note: str = "应用退出") -> None:
        """Stop timers, recording, scanner and capture thread (idempotent)."""
        for t in (self._tick_timer, self._chart_timer, self._rec_timer, self._persist_timer, self._param_timer):
            try:
                t.stop()
            except Exception:
                pass
        try:
            if self._session is not None:
                self._stop_recording(note, silent=True)
        except Exception:
            pass
        sc = self._scanner
        self._scanner = None
        if sc is not None:
            try:
                if sc.isRunning():
                    sc.wait(12000)
            except Exception:
                pass
        try:
            self._disconnect(note)
        except Exception:
            pass

    def apply_settings(self) -> None:
        """Re-read live-adjustable settings (rate, calibration, enhancement, snapshot)."""
        rate = float(self.settings.get("analysis_rate_hz", 10.0) or 10.0)
        rate = min(30.0, max(2.0, rate))
        self._tick_timer.setInterval(max(25, int(round(1000.0 / rate))))
        try:
            self._chart_timer.setInterval(max(180, int(round(1000.0 / rate))))
        except Exception:
            pass
        ppm = float(self.settings.get("px_per_mm", 0.0) or 0.0)
        self.trend.set_px_per_mm(ppm)
        self.image_view.set_px_per_mm(ppm)
        want_enh = bool(self.settings.get("display_enhance", True))
        if self.image_view.enhance_enabled() != want_enh:
            self.image_view.set_enhance(want_enh)
        if self._session is not None:
            try:
                self._session.update_meta(analysis_rate_hz=rate, px_per_mm=ppm,
                                          snapshot_interval_s=float(self.settings.get("snapshot_interval_s", 0.0) or 0.0),
                                          baseline_px=self._base_px,
                                          baseline_mode=("auto" if self._base_auto else "manual") if self._base_px is not None else "none")
            except Exception:
                pass
        self._update_base_ui()
        self.trend.refresh()

    def is_recording(self) -> bool:
        return self._session is not None

    def recording_elapsed(self) -> float:
        if self._session is None:
            return 0.0
        return max(0.0, time.monotonic() - self._rec_t0)

    def toggle_recording(self) -> None:
        if self._session is not None:
            self._stop_recording("手动停止")
            return
        self._request_start_recording()

    def _request_start_recording(self) -> None:
        if self._session is not None:
            return
        if not self._record_available() or self._worker is None or not self._connected:
            toast(self.window(), "warn", "暂时无法开始记录",
                  "请先连接输入源并开始取流，等待测量轨建立后再记录。", 3200)
            return
        default_name = "session_" + datetime.now().strftime("%Y%m%d_%H%M")
        base = sessions_dir(self.settings)
        dlg = StartSessionDialog(self.window(), default_name, str(base))
        try:
            res = dlg.exec()
            name, note = dlg.values() if res == QDialog.Accepted else ("", "")
        finally:
            dlg.deleteLater()
        if not name:
            return
        self._begin_session(name, note)

    def _source_meta(self) -> Dict[str, Any]:
        src = self._active_source
        info = self._info or {}
        return {
            "backend": str(info.get("backend") or (src.backend if src else "")),
            "label": str(info.get("label") or (src.label if src else "")),
            "vendor": str(info.get("vendor") or (src.vendor if src else "")),
            "model": str(info.get("model") or (src.model if src else "")),
            "serial": str(info.get("serial") or (src.serial if src else "")),
            "kind": str(info.get("kind") or (src.kind if src else "")),
            "simulated": bool(info.get("simulated") or (src.simulated if src else False)),
            "device_id": str(info.get("device_id") or (src.device_id if src else "")),
        }

    def _begin_session(self, name: str, note: str = "") -> None:
        if self._session is not None or not self._connected or self._worker is None or self._rail is None:
            return
        ppm = float(self.settings.get("px_per_mm", 0.0) or 0.0)
        rate = float(self.settings.get("analysis_rate_hz", 10.0) or 10.0)
        interval = float(self.settings.get("snapshot_interval_s", 2.0) or 0.0)
        now_wall = datetime.now()
        meta: Dict[str, Any] = {
            "app": "FrameK",
            "app_version": __version__,
            "name": name,
            "note": note,
            "source": self._source_meta(),
            "camera": {
                "ExposureTime": self._state.get("ExposureTime"),
                "Gain": self._state.get("Gain"),
                "AcquisitionFrameRate": self._state.get("AcquisitionFrameRate"),
                "AcquisitionFrameRateMode": self._state.get("AcquisitionFrameRateMode"),
                "Width": self._state.get("Width"),
                "Height": self._state.get("Height"),
                "PixelFormat": self._state.get("PixelFormat_str") or self._state.get("PixelFormat"),
                "PayloadSize": self._state.get("PayloadSize"),
            },
            "measurement": {
                "axis": self._rail.axis,
                "polarity": self._rail.polarity,
                "band_px": float(self._rail.band),
                "search_px": float(self._rail.search),
                "smooth_sigma": float(self._rail.smooth),
                "min_strength": float(self._rail.min_strength),
                "auto_track": bool(self._rail.track),
                "auto_capture": bool(self._rail.detect),
                "auto_threshold": bool(self._rail.auto_threshold),
                "threshold_mode": "auto" if self._rail.auto_threshold else "manual",
                "frame_width": int(self._rail_size[0]),
                "frame_height": int(self._rail_size[1]),
                "px_per_mm": ppm,
                "analysis_rate_hz": rate,
            },
            "snapshot_interval_s": interval,
            "baseline_px": self._base_px,
            "baseline_mode": ("auto" if self._base_auto else "manual") if self._base_px is not None else "none",
            "recorded_at_local": now_wall.isoformat(timespec="seconds"),
            "timezone": time.strftime("%z"),
        }
        try:
            writer = SessionWriter(sessions_dir(self.settings), meta)
        except Exception as e:
            toast(self.window(), "error", "无法创建会话", f"写入会话目录失败：{e}", 4200)
            return
        self._session = writer
        self._rec_t0 = time.monotonic()
        self._rec_name = name
        _keep_system_awake(True)          # no OS sleep while the experiment records
        self._chart_t0 = self._rec_t0
        self._recent_events = []
        self._next_snap_t = self._rec_t0 if interval > 0 else 0.0
        self.trend.reset(clear_events=True)
        self.trend.set_baseline(self._base_px)
        self._apply_metric_to_trend()
        self._chart_dirty = True
        self._persist_geom_pending = False
        self._persist_params_pending = False
        # Baseline: if automatic and not yet set, the first valid measurement
        # in the tick becomes the baseline.
        self._add_event_record("开始记录", "start", snapshot=False)
        self._set_event_buttons_enabled(True)
        self._rec_timer.start()
        self.recordingChanged.emit(True, 0.0)
        self.sessionsChanged.emit()
        self._emit_status()
        self._emit_record_avail()
        toast(self.window(), "ok", "开始记录", f"会话「{name}」正在写入 {writer.dir.name}", 2600)

    def _stop_recording(self, note: str = "手动停止", silent: bool = False) -> None:
        writer = self._session
        if writer is None:
            return
        elapsed = max(0.0, time.monotonic() - self._rec_t0)
        if not silent:
            self._add_event_record("停止记录", "stop", snapshot=False, extra_note=note)
        self._session = None
        self._rec_timer.stop()
        try:
            writer.update_meta(baseline_px=self._base_px,
                               baseline_mode=("auto" if self._base_auto else "manual") if self._base_px is not None else "none")
        except Exception:
            pass
        try:
            final = writer.finalize(note=note)
        except Exception:
            final = {}
        self._rec_name = ""
        self._next_snap_t = 0.0
        _keep_system_awake(False)
        self._set_event_buttons_enabled(False)
        self.recordingChanged.emit(False, 0.0)
        self.sessionsChanged.emit()
        self._emit_status()
        self._emit_record_avail()
        if not silent:
            dur = fmt_clock(elapsed)
            toast(self.window(), "info", "记录已保存", f"{final.get('name', '')}  ·  时长 {dur}  ·  已写入证据链", 3400)

    def _on_rec_timer(self) -> None:
        if self._session is not None:
            self.recordingChanged.emit(True, self.recording_elapsed())

    def _on_chart_timer(self) -> None:
        if self._chart_dirty:
            self._chart_dirty = False
            try:
                self.trend.refresh()
            except Exception:
                pass

    # ================================================================== #
    # Measurement pipeline
    # ================================================================== #
    def _apply_metric_to_trend(self) -> None:
        self.trend.set_metric(self.seg_metric.current() or "pct")

    def _on_metric_changed(self, metric: str) -> None:
        self.trend.set_metric(metric)

    def _on_window_changed(self, key: str) -> None:
        try:
            secs = float(key)
        except Exception:
            secs = 60.0
        self.trend.set_window(secs)

    def _on_enhance_toggled(self, on: bool) -> None:
        self._enhance = bool(on)
        if bool(self.settings.get("display_enhance", True)) != self._enhance:
            self.settings["display_enhance"] = self._enhance
            self._save_settings()
        if self._last_hist is not None:
            self.hist_view.set_data(self._last_hist, self._last_lo, self._last_hi, self._enhance, self._last_mean)

    def _setup_rail_from_settings(self, state: Dict[str, Any]) -> None:
        """Create the rail for the opened device from persisted proportions."""
        try:
            w = int(state.get("Width") or 0)
            h = int(state.get("Height") or 0)
        except Exception:
            w = h = 0
        if w <= 0 or h <= 0:
            wr = self._caps_range(self._caps, "width")
            hr = self._caps_range(self._caps, "height")
            if wr is not None and hr is not None:
                w, h = int(wr[1]), int(hr[1])
        if w <= 0 or h <= 0:
            return
        self._rail = rail_from_config(self.settings.get("rail"), w, h)
        self._rail_size = (w, h)
        self._res = None
        self._sync_rail_controls()

    def _on_frame_size(self, w: int, h: int) -> None:
        old = self._rail
        old_size = self._rail_size
        size_changed = old is not None and old_size[0] > 0 and tuple(old_size) != (int(w), int(h))
        if size_changed and old is not None:
            cfg = rail_to_config(old, old_size[0], old_size[1], self.settings.get("rail"))
            rail = rail_from_config(cfg, w, h)
        else:
            rail = rail_from_config(self.settings.get("rail"), w, h)
        self._rail = rail
        self._rail_size = (int(w), int(h))
        self._res = None
        self._sync_rail_controls()
        if size_changed:
            had_base = self._base_px is not None
            self._base_px = None
            self._base_auto = True
            if self._session is not None:
                self._add_event_record(f"分辨率变更 {w}×{h} · 基线已重置", "system", snapshot=False)
            if had_base:
                toast(self.window(), "info", "画面尺寸已变化",
                      f"测量轨已按比例适配到 {w}×{h}，基线已重置为自动。", 3000)
            self._update_base_ui()
            self._emit_status()

    def _on_tick(self) -> None:
        if not self._connected or self._worker is None:
            return
        pkt = self._worker.take_latest()
        if pkt is None or pkt.gray is None or pkt.gray.ndim != 2 or pkt.gray.size == 0:
            return
        if pkt.seq == self._last_seq:
            return
        self._last_seq = pkt.seq
        gray = pkt.gray
        self._last_gray = gray
        h, w = gray.shape[:2]
        if self._rail is None or self._rail_size != (w, h):
            self._on_frame_size(w, h)
        rail = self._rail
        if rail is None:
            return

        # ---- histogram + display (display only; analysis uses raw gray) --
        hist = np.bincount(gray.ravel(), minlength=256).astype(np.float32)
        mean = float(gray.mean())
        lo, hi = _robust_levels(hist)
        self._last_hist = hist
        self._last_mean = mean
        self._last_lo, self._last_hi = lo, hi
        if self._enhance:
            lut = build_lut(lo, hi)
            disp = np.take(lut, gray)
        else:
            disp = gray
        disp = np.ascontiguousarray(disp)
        qimg = QImage(disp.data, w, h, disp.strides[0], QImage.Format_Grayscale8).copy()
        self.image_view.set_frame(pkt, qimg)
        self.hist_view.set_data(hist, lo, hi, self._enhance, mean)

        # ---- edges + self-tracking virtual micrometer --------------------
        recaptured = False
        if rail.enabled and rail.detect:
            res = detect_edges(gray, rail)
            if res.ok:
                follow_edges(rail, res, ANALYSIS_ALPHA)
                rail.clamp(w, h)
                self._miss_frames = 0
            elif rail.track:
                # Lost lock for a few frames in a row: try a widened, sanity-gated
                # re-acquisition once every 3 frames while following is enabled.
                self._miss_frames += 1
                if self._miss_frames >= 3 and self._miss_frames % 3 == 0:
                    rq = reacquire_edges(gray, rail)
                    if rq.ok:
                        rail.a1, rail.a2 = float(rq.left), float(rq.right)
                        rail.clamp(w, h)
                        res = rq
                        self._miss_frames = 0
                        recaptured = True
                        self._sync_rail_controls()
        elif rail.enabled:
            # Fixed caliper: no edge detection, the ruler itself is the measurement.
            left, right = sorted((float(rail.a1), float(rail.a2)))
            prof, grad, _n = profile_for_rail(gray, rail)
            res = EdgeResult(ok=True, left=left, right=right, width=right - left, message="固定卡尺",
                             profile=prof if prof is not None else np.empty(0, np.float32),
                             grad=grad if grad is not None else np.empty(0, np.float32))
            self._miss_frames = 0
        else:
            res = EdgeResult(message="测量轨已关闭")
        self._res = res
        if rail.enabled and rail.detect and rail.auto_threshold and res.threshold > 0:
            self._last_auto_threshold = float(res.threshold)
            try:
                self.min_strength_ps.set_value(min(50.0, max(0.1, float(res.threshold))))
            except Exception:
                pass

        now = time.monotonic()
        ok = bool(res.ok and math.isfinite(res.width) and res.width > 0.0)
        if recaptured and ok:
            toast(self.window(), "info", "已自动重捕边缘", f"边缘重新锁定 · 宽度 {res.width:.2f} px", 2200)
        width = float(res.width) if ok else float("nan")
        # first valid measurement becomes the baseline while in auto mode
        if ok and self._base_px is None and self._base_auto:
            self._set_baseline(width, auto=True)
        ppm = float(self.settings.get("px_per_mm", 0.0) or 0.0)
        swell: Optional[float] = None
        mm: Optional[float] = None
        if ok:
            if self._base_px is not None and self._base_px > 0:
                swell = (width - self._base_px) / self._base_px * 100.0
            if ppm > 0:
                mm = width / ppm
        self._curr_width = width if ok else None
        self._curr_swell = swell
        self._curr_mm = mm

        # rolling lock-rate over the last few seconds
        self._lock_clock.append((now, 1 if ok else 0))
        while self._lock_clock and now - self._lock_clock[0][0] > LOCK_RATE_WINDOW_S:
            self._lock_clock.popleft()
        self._lock_total += 1
        if ok:
            self._lock_ok += 1
        lock_rate = (sum(v for _, v in self._lock_clock) / float(len(self._lock_clock))) if self._lock_clock else float("nan")
        min_strength = min(float(res.strength_l), float(res.strength_r)) if ok else float("nan")

        self._update_readout_ui(res, mean, lock_rate, min_strength, ppm)
        self.image_view.set_measurement(rail, res, swell)
        self.profile_view.set_data(rail, res)
        mstate = "off" if not rail.enabled else ("locked" if ok else "unlocked")
        if mstate != self._last_measure_state:
            self._emit_status()

        # ---- trend ---------------------------------------------------------
        if self._session is not None:
            elapsed = max(0.0, now - self._rec_t0)
        else:
            elapsed = max(0.0, now - self._chart_t0)
        self.trend.append(elapsed, width if ok else float("nan"),
                          swell if swell is not None else float("nan"),
                          mm if mm is not None else float("nan"))
        self._chart_dirty = True

        # ---- evidence session ---------------------------------------------
        if self._session is not None:
            self._write_session_row(now, gray, res, ok, width, swell, mm, mean, ppm)
            interval = float(self.settings.get("snapshot_interval_s", 2.0) or 0.0)
            if interval > 0:
                if self._next_snap_t <= 0.0:
                    self._next_snap_t = now
                if now >= self._next_snap_t:
                    try:
                        self._session.save_snapshot(gray, elapsed, "auto")
                    except Exception:
                        pass
                    self._next_snap_t = now + max(0.5, interval)

    def _set_baseline(self, width: float, auto: bool) -> None:
        try:
            width = float(width)
        except Exception:
            return
        if not (math.isfinite(width) and width > 0):
            return
        self._base_px = width
        self._base_auto = bool(auto)
        if self._session is not None:
            try:
                self._session.update_meta(baseline_px=self._base_px,
                                          baseline_mode="auto" if self._base_auto else "manual")
            except Exception:
                pass
        self._update_base_ui()
        self._emit_status()

    def _update_base_ui(self) -> None:
        if self._base_px is not None and math.isfinite(self._base_px) and self._base_px > 0:
            mode = "自动" if self._base_auto else "手动"
            self.lbl_base.setText(f"基线 {self._base_px:.2f} px  ·  {mode}")
            self.btn_clear_base.setEnabled(True)
        else:
            self.lbl_base.setText("尚未设置基线" + ("（自动：首个有效宽度）" if self._base_auto else ""))
            self.btn_clear_base.setEnabled(False)
        self.btn_base.setEnabled(bool(self._connected and self._rail is not None))
        self.trend.set_baseline(self._base_px)

    def _on_base_clicked(self) -> None:
        if self._curr_width is None or not (math.isfinite(self._curr_width) and self._curr_width > 0):
            toast(self.window(), "warn", "当前没有有效宽度", "请等待边缘锁定（状态为「锁定」）后再设置基线。", 3000)
            return
        self._set_baseline(self._curr_width, auto=False)
        if self._session is not None:
            self._add_event_record("设基准", "baseline", snapshot=False,
                                   extra_note=f"{self._base_px:.2f} px")
        self._show_swell_now()

    def _on_clear_base_clicked(self) -> None:
        if self._base_px is None:
            return
        self._base_px = None
        self._base_auto = False
        if self._session is not None:
            try:
                self._session.update_meta(baseline_px=None, baseline_mode="none")
            except Exception:
                pass
            self._add_event_record("清除基准", "baseline", snapshot=False)
        self._update_base_ui()
        self._curr_swell = None
        self._show_swell_now()
        self._emit_status()

    def _show_swell_now(self) -> None:
        swell = self._curr_swell
        if swell is None or not math.isfinite(swell):
            self.lbl_swell.setText("—")
            self.lbl_swell.setStyleSheet(f"color: {theme.TEXT_3};")
            self.lbl_swell_cap.setText("相对基线")
        else:
            self.lbl_swell.setText(f"{swell:+.2f}%")
            color = theme.ACCENT_HI if swell > 0.005 else (theme.AMBER if swell < -0.005 else theme.TEXT_2)
            self.lbl_swell.setStyleSheet(f"color: {color};")
            self.lbl_swell_cap.setText(f"相对基线 {self._base_px:.1f} px")
        if self._rail is not None and self._res is not None:
            self.image_view.set_measurement(self._rail, self._res, self._curr_swell)

    def _reset_readout_ui(self) -> None:
        self.lbl_width.setText("—")
        self.lbl_unit.setText("px")
        self.lbl_edges.setText("等待画面")
        self.lbl_edges.setStyleSheet("")
        self.lbl_swell.setText("—")
        self.lbl_swell.setStyleSheet(f"color: {theme.TEXT_3};")
        self.lbl_swell_cap.setText("相对基线")
        self.tile_lock._value_label.setText("—")
        self.tile_gray._value_label.setText("—")
        self.tile_grad._value_label.setText("—")
        self.pill_meas.set("等待画面" if self._connected else "未开始", "muted")
        self.lbl_rail_info.setText("")

    def _update_readout_ui(self, res: EdgeResult, mean: float, lock_rate: float, min_strength: float, ppm: float) -> None:
        ok = bool(res.ok and math.isfinite(res.width))
        rail = self._rail
        enabled = bool(rail is not None and rail.enabled)
        if ok:
            self.lbl_width.setText(f"{res.width:.2f}")
            self.lbl_unit.setText("px")
            detail = f"L {res.left:.2f}  ·  R {res.right:.2f}  ·  W {res.width:.2f} px"
            if ppm > 0:
                detail += f"  ·  {res.width / ppm:.3f} mm"
            self.lbl_edges.setText(detail)
            self.lbl_edges.setStyleSheet(f"color: {theme.TEXT_2};")
            if rail is not None and not rail.detect:
                self.pill_meas.set("固定卡尺", "info")
            else:
                self.pill_meas.set("锁定", "ok")
        else:
            self.lbl_width.setText("—")
            self.lbl_unit.setText("px")
            msg = res.message or ("未锁定" if enabled else "测量轨已关闭")
            self.lbl_edges.setText(msg)
            self.lbl_edges.setStyleSheet(f"color: {theme.AMBER if enabled else theme.TEXT_3};")
            if not enabled:
                self.pill_meas.set("已关闭", "muted")
            else:
                self.pill_meas.set("未锁定", "warn")
        self._update_rail_info(res, ok)
        self._show_swell_now()
        self.tile_lock._value_label.setText(f"{lock_rate * 100.0:.0f}%" if math.isfinite(lock_rate) else "—")
        self.tile_gray._value_label.setText(f"{mean:.1f}")
        self.tile_grad._value_label.setText(f"{min_strength:.2f}" if math.isfinite(min_strength) else "—")

    def _update_rail_info(self, res: EdgeResult, ok: bool) -> None:
        """One-line explanation of what the rail is doing right now."""
        try:
            rail = self._rail
            if rail is None:
                self.lbl_rail_info.setText("")
                return
            if not rail.enabled:
                self.lbl_rail_info.setText("测量已暂停：打开「启用测量」恢复。")
                return
            if not rail.detect:
                self.lbl_rail_info.setText("固定卡尺：不检测边缘，宽度 = 两把手间距（可拖动把手或自动寻边后再微调）。")
                return
            thr = f"自动阈值 {res.threshold:.2f}" if rail.auto_threshold else f"手动阈值 {rail.min_strength:.2f}"
            if ok:
                pol = "暗样品" if res.polarity_used == "dark" else ("亮样品" if res.polarity_used == "bright" else "")
                if pol:
                    tag = ("自动识别 · " if rail.polarity == "auto" else "") + pol
                    self.lbl_rail_info.setText(f"{thr}  ·  {tag}")
                else:
                    self.lbl_rail_info.setText(thr)
            else:
                extra = ""
                if rail.track:
                    extra = " · 连续失锁将自动扩大搜索重捕" if self._miss_frames < 3 else " · 正在尝试自动重捕…"
                self.lbl_rail_info.setText(f"{thr}  ·  {res.message or '未锁定'}{extra}")
        except Exception:
            pass

    def _write_session_row(self, now: float, gray: np.ndarray, res: EdgeResult, ok: bool,
                           width: float, swell: Optional[float], mm: Optional[float], mean: float, ppm: float) -> None:
        session = self._session
        if session is None:
            return
        elapsed = max(0.0, now - self._rec_t0)
        st = self._stats or {}
        state = self._state or {}
        nan = float("nan")
        left = float(res.left) if ok else nan
        right = float(res.right) if ok else nan
        row: Dict[str, Any] = {
            "elapsed_s": round(elapsed, 4),
            "time_iso": datetime.now().isoformat(timespec="milliseconds"),
            "width_px": round(width, 4) if ok else nan,
            "width_mm": round(mm, 5) if (mm is not None and math.isfinite(mm)) else nan,
            "swelling_pct": round(swell, 5) if (swell is not None and math.isfinite(swell)) else nan,
            "left_px": round(left, 4) if math.isfinite(left) else nan,
            "right_px": round(right, 4) if math.isfinite(right) else nan,
            "locked": 1 if ok else 0,
            "strength_left": round(float(res.strength_l), 4) if ok else nan,
            "strength_right": round(float(res.strength_r), 4) if ok else nan,
            "threshold": round(float(res.threshold), 4) if (ok and float(res.threshold or 0.0) > 0) else nan,
            "mean_gray": round(float(mean), 3),
            "fps": round(float(st.get("fps", 0.0) or 0.0), 2),
            "exposure_us": state.get("ExposureTime", ""),
            "gain_db": state.get("Gain", ""),
            "note": "" if ok else str(res.message or "未锁定"),
        }
        try:
            session.write_row(row)
        except Exception:
            pass

    # ================================================================== #
    # Rail controls / editing
    # ================================================================== #
    def _sync_rail_controls(self) -> None:
        rail = self._rail
        if rail is None:
            return
        was = self._syncing_rail
        self._syncing_rail = True
        try:
            self.seg_axis.set_current(rail.axis)
            pol = rail.polarity if rail.polarity in ("auto", "dark", "bright") else "auto"
            self.seg_polarity.set_current(pol)
            self.seg_detect.set_current("auto" if rail.detect else "fixed")
            self.seg_threshold.set_current("auto" if rail.auto_threshold else "manual")
            for sw, val in ((self.sw_rail_enabled, rail.enabled), (self.sw_rail_track, rail.track)):
                sw.blockSignals(True)
                sw.setChecked(bool(val))
                sw.blockSignals(False)
            self.band_ps.set_value(float(rail.band))
            self.search_ps.set_value(float(rail.search))
            self.smooth_ps.set_value(float(rail.smooth))
            if rail.auto_threshold and self._last_auto_threshold > 0:
                self.min_strength_ps.set_value(min(50.0, max(0.1, float(self._last_auto_threshold))))
            else:
                self.min_strength_ps.set_value(float(rail.min_strength))
        except Exception:
            pass
        finally:
            self._syncing_rail = was
        self._refresh_rail_mode()

    def _persist_rail_now(self) -> None:
        self._persist_timer.stop()
        geom, params = self._persist_geom_pending, self._persist_params_pending
        self._persist_geom_pending = False
        self._persist_params_pending = False
        rail = self._rail
        if rail is None or self._rail_size[0] <= 0:
            return
        w, h = self._rail_size
        cfg = dict(self.settings.get("rail") or {})
        if geom:
            self.settings["rail"] = rail_to_config(rail, w, h, cfg)
            self._save_settings()
        elif params:
            cfg.update({
                "axis": rail.axis, "polarity": rail.polarity,
                "band": float(rail.band), "search": float(rail.search),
                "smooth": float(rail.smooth), "min_strength": float(rail.min_strength),
                "enabled": bool(rail.enabled), "track": bool(rail.track),
                "detect": bool(rail.detect), "auto_threshold": bool(rail.auto_threshold),
            })
            self.settings["rail"] = cfg
            self._save_settings()

    def _persist_rail_params_now(self) -> None:
        self._persist_params_pending = True
        self._persist_rail_now()

    def _persist_rail_geometry_now(self) -> None:
        self._persist_geom_pending = True
        self._persist_rail_now()

    def _on_rail_param(self, name: str, value: float) -> None:
        if self._syncing_rail or self._rail is None:
            return
        setattr(self._rail, name, float(value))
        w, h = self._rail_size
        if w > 0 and h > 0:
            self._rail.clamp(w, h)
        self._persist_params_pending = True
        self._persist_timer.start()

    def _on_axis_changed(self, axis: str) -> None:
        if self._syncing_rail or self._rail is None or self._rail_size[0] <= 0:
            return
        if axis == self._rail.axis:
            return
        w, h = self._rail_size
        cfg = dict(self.settings.get("rail") or {})
        cfg["axis"] = axis
        rail = rail_from_config(cfg, w, h)
        self._rail = rail
        self._res = None
        self._miss_frames = 0
        self._sync_rail_controls()
        self._persist_rail_params_now()
        # Changing the measured axis changes the meaning of the baseline.
        self._base_px = None
        self._base_auto = True
        self._curr_swell = None
        self._curr_width = None
        self._curr_mm = None
        self.trend.reset(clear_events=(self._session is None))
        self.trend.set_baseline(None)
        self._chart_t0 = self._rec_t0 if self._session is not None else time.monotonic()
        if self._session is not None:
            self._add_event_record("测量方向变更 · 基线已重置", "system", snapshot=False)
        self._update_base_ui()
        self._reset_readout_ui()
        self._show_swell_now()
        self._emit_status()
        toast(self.window(), "info", "测量方向已切换",
              "水平 = 测量宽度（左右边缘），垂直 = 测量高度（上下边缘）；基线将自动重取。", 2800)

    def _on_polarity_changed(self, key: str) -> None:
        if self._syncing_rail or self._rail is None:
            return
        self._rail.polarity = key if key in ("auto", "dark", "bright") else "auto"
        self._res = None
        self._miss_frames = 0
        self._persist_rail_params_now()

    def _on_detect_changed(self, key: str) -> None:
        if self._syncing_rail or self._rail is None:
            return
        want = key != "fixed"
        if self._rail.detect == want:
            self._refresh_rail_mode()
            return
        self._rail.detect = want
        self._res = None
        self._miss_frames = 0
        self._refresh_rail_mode()
        self._persist_rail_params_now()

    def _on_threshold_mode_changed(self, key: str) -> None:
        if self._syncing_rail or self._rail is None:
            return
        want_auto = key != "manual"
        if self._rail.auto_threshold == want_auto:
            self._refresh_rail_mode()
            return
        if not want_auto:
            # Seed the manual threshold with the last auto value for a smooth hand-over.
            last = float(self._last_auto_threshold or 0.0)
            if last > 0:
                self._rail.min_strength = float(min(50.0, max(0.1, round(last, 1))))
            self._syncing_rail = True
            try:
                self.min_strength_ps.set_value(float(self._rail.min_strength))
            finally:
                self._syncing_rail = False
        self._rail.auto_threshold = want_auto
        self._res = None
        self._refresh_rail_mode()
        self._persist_rail_params_now()

    def _on_auto_locate_clicked(self) -> None:
        """Snap the two handles onto the strongest edge pair visible in the band."""
        rail = self._rail
        if rail is None or not self._connected or self._last_gray is None:
            toast(self.window(), "warn", "尚无可用画面", "请先连接输入源并等待出现画面，再使用「自动寻边」。", 2800)
            return
        try:
            res = snap_edges(self._last_gray, rail)
        except Exception as e:
            toast(self.window(), "error", "自动寻边失败", str(e), 3600)
            return
        if not res.ok:
            toast(self.window(), "warn", "未找到成对边界",
                  f"{res.message}。请确认测量带覆盖样品、对比模式正确，或改用手动阈值 / 重画测量带。", 3600)
            return
        rail.a1, rail.a2 = float(res.left), float(res.right)
        if self._rail_size[0] > 0:
            rail.clamp(*self._rail_size)
        self._miss_frames = 0
        self._sync_rail_controls()
        self._persist_rail_geometry_now()
        pol = "暗样品" if res.polarity_used == "dark" else "亮样品"
        toast(self.window(), "ok", "已自动寻边",
              f"L {res.left:.2f} · R {res.right:.2f} · 宽度 {res.width:.2f} px · {pol}（阈值 {res.threshold:.2f}）", 2800)

    def _on_rail_enabled_changed(self, checked: bool) -> None:
        if self._syncing_rail or self._rail is None:
            return
        self._rail.enabled = bool(checked)
        if not checked:
            self._res = None
        self._miss_frames = 0
        self._refresh_rail_mode()
        self._persist_rail_params_now()

    def _on_rail_track_changed(self, checked: bool) -> None:
        if self._syncing_rail or self._rail is None:
            return
        self._rail.track = bool(checked)
        self._miss_frames = 0
        self._persist_rail_params_now()

    def _on_rail_edited(self, kind: str) -> None:
        rail = self._rail
        if rail is None:
            return
        if kind in ("handles", "move", "draw", "band"):
            self._miss_frames = 0
        if kind == "band":
            self._syncing_rail = True
            try:
                self.band_ps.set_value(float(rail.band))
            finally:
                self._syncing_rail = False
        self._last_geom_edit = kind != "band"
        if kind in ("handles", "move", "draw", "band"):
            if kind == "band":
                self._persist_params_pending = True
            else:
                self._persist_geom_pending = True
            self._persist_timer.start()
        elif kind == "final":
            if self._last_geom_edit:
                self._persist_geom_now_soft()
            else:
                self._persist_params_pending = True
                self._persist_rail_now()

    def _persist_geom_now_soft(self) -> None:
        """Persist the rail after a finished manual drag (explicit user edit)."""
        if self._rail is None or self._rail_size[0] <= 0:
            return
        self._persist_geom_pending = True
        self._persist_rail_now()

    def _on_draw_mode(self, armed: bool) -> None:
        try:
            self.btn_redraw.blockSignals(True)
            self.btn_redraw.setChecked(bool(armed))
            self.btn_redraw.blockSignals(False)
            self.btn_redraw.setText("取消重画" if armed else "重画")
            self.btn_redraw.setToolTip("正在重画：在画面上按住拖动即可画出新的测量区间（Esc 取消）" if armed
                                       else "激活后在画面中按住拖动，直接画出新的测量区间（Esc 取消）")
        except Exception:
            pass

    def _on_redraw_clicked(self, checked: bool) -> None:
        if self._rail is None or not self._connected:
            self._on_draw_mode(False)
            return
        if checked:
            if self._streaming:
                self.image_view.set_draw_armed(True)
            else:
                self._on_draw_mode(False)
        else:
            self.image_view.set_draw_armed(False)

    def _on_rail_reset(self) -> None:
        if self._rail is None or self._rail_size[0] <= 0:
            return
        w, h = self._rail_size
        cur = self._rail
        cfg = dict(self.settings.get("rail") or {})
        cfg.update({
            "a1_frac": DEFAULT_RAIL["a1_frac"], "a2_frac": DEFAULT_RAIL["a2_frac"],
            "center_frac": DEFAULT_RAIL["center_frac"],
            "band": DEFAULT_RAIL["band"], "search": DEFAULT_RAIL["search"],
            "axis": cur.axis, "polarity": cur.polarity, "track": cur.track, "enabled": cur.enabled,
            "smooth": cur.smooth, "min_strength": cur.min_strength,
            "detect": cur.detect, "auto_threshold": cur.auto_threshold,
        })
        self._rail = rail_from_config(cfg, w, h)
        self._res = None
        self._miss_frames = 0
        self.image_view.set_draw_armed(False)
        self._sync_rail_controls()
        self._persist_rail_geometry_now()
        self._update_readout_ui(EdgeResult(message="等待测量"), self._last_mean,
                                float("nan"), float("nan"),
                                float(self.settings.get("px_per_mm", 0.0) or 0.0))
        self.profile_view.clear()

    # ================================================================== #
    # Events & snapshots
    # ================================================================== #
    def _set_event_buttons_enabled(self, on: bool) -> None:
        on = bool(on and self._session is not None)
        for b in self._event_buttons:
            b.setEnabled(on)

    def _refresh_recent(self) -> None:
        box = getattr(self, "recent_box", None)
        if box is None:
            return
        while box.count():
            item = box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        events = self._recent_events[-3:]
        if not events:
            lbl = muted("尚无事件 · 记录中点击事件按钮，时间点、说明与快照将写入会话。", wrap=True)
            box.addWidget(lbl)
            return
        mono = theme.mono_family()
        for ev in reversed(events):
            t = fmt_clock(float(ev.get("elapsed_s", 0.0) or 0.0))
            label = html.escape(str(ev.get("label") or "事件"))
            note = str(ev.get("note") or "").strip()
            if ev.get("snapshot"):
                badge = '<span style="color:#36D6BF;"> ◉</span>'
            else:
                badge = ""
            row = QLabel(f'<span style="color:#A78BFA;">●</span> '
                         f'<span style="font-family:\'{mono}\'; color:#B4C8DA;">{t}</span> '
                         f'<span style="color:#D6E4F0;">{label}</span>{badge}')
            row.setTextFormat(Qt.RichText)
            row.setStyleSheet("font-size: 12px; background: transparent;")
            row.setToolTip(note or label)
            box.addWidget(row)

    def _add_event_record(self, label: str, kind: str = "preset", snapshot: bool = True,
                          extra_note: str = "", tag: Optional[str] = None) -> Optional[Dict[str, Any]]:
        session = self._session
        if session is None:
            return None
        now = time.monotonic()
        elapsed = max(0.0, now - self._rec_t0)
        snap_rel: Optional[str] = None
        if snapshot and self._last_gray is not None:
            try:
                snap_rel = session.save_snapshot(self._last_gray, elapsed, tag or label)
            except Exception:
                snap_rel = None
        ev: Dict[str, Any] = {
            "elapsed_s": round(elapsed, 4),
            "time_iso": datetime.now().isoformat(timespec="milliseconds"),
            "kind": kind,
            "label": label,
            "note": (extra_note or "").strip(),
            "snapshot": snap_rel,
        }
        try:
            session.add_event(ev)
        except Exception:
            pass
        self._recent_events.append(ev)
        self._recent_events = self._recent_events[-48:]
        try:
            self.trend.add_event(elapsed, label[:10])
        except Exception:
            pass
        self._chart_dirty = True
        self._refresh_recent()
        return ev

    def _add_preset_event(self, label: str) -> None:
        if self._session is None:
            toast(self.window(), "info", "尚未开始记录", "请点击顶部「开始记录」，事件与快照将写入会话证据链。", 2600)
            return
        # The new event is already visible in "最近事件" and on the chart; a
        # transient toast for every preset click would only cover the image.
        self._add_event_record(label, kind="preset", snapshot=True, tag=label)

    def _custom_event(self) -> None:
        if self._session is None:
            toast(self.window(), "info", "尚未开始记录", "请点击顶部「开始记录」，事件与快照将写入会话证据链。", 2600)
            return
        label = get_text(self.window(), "自定义事件", "事件说明", default="",
                         placeholder="例如：更换为 25 ℃ 去离子水", ok_text="记录事件", max_len=30,
                         sub="事件会连同时间戳、原始灰度快照写入当前会话。")
        if not label:
            return
        ev = self._add_event_record(label, kind="custom", snapshot=True, tag="custom")
        if ev is not None:
            msg = f"+{float(ev['elapsed_s']):.1f} s  ·  已写入当前会话"
            toast(self.window(), "info", "自定义事件已记录", msg, 2200)

    def _on_snapshot_clicked(self) -> None:
        if self._session is None:
            toast(self.window(), "info", "尚未开始记录", "保存快照会写入会话的 snapshots 目录；请先开始记录。", 2600)
            return
        ev = self._add_event_record("保存快照", kind="snapshot", snapshot=True, tag="manual")
        if ev is None:
            return
        if ev.get("snapshot"):
            toast(self.window(), "ok", "快照已保存", f"+{float(ev['elapsed_s']):.1f} s  ·  原始灰度 PNG（未经显示增强）", 2200)
        else:
            toast(self.window(), "warn", "没有可用画面", "当前未取到帧，无法保存快照。", 2800)

# === PART E ===
