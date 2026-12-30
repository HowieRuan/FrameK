# -*- coding: utf-8 -*-
"""Records page: browse recorded sessions as an auditable evidence chain."""
from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QScrollArea, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)

from .. import theme
from ..paths import sessions_dir
from ..session import export_csv, list_sessions, load_samples, summarize
from ..widgets import BrandMark, Card, Pill, Segmented, muted, toast
from .dialogs import confirm, open_image_preview
from .trend import TrendPlot, METRIC_LABELS

THUMB_LIMIT = 36


def fmt_elapsed(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60.0
    return f"{h}:{m:02d}:{s:04.1f}" if h else f"{m:02d}:{s:04.1f}"


def fmt_duration(sec: float) -> str:
    sec = int(max(0.0, float(sec)))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_count(n: Any) -> str:
    try:
        return f"{int(n):,}"
    except Exception:
        return "—"


def fmt_pct(v: Any, signed: bool = True, digits: int = 2) -> str:
    try:
        f = float(v)
    except Exception:
        return "—"
    if not np.isfinite(f):
        return "—"
    return (f"{f:+.{digits}f}%" if signed else f"{f:.{digits}f}%")


def fmt_num(v: Any, digits: int = 2, suffix: str = "") -> str:
    try:
        f = float(v)
    except Exception:
        return "—"
    if not np.isfinite(f):
        return "—"
    return f"{f:.{digits}f}{suffix}"


def fmt_started(meta: Dict[str, Any]) -> str:
    raw = str(meta.get("started_at") or "")
    try:
        dt = datetime.fromisoformat(raw)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        try:
            u = float(meta.get("started_unix") or 0.0)
            if u > 0:
                return datetime.fromtimestamp(u).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass
    return raw or "—"


def load_thumb_pixmap(path: Path, w: int = 156, h: int = 99) -> QPixmap:
    try:
        import cv2
        raw = np.fromfile(str(path), dtype=np.uint8)
        img = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
        if img is None:
            return QPixmap()
        img = np.ascontiguousarray(img)
        ih, iw = img.shape[:2]
        qimg = QImage(img.data, iw, ih, img.strides[0], QImage.Format_Grayscale8).copy()
        pm = QPixmap.fromImage(qimg)
        return pm.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    except Exception:
        return QPixmap()


class SessionItemWidget(QFrame):
    def __init__(self, meta: Dict[str, Any], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("SessionItem")
        self.setProperty("sel", "false")
        self._meta = meta
        self.setFixedHeight(86)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(11, 8, 11, 8)
        lay.setSpacing(3)

        name = str(meta.get("name") or meta.get("id") or "未命名会话")
        dur = float(meta.get("duration_s") or 0.0)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self._name = QLabel()
        self._name.setStyleSheet(f"color: {theme.TEXT}; font-size: 13px; font-weight: 700;")
        self._name.setToolTip(name)
        top.addWidget(self._name, 1)
        dur_lbl = QLabel(fmt_duration(dur))
        dur_lbl.setStyleSheet(f"color: {theme.TEXT_2}; font-family: '{theme.mono_family()}'; font-size: 11px;")
        top.addWidget(dur_lbl, 0, Qt.AlignRight)
        lay.addLayout(top)

        src = meta.get("source") or {}
        sim = bool(src.get("simulated"))
        recording = str(meta.get("status") or "") == "recording"
        mid = QHBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(6)
        started = QLabel(fmt_started(meta))
        started.setObjectName("Muted")
        mid.addWidget(started)
        mid.addStretch(1)
        if recording:
            mid.addWidget(Pill("记录中", "warn"))
        else:
            mid.addWidget(Pill("非实测" if sim else "实测", "warn" if sim else "ok"))
        lay.addLayout(mid)

        n_ev = len(meta.get("events") or [])
        n_snap = len(meta.get("snapshots") or [])
        bottom = QLabel(f"{fmt_count(meta.get('samples', 0))} 点  ·  事件 {n_ev}  ·  快照 {n_snap}")
        bottom.setObjectName("Muted")
        lay.addWidget(bottom)
        self._elide_name(name)

    def _elide_name(self, name: str) -> None:
        fm = self._name.fontMetrics()
        self._name.setText(fm.elidedText(name, Qt.ElideRight, 196))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        name = str(self._meta.get("name") or self._meta.get("id") or "未命名会话")
        self._elide_name(name)

    def set_selected(self, sel: bool) -> None:
        val = "true" if sel else "false"
        if self.property("sel") != val:
            self.setProperty("sel", val)
            theme.repolish(self)


class RecordsPage(QWidget):
    sessionsChanged = Signal()

    def __init__(self, settings: Dict[str, Any], save_settings_cb, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("RootPage")
        self.settings = settings
        self._save_settings = save_settings_cb
        self._all: List[Dict[str, Any]] = []
        self._items: Dict[str, SessionItemWidget] = {}
        self._list_items: Dict[str, QListWidgetItem] = {}
        self._current_dir: Optional[str] = None
        self._filter = ""
        self._detail: Optional[Dict[str, Any]] = None
        self._build_ui()

    # ------------------------------------------------------------------ #
    # Static UI
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        # ---- left: session list
        left = Card(margins=(14, 12, 14, 12), spacing=8)
        left.setFixedWidth(348)
        self.pill_count = Pill("0 个会话", "muted")
        left.add_header("记录会话", self.pill_count, caption="证据链")
        self.search = QLineEdit()
        self.search.setObjectName("SearchBox")
        self.search.setPlaceholderText("搜索名称 / 备注 / 日期 / 来源…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumHeight(34)
        self.search.textChanged.connect(self._on_search)
        left.body.addWidget(self.search)
        self.list = QListWidget()
        self.list.setObjectName("RecordList")
        self.list.setSelectionMode(QListWidget.SingleSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setSpacing(0)
        self.list.setUniformItemSizes(False)
        self.list.currentItemChanged.connect(self._on_current_changed)
        left.body.addWidget(self.list, 1)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(6)
        self.lbl_dir = QLabel("")
        self.lbl_dir.setObjectName("Muted")
        self.lbl_dir.setToolTip(str(sessions_dir(self.settings)))
        foot.addWidget(self.lbl_dir, 1)
        btn_refresh = QPushButton("刷新列表")
        btn_refresh.setObjectName("LinkBtn")
        btn_refresh.setCursor(Qt.PointingHandCursor)
        btn_refresh.setFocusPolicy(Qt.NoFocus)
        btn_refresh.clicked.connect(lambda: self.refresh(keep_selection=True))
        foot.addWidget(btn_refresh, 0)
        left.body.addLayout(foot)
        root.addWidget(left)

        # ---- right: detail host
        self.host = QWidget()
        self.host.setObjectName("Transparent")
        self.host_lay = QVBoxLayout(self.host)
        self.host_lay.setContentsMargins(0, 0, 0, 0)
        self.host_lay.setSpacing(10)
        root.addWidget(self.host, 1)

    # ------------------------------------------------------------------ #
    # Public
    # ------------------------------------------------------------------ #
    def refresh(self, select_dir: Optional[str] = None, keep_selection: bool = False) -> None:
        base = sessions_dir(self.settings)
        try:
            full = f"目录：{base}"
            self.lbl_dir.setToolTip(full)
            fm = self.lbl_dir.fontMetrics()
            self.lbl_dir.setText(fm.elidedText(full, Qt.ElideMiddle, 232))
        except Exception:
            pass
        self._all = list_sessions(base)
        self.pill_count.set(f"{len(self._all)} 个会话", "info" if self._all else "muted")
        target = select_dir or (self._current_dir if keep_selection else None)

        self.list.blockSignals(True)
        self.list.clear()
        self._items.clear()
        self._list_items.clear()
        low = self._filter.strip().lower()
        row = 0
        selected_row = -1
        for meta in self._all:
            text = " ".join(str(x) for x in (
                meta.get("name"), meta.get("note"), meta.get("started_at"), meta.get("id"),
                (meta.get("source") or {}).get("label"), (meta.get("source") or {}).get("model"),
                (meta.get("source") or {}).get("serial"),
            ) if x).lower()
            if low and low not in text:
                continue
            d = str(meta.get("_dir") or "")
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 92))
            widget = SessionItemWidget(meta)
            self.list.addItem(item)
            self.list.setItemWidget(item, widget)
            self._items[d] = widget
            self._list_items[d] = item
            if d == target:
                selected_row = row
            row += 1
        if row == 0:
            self.list.blockSignals(False)
            self._current_dir = None
            self._show_empty()
            return
        if selected_row < 0:
            selected_row = 0
        self.list.setCurrentRow(selected_row)
        self.list.blockSignals(False)
        item = self.list.currentItem()
        d = None
        for k, it in self._list_items.items():
            if it is item:
                d = k
                break
        if d is not None:
            self._select_dir(d)

    def active_dir(self) -> Optional[str]:
        return self._current_dir

    def _on_search(self, text: str) -> None:
        self._filter = text or ""
        self.refresh(keep_selection=True)

    def _on_current_changed(self, current: Optional[QListWidgetItem], previous: Optional[QListWidgetItem]) -> None:
        if current is None:
            return
        for d, it in self._list_items.items():
            if it is current:
                self._select_dir(d)
                return

    def _meta_by_dir(self, d: str) -> Optional[Dict[str, Any]]:
        for m in self._all:
            if str(m.get("_dir")) == d:
                return m
        return None

    def _select_dir(self, d: str) -> None:
        self._current_dir = d
        for k, w in self._items.items():
            w.set_selected(k == d)
        meta = self._meta_by_dir(d)
        if meta is None:
            self._show_empty()
            return
        self._render_detail(meta)

    # ------------------------------------------------------------------ #
    # Rendering: empty state + detail
    # ------------------------------------------------------------------ #
    def _clear_host(self) -> None:
        self._trend = None
        self._seg_metric = None
        while self.host_lay.count():
            item = self.host_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
            elif item.layout() is not None:
                sub = item.layout()
                while sub.count():
                    si = sub.takeAt(0)
                    sw = si.widget()
                    if sw is not None:
                        sw.deleteLater()

    def _show_empty(self) -> None:
        self._clear_host()
        frame = QFrame()
        frame.setObjectName("EmptyState")
        frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(30, 30, 30, 30)
        lay.setSpacing(10)
        lay.addStretch(1)
        mark = BrandMark(72)
        lay.addWidget(mark, 0, Qt.AlignHCenter)
        title = QLabel("还没有记录会话" if not self._all else "没有匹配的会话")
        title.setStyleSheet(f"color: {theme.TEXT}; font-size: 20px; font-weight: 700;")
        title.setAlignment(Qt.AlignCenter)
        lay.addWidget(title)
        self.pill_count.set(f"{len(self._all)} 个会话", "info" if self._all else "muted")
        hint = QLabel("在「工作台」连接输入源并开始取流，点击顶部「开始记录」后，\n"
                      "CSV 时序、事件、原始灰度快照与可追溯元数据会汇集在这里。" if not self._all else
                      "清空搜索框，或更换关键词后重试。")
        hint.setAlignment(Qt.AlignCenter)
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme.TEXT_2}; font-size: 13px; line-height: 160%;")
        lay.addWidget(hint)
        lay.addSpacing(6)
        feats = QLabel("CSV 时序  ·  峰值 / 最终溶胀摘要  ·  事件时间轴  ·  快照原图  ·  一键导出")
        feats.setAlignment(Qt.AlignCenter)
        feats.setObjectName("Muted")
        lay.addWidget(feats)
        lay.addStretch(1)
        self.host_lay.addWidget(frame, 1)

    def _tile(self, key: str, value: str, tone: str = "") -> QFrame:
        f = QFrame()
        f.setObjectName("Tile")
        lay = QVBoxLayout(f)
        lay.setContentsMargins(12, 8, 12, 9)
        lay.setSpacing(2)
        k = QLabel(key)
        k.setObjectName("MetricKey")
        v = QLabel(value)
        v.setObjectName("MetricVal")
        v.setStyleSheet(f"font-size: 20px; color: {tone or '#DCE9F4'};")
        lay.addWidget(k)
        lay.addWidget(v)
        f._value_label = v  # type: ignore[attr-defined]
        return f

    def _render_detail(self, meta: Dict[str, Any]) -> None:
        self._clear_host()
        d = Path(str(meta.get("_dir") or ""))
        samples = load_samples(d / "timeseries.csv")
        summary = summarize(meta, samples)
        events: List[Dict[str, Any]] = list(meta.get("events") or [])
        snaps: List[str] = [str(x) for x in (meta.get("snapshots") or [])]
        src = meta.get("source") or {}
        meas = meta.get("measurement") or {}
        sim = bool(src.get("simulated"))
        active = str(meta.get("status") or "") == "recording"
        name = str(meta.get("name") or meta.get("id") or "未命名会话")
        note = str(meta.get("note") or "").strip()
        duration = float(meta.get("duration_s") or 0.0)
        if samples is not None and samples.get("t") is not None and len(samples["t"]):
            duration = max(duration, float(np.nanmax(samples["t"])))
        self._detail = {"dir": d, "meta": meta, "samples": samples}

        # ---------------- header / actions card
        hc = Card(margins=(16, 12, 16, 12), spacing=7)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self._detail_title = QLabel(name)
        self._detail_title.setObjectName("DetailTitle")
        self._detail_title.setWordWrap(True)
        top.addWidget(self._detail_title, 1)
        if active:
            top.addWidget(Pill("记录中", "warn"), 0, Qt.AlignTop)
        top.addWidget(Pill("合成演示 · 非实测" if sim else "实测会话", "warn" if sim else "ok"), 0, Qt.AlignTop)
        hc.body.addLayout(top)
        if note:
            nl = QLabel(note)
            nl.setObjectName("DetailNote")
            nl.setWordWrap(True)
            hc.body.addWidget(nl)

        # metadata line
        parts = [f"开始 {fmt_started(meta)}", f"时长 {fmt_duration(duration)}", f"样本 {fmt_count(meta.get('samples', 0))}"]
        dev = " ".join(x for x in (str(src.get("vendor") or ""), str(src.get("model") or "")) if x).strip()
        if dev:
            parts.append(f"来源 {dev}")
        if src.get("serial"):
            parts.append(f"SN {src.get('serial')}")
        if meas.get("frame_width"):
            parts.append(f"ROI {meas.get('frame_width')}×{meas.get('frame_height')}")
        if meas.get("px_per_mm"):
            parts.append(f"标定 {float(meas.get('px_per_mm') or 0):g} px/mm")
        if meas.get("analysis_rate_hz"):
            parts.append(f"频率 {float(meas.get('analysis_rate_hz') or 0):g} Hz")
        base_px = meta.get("baseline_px")
        if base_px:
            parts.append(f"基线 {float(base_px):.2f} px ({meta.get('baseline_mode') or '—'})")
        meta_lbl = QLabel("   ·   ".join(parts))
        meta_lbl.setObjectName("Muted")
        meta_lbl.setWordWrap(True)
        hc.body.addWidget(meta_lbl)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 2, 0, 0)
        actions.setSpacing(8)
        btn_export = QPushButton("导出 CSV…")
        btn_export.setObjectName("AccentBtn")
        btn_export.setFixedHeight(32)
        btn_export.setCursor(Qt.PointingHandCursor)
        btn_export.setEnabled(bool(samples is not None))
        btn_export.setToolTip("导出当前会话的完整时序 CSV（UTF-8-SIG，可直接用 Excel 打开）")
        btn_export.clicked.connect(lambda checked=False, dd=d, nm=name: self._export(dd, nm))
        btn_folder = QPushButton("打开会话文件夹")
        btn_folder.setObjectName("GhostBtn")
        btn_folder.setFixedHeight(32)
        btn_folder.setCursor(Qt.PointingHandCursor)
        btn_folder.clicked.connect(lambda checked=False, dd=d: self._open_folder(dd))
        btn_delete = QPushButton("删除会话")
        btn_delete.setObjectName("DangerBtn")
        btn_delete.setFixedHeight(32)
        btn_delete.setCursor(Qt.PointingHandCursor)
        btn_delete.setEnabled(not active)
        btn_delete.setToolTip("永久删除该会话目录（CSV、快照与元数据）" if not active else "记录进行中，请先在工作台停止记录")
        btn_delete.clicked.connect(lambda checked=False, dd=d, active_now=active: self._delete(dd, active_now))
        actions.addWidget(btn_export)
        actions.addWidget(btn_folder)
        actions.addStretch(1)
        actions.addWidget(btn_delete)
        hc.body.addLayout(actions)
        self.host_lay.addWidget(hc)

        # ---------------- summary tiles
        tiles = QHBoxLayout()
        tiles.setContentsMargins(0, 0, 0, 0)
        tiles.setSpacing(8)
        peak = summary.get("peak_swelling")
        final = summary.get("final_swelling")
        wmin, wmax = summary.get("min_width"), summary.get("max_width")
        width_txt = f"{wmin:.1f} – {wmax:.1f} px" if (wmin is not None and wmax is not None and np.isfinite(wmin) and np.isfinite(wmax)) else "—"
        peak_txt = fmt_pct(peak) if samples is not None else "—"
        final_txt = fmt_pct(final) if samples is not None else "—"
        lock_txt = fmt_num(summary.get("locked_ratio"), 1, "%") if samples is not None else "—"
        peak_tone = "#8DF3E4" if (peak is not None and np.isfinite(peak) and peak > 0.004) else ""
        lock_tone = "#8DF3E4" if (summary.get("locked_ratio") is not None and np.isfinite(summary.get("locked_ratio", np.nan)) and summary["locked_ratio"] >= 90) else "#F4B740"
        for key, val, tone in (("峰值溶胀", peak_txt, peak_tone), ("最终溶胀", final_txt, ""),
                               ("宽度范围", width_txt, ""), ("锁定率（采样点）", lock_txt, lock_tone)):
            tiles.addWidget(self._tile(key, val, tone), 1)
        self.host_lay.addLayout(tiles)

        # ---------------- trend card
        tc = Card(margins=(14, 10, 10, 9), spacing=6)
        seg = Segmented([("pct", "溶胀率"), ("px", "宽度"), ("mm", "毫米")])
        seg.setFixedWidth(176)
        seg.set_current("pct")
        tc.add_header("全程趋势", seg, caption="静态回放")
        trend = TrendPlot(live=False)
        trend.setMinimumHeight(190)
        ppm = float(meas.get("px_per_mm") or self.settings.get("px_per_mm", 0.0) or 0.0)
        trend.set_px_per_mm(ppm)
        trend.set_baseline(float(base_px) if base_px else None)
        trend.load_static(samples, events)
        trend.set_metric("pct")
        seg.changed.connect(lambda m, tr=trend: tr.set_metric(str(m)))
        # metric labels are handled inside TrendPlot; baseline & axis update automatically
        self._trend = trend
        self._seg_metric = seg
        tc.body.addWidget(trend, 1)
        self.host_lay.addWidget(tc, 1)

        # ---------------- bottom row: events + snapshots
        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(10)
        bottom.addWidget(self._build_events_card(d, events), 5)
        bottom.addWidget(self._build_snapshots_card(d, snaps), 6)
        self.host_lay.addLayout(bottom, 0)

    def _build_events_card(self, d: Path, events: List[Dict[str, Any]]) -> Card:
        card = Card(margins=(14, 10, 14, 10), spacing=6)
        card.setMinimumHeight(196)
        card.add_header("事件与标记", Pill(f"{len(events)} 条", "violet" if events else "muted"))
        scroll = QScrollArea()
        scroll.setObjectName("VScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedHeight(138)
        inner = QWidget()
        inner.setObjectName("Transparent")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(0)
        if not events:
            empty = muted("此会话没有事件标记。\n记录中点击「开始溶胀 / 溶胀平衡 / 溶液更换 / 异常干扰 / 自定义…」即可写入。", wrap=True)
            lay.addWidget(empty)
            lay.addStretch(1)
        else:
            dots = {"start": theme.GREEN, "stop": theme.TEXT_3, "preset": theme.VIOLET,
                    "custom": theme.VIOLET, "snapshot": theme.ACCENT, "system": theme.AMBER,
                    "baseline": theme.BLUE}
            for ev in events:
                row = QFrame()
                row.setObjectName("EventRow")
                rl = QHBoxLayout(row)
                rl.setContentsMargins(0, 5, 0, 5)
                rl.setSpacing(6)
                t = float(ev.get("elapsed_s", 0.0) or 0.0)
                tl = QLabel(fmt_elapsed(t))
                tl.setStyleSheet(f"color: #B4C8DA; font-family: '{theme.mono_family()}'; font-size: 11px;")
                tl.setFixedWidth(56)
                rl.addWidget(tl)
                dot = QLabel("●")
                dot.setStyleSheet(f"color: {dots.get(str(ev.get('kind') or ''), theme.VIOLET)}; font-size: 10px;")
                rl.addWidget(dot)
                text = str(ev.get("label") or "事件")
                extra = str(ev.get("note") or "").strip()
                lbl = QLabel(text + (f"  ·  {extra}" if extra else ""))
                lbl.setStyleSheet(f"color: {theme.TEXT}; font-size: 12px; font-weight: 600;")
                lbl.setToolTip(f"{fmt_started({'started_at': ''})}{fmt_elapsed(t)}  ·  {text}" + (f"\n{extra}" if extra else ""))
                lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
                rl.addWidget(lbl, 1)
                snap = ev.get("snapshot")
                if snap:
                    btn = QPushButton("快照")
                    btn.setObjectName("LinkBtn")
                    btn.setCursor(Qt.PointingHandCursor)
                    btn.setFocusPolicy(Qt.NoFocus)
                    btn.setToolTip("查看该事件时刻保存的原始灰度快照")
                    path = d / str(snap)
                    btn.clicked.connect(lambda checked=False, p=path, tx=text: open_image_preview(self.window(), str(p), f"快照 · {tx}"))
                    rl.addWidget(btn, 0)
                lay.addWidget(row)
            lay.addStretch(1)
        scroll.setWidget(inner)
        card.body.addWidget(scroll)
        return card

    def _build_snapshots_card(self, d: Path, snaps: List[str]) -> Card:
        card = Card(margins=(14, 10, 14, 10), spacing=6)
        card.setMinimumHeight(196)
        card.add_header("快照原图", Pill(f"{len(snaps)} 张", "info" if snaps else "muted"))
        if not snaps:
            msg = muted("此会话没有快照。\n记录中会按「快照间隔」自动保存；也可在事件按钮中保存带标记的快照。", wrap=True)
            card.body.addWidget(msg)
            card.body.addStretch(1)
            return card
        shown = snaps[-THUMB_LIMIT:]
        if len(snaps) > len(shown):
            note = QLabel(f"显示最近 {len(shown)} 张 / 共 {len(snaps)} 张 · 全部保存在 snapshots/ 目录")
            note.setObjectName("Muted")
            card.body.addWidget(note)
        scroll = QScrollArea()
        scroll.setObjectName("HScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedHeight(140)
        inner = QWidget()
        inner.setObjectName("Transparent")
        lay = QHBoxLayout(inner)
        lay.setContentsMargins(0, 0, 0, 4)
        lay.setSpacing(8)
        for rel in shown:
            path = d / rel
            btn = QToolButton()
            btn.setObjectName("ThumbBtn")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setFixedSize(178, 126)
            btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            btn.setIconSize(QSize(158, 92))
            pm = load_thumb_pixmap(path, 158, 92)
            if not pm.isNull():
                btn.setIcon(QIcon(pm))
            base = Path(rel).name
            label = base[:-4] if base.lower().endswith(".png") else base
            fm = btn.fontMetrics()
            btn.setText(fm.elidedText(label, Qt.ElideMiddle, 158))
            btn.setToolTip(f"{rel}\n点击查看原始灰度快照")
            btn.clicked.connect(lambda checked=False, p=path, lb=label: open_image_preview(self.window(), str(p), f"快照 · {lb}"))
            lay.addWidget(btn)
        lay.addStretch(1)
        scroll.setWidget(inner)
        card.body.addWidget(scroll, 1)
        return card

    # ------------------------------------------------------------------ #
    # Actions
    # ------------------------------------------------------------------ #
    def _export(self, d: Path, name: str) -> None:
        default = str(Path.home() / "Desktop" / f"{name}.csv")
        if not (Path.home() / "Desktop").exists():
            default = str(Path.home() / f"{name}.csv")
        path, _ = QFileDialog.getSaveFileName(self, "导出 CSV 时序", default, "CSV 文件 (*.csv);;所有文件 (*)")
        if not path:
            return
        try:
            ok = export_csv(d, path)
        except Exception as e:
            ok = False
            toast(self.window(), "error", "导出失败", str(e), 3600)
            return
        if ok:
            toast(self.window(), "ok", "CSV 已导出", str(path), 3200)
        else:
            toast(self.window(), "error", "导出失败", "未找到 timeseries.csv，可能会话不完整。", 3600)

    def _open_folder(self, d: Path) -> None:
        try:
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(d))):
                toast(self.window(), "warn", "无法打开文件夹", str(d), 3000)
        except Exception as e:
            toast(self.window(), "warn", "无法打开文件夹", str(e), 3000)

    def _delete(self, d: Path, active: bool = False) -> None:
        if active:
            toast(self.window(), "warn", "会话正在记录", "请先在工作台停止记录，再删除该会话。", 3000)
            return
        meta = self._meta_by_dir(str(d)) or {}
        name = str(meta.get("name") or d.name)
        ok = confirm(self.window(), "删除会话",
                     f"将永久删除会话「{name}」及其 CSV、元数据与全部快照。\n\n{str(d)}\n\n此操作不可撤销。",
                     ok_text="永久删除", danger=True)
        if not ok:
            return
        try:
            shutil.rmtree(d)
        except Exception as e:
            toast(self.window(), "error", "删除失败", str(e), 4000)
            return
        self._current_dir = None
        self.refresh()
        self.sessionsChanged.emit()
        toast(self.window(), "ok", "会话已删除", name, 2400)
