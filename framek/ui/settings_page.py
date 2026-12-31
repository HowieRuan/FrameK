# -*- coding: utf-8 -*-
"""Settings page: security, measurement defaults, storage, display and diagnostics."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from .. import APP_NAME, APP_NAME_CN, REPO_URL, __version__, security, theme
from ..cameras import backend_diagnostics
from ..paths import (DEFAULT_SESSIONS_DIR, GENTL_DIR, PIN_SOURCE_FILE, find_manual,
                     sessions_dir)
from ..widgets import (BrandMark, Card, ParamSlider, Pill, SelectButton,
                       StatusDot, divider, make_switch, muted, toast)
from .dialogs import ChangePinDialog, confirm


class SettingsPage(QWidget):
    settingsChanged = Signal()
    pinChanged = Signal()

    def __init__(self, settings: Dict[str, Any], save_settings_cb: Callable[[], None], parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("RootPage")
        self.settings = settings
        self._save_settings = save_settings_cb
        self._loading = True
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(260)
        self._save_timer.timeout.connect(self._commit)
        self._build_ui()
        self._load_values()
        self._loading = False

    # ================================================================== #
    # Layout helpers
    # ================================================================== #
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setObjectName("PanelScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll)

        inner = QWidget()
        inner.setObjectName("Transparent")
        il = QHBoxLayout(inner)
        il.setContentsMargins(12, 10, 12, 18)
        il.setSpacing(0)
        il.addStretch(1)
        col = QWidget()
        col.setObjectName("Transparent")
        col.setMaximumWidth(1060)
        col.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        cl = QVBoxLayout(col)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(10)
        il.addWidget(col, 12)
        il.addStretch(1)
        scroll.setWidget(inner)

        cl.addWidget(self._build_security_card())
        cl.addWidget(self._build_measure_card())
        cl.addWidget(self._build_display_card())
        cl.addWidget(self._build_diag_card())
        cl.addWidget(self._build_about_card())
        cl.addStretch(1)

    def _row(self, title: str, desc: str, right: QWidget) -> QWidget:
        w = QWidget()
        w.setObjectName("Transparent")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(18)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)
        t = QLabel(title)
        t.setStyleSheet(f"color: {theme.TEXT}; font-size: 13px; font-weight: 600;")
        left.addWidget(t)
        d = QLabel(desc)
        d.setObjectName("Muted")
        d.setWordWrap(True)
        d.setMinimumWidth(260)
        left.addWidget(d)
        lay.addLayout(left, 1)
        lay.addWidget(right, 0, Qt.AlignVCenter)
        return w

    def _sep(self) -> QFrame:
        return divider()

    # ================================================================== #
    # Cards
    # ================================================================== #
    def _build_security_card(self) -> Card:
        card = Card(margins=(18, 14, 18, 14), spacing=11)
        card.add_header("访问控制", caption="PIN 门禁")
        # auto lock
        self.sel_lock = SelectButton("15 分钟")
        self.sel_lock.setFixedWidth(250)
        self.sel_lock.changed.connect(self._on_auto_lock_changed)
        card.body.addWidget(self._row(
            "空闲自动锁定",
            "在设定时间内无鼠标 / 键盘操作即自动锁定，仅隐藏界面回到 PIN 锁屏。正在进行的实验记录不会中断：相机流、分析、CSV 与快照继续在后台写入；未在记录时则关闭相机流并释放设备。",
            self.sel_lock))
        card.body.addWidget(self._sep())
        # PIN buttons
        btns = QWidget()
        btns.setObjectName("Transparent")
        bl = QHBoxLayout(btns)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(8)
        self.btn_change_pin = QPushButton("修改 PIN…")
        self.btn_change_pin.setObjectName("GhostBtn")
        self.btn_change_pin.setMinimumHeight(34)
        self.btn_change_pin.setCursor(Qt.PointingHandCursor)
        self.btn_change_pin.clicked.connect(self._change_pin)
        bl.addWidget(self.btn_change_pin)
        self.btn_import_pin = QPushButton("从文件导入 PIN…")
        self.btn_import_pin.setObjectName("GhostBtn")
        self.btn_import_pin.setMinimumHeight(34)
        self.btn_import_pin.setCursor(Qt.PointingHandCursor)
        self.btn_import_pin.setToolTip("从纯文本 PIN 文件重新导入（仅保存加盐哈希，替换当前 PIN）")
        self.btn_import_pin.clicked.connect(self._import_pin)
        bl.addWidget(self.btn_import_pin)
        card.body.addWidget(self._row(
            "访问 PIN",
            "PIN 仅以加盐 scrypt 哈希保存；连续输错会递增等待时间并跨重启保持。导入文件会替换当前 PIN。",
            btns))
        return card

    def _build_measure_card(self) -> Card:
        card = Card(margins=(18, 14, 18, 14), spacing=11)
        card.add_header("测量与记录", caption="默认参数")
        self.ps_rate = ParamSlider("", 2.0, 30.0, 1.0, 0, " Hz", inline=True)
        self.ps_rate.setFixedWidth(360)
        self.ps_rate.setToolTip("测量与写入 CSV 的频率（Hz）；相机帧率可以更高，分析只取最新帧")
        self.ps_rate.valueChanged.connect(lambda v: self._slider_changed("analysis_rate_hz", float(v)))
        card.body.addWidget(self._row(
            "分析频率",
            "每秒对最新一帧做边缘检测并写入趋势 / CSV 的次数（2–30 Hz）。提高可捕捉更快变化，也会增加记录体积。",
            self.ps_rate))
        card.body.addWidget(self._sep())

        self.ps_ppm = ParamSlider("", 0.0, 2000.0, 0.05, 2, " px/mm", inline=True)
        self.ps_ppm.setFixedWidth(360)
        self.ps_ppm.setToolTip("1 mm 对应的像素数（px/mm）。0 表示未标定，此时溶胀率仍可用，但不显示毫米读数与标尺。")
        self.ps_ppm.valueChanged.connect(lambda v: self._slider_changed("px_per_mm", float(v)))
        card.body.addWidget(self._row(
            "像素标定 (px/mm)",
            "1 mm 对应的像素数。填 0 = 未标定：溶胀率照常计算，毫米读数、毫米趋势与画面比例尺隐藏。",
            self.ps_ppm))
        card.body.addWidget(self._sep())

        self.ps_snap = ParamSlider("", 0.0, 60.0, 0.5, 1, " s", inline=True)
        self.ps_snap.setFixedWidth(360)
        self.ps_snap.setToolTip("记录中自动保存原始灰度快照的间隔；0 = 关闭自动快照（事件与手动快照始终可用）")
        self.ps_snap.valueChanged.connect(lambda v: self._slider_changed("snapshot_interval_s", float(v)))
        card.body.addWidget(self._row(
            "自动快照间隔",
            "记录期间按该间隔把原始灰度帧（未经显示增强）保存到会话 snapshots/ 目录；0 表示关闭。事件与手动快照不受影响。",
            self.ps_snap))
        card.body.addWidget(self._sep())

        dir_box = QWidget()
        dir_box.setObjectName("Transparent")
        dl = QVBoxLayout(dir_box)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(6)
        self.lbl_sessions = QLabel("")
        self.lbl_sessions.setObjectName("Mono")
        self.lbl_sessions.setWordWrap(True)
        self.lbl_sessions.setMaximumWidth(430)
        self.lbl_sessions.setAlignment(Qt.AlignRight)
        dl.addWidget(self.lbl_sessions)
        drow = QHBoxLayout()
        drow.setContentsMargins(0, 0, 0, 0)
        drow.setSpacing(8)
        drow.addStretch(1)
        b1 = QPushButton("更改目录…")
        b1.setObjectName("GhostBtn")
        b1.setMinimumHeight(32)
        b1.setCursor(Qt.PointingHandCursor)
        b1.clicked.connect(self._choose_sessions_dir)
        drow.addWidget(b1)
        b2 = QPushButton("恢复默认")
        b2.setObjectName("GhostBtn")
        b2.setMinimumHeight(32)
        b2.setCursor(Qt.PointingHandCursor)
        b2.clicked.connect(self._default_sessions_dir)
        drow.addWidget(b2)
        dl.addLayout(drow)
        card.body.addWidget(self._row(
            "记录目录",
            "会话（CSV、元数据、快照）保存的根目录；更改后对之后新建的会话生效，已有会话保留在原处。",
            dir_box))
        return card

    def _build_display_card(self) -> Card:
        card = Card(margins=(18, 14, 18, 14), spacing=11)
        card.add_header("画面显示", caption="仅影响观看")
        self.sw_enhance = make_switch(True)
        self.sw_enhance.setToolTip("对显示画面做 0.4%–99.6% 稳健线性拉伸；测量与存档始终使用原始灰度")
        self.sw_enhance.checkedChanged.connect(self._on_enhance_changed)
        card.body.addWidget(self._row(
            "低照度显示增强",
            "把当前画面直方图的 0.4% / 99.6% 分位点拉伸到 0–255，便于看清暗样品。测量、趋势与存档快照始终使用未经增强的原始灰度。",
            self.sw_enhance))
        return card

    def _build_diag_card(self) -> Card:
        card = Card(margins=(18, 14, 18, 14), spacing=9)
        pill = Pill("检测", "muted")
        self.pill_diag = pill
        card.add_header("相机后端诊断", pill, caption="按本机已安装 SDK 检测")
        self.diag_box = QVBoxLayout()
        self.diag_box.setContentsMargins(0, 0, 0, 0)
        self.diag_box.setSpacing(5)
        card.body.addLayout(self.diag_box)
        row = QHBoxLayout()
        row.setContentsMargins(0, 3, 0, 0)
        row.setSpacing(8)
        hint = QLabel("厂商 SDK 与 GenTL Producer (.cti) 由本机安装，不随本应用分发；通用 GenTL 会按环境变量与常见安装目录查找。")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        row.addWidget(hint, 1)
        b_ref = QPushButton("重新检测")
        b_ref.setObjectName("GhostBtn")
        b_ref.setMinimumHeight(32)
        b_ref.setCursor(Qt.PointingHandCursor)
        b_ref.clicked.connect(self.refresh_diagnostics)
        row.addWidget(b_ref)
        b_dir = QPushButton("打开 gentl 目录")
        b_dir.setObjectName("GhostBtn")
        b_dir.setMinimumHeight(32)
        b_dir.setCursor(Qt.PointingHandCursor)
        b_dir.setToolTip("把 .cti Producer 文件放入此目录，或在设置中配置 FRAMEK_GENTL_PATH")
        b_dir.clicked.connect(self._open_gentl_dir)
        row.addWidget(b_dir)
        card.body.addLayout(row)
        return card

    def _build_about_card(self) -> Card:
        card = Card(margins=(18, 14, 18, 14), spacing=9)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(12)
        top.addWidget(BrandMark(46), 0, Qt.AlignTop)
        tbox = QVBoxLayout()
        tbox.setContentsMargins(0, 0, 0, 0)
        tbox.setSpacing(1)
        name = QLabel(f"{APP_NAME}  ·  {APP_NAME_CN}")
        name.setStyleSheet(f"color: {theme.TEXT}; font-family: '{theme.num_family()}'; font-size: 18px; font-weight: 700; letter-spacing: 1px;")
        tbox.addWidget(name)
        slogan = QLabel(f"v{__version__}  ·  Every frame, a measurement.")
        slogan.setStyleSheet(f"color: {theme.ACCENT_HI}; font-size: 12px; font-weight: 600;")
        tbox.addWidget(slogan)
        desc = QLabel("面向原位光学观测与溶胀 / 形变测量的 PIN 门禁测量工作站：统一接入工业相机，"
                      "自跟踪虚拟千分尺实时量宽（自动 / 固定卡尺、自动 / 手动阈值），"
                      "趋势、事件标记、原始快照与 CSV 时序构成可复核的证据链。")
        desc.setObjectName("Muted")
        desc.setWordWrap(True)
        tbox.addWidget(desc)
        top.addLayout(tbox, 1)
        card.body.addLayout(top)
        card.body.addWidget(self._sep())
        grid = QHBoxLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)
        cols = [
            ("相机后端", "大恒 Galaxy SDK · 海康机器人 MVS<br>通用 GenTL / GenICam（Harvesters）<br>UVC / OpenCV · 图像与视频文件 · 合成演示"),
            ("技术栈", "PySide6 · PySide6-Fluent-Widgets<br>pyqtgraph · OpenCV · NumPy<br>Harvesters · GenICam · PyInstaller · Inno Setup"),
            ("许可与声明", "GPL-3.0-or-later 开源许可<br>合成演示数据始终标注“非实测”<br>厂商 SDK 不随应用分发，需单独安装"),
        ]
        for title, body in cols:
            col = QVBoxLayout()
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(3)
            h = QLabel(title)
            h.setStyleSheet(f"color: {theme.TEXT}; font-size: 12px; font-weight: 700;")
            col.addWidget(h)
            b = QLabel(body)
            b.setObjectName("Muted")
            b.setTextFormat(Qt.RichText)
            b.setWordWrap(True)
            col.addWidget(b)
            grid.addLayout(col, 1)
        card.body.addLayout(grid)
        links = QHBoxLayout()
        links.setContentsMargins(0, 2, 0, 0)
        links.setSpacing(8)
        self.btn_manual = QPushButton("使用说明书")
        self.btn_manual.setObjectName("GhostBtn")
        self.btn_manual.setMinimumHeight(32)
        self.btn_manual.setCursor(Qt.PointingHandCursor)
        self.btn_manual.setToolTip("打开随程序附带的使用说明书（离线）；未找到时打开 GitHub 上的在线版本")
        self.btn_manual.clicked.connect(self._open_manual)
        links.addWidget(self.btn_manual)
        self.btn_github = QPushButton("GitHub 项目主页")
        self.btn_github.setObjectName("GhostBtn")
        self.btn_github.setMinimumHeight(32)
        self.btn_github.setCursor(Qt.PointingHandCursor)
        self.btn_github.setToolTip(REPO_URL)
        self.btn_github.clicked.connect(self._open_repo)
        links.addWidget(self.btn_github)
        links.addStretch(1)
        card.body.addLayout(links)
        return card

    def _open_manual(self) -> None:
        try:
            p = find_manual()
            url = QUrl.fromLocalFile(str(p)) if p is not None else QUrl(f"{REPO_URL}/blob/main/docs/MANUAL.md")
            if not QDesktopServices.openUrl(url):
                toast(self.window(), "warn", "无法打开说明书", str(p) if p is not None else url.toString(), 3200)
        except Exception as e:
            toast(self.window(), "warn", "无法打开说明书", str(e), 3200)

    def _open_repo(self) -> None:
        try:
            if not QDesktopServices.openUrl(QUrl(REPO_URL)):
                toast(self.window(), "warn", "无法打开浏览器", REPO_URL, 3200)
        except Exception as e:
            toast(self.window(), "warn", "无法打开浏览器", str(e), 3200)

    # ================================================================== #
    # Values / saving
    # ================================================================== #
    def reload(self) -> None:
        """Re-read values from the shared settings dict (e.g. after toolbar toggle)."""
        self._loading = True
        try:
            self._load_values()
        finally:
            self._loading = False

    def _load_values(self) -> None:
        self._load_lock_select()
        self.ps_rate.set_value(float(self.settings.get("analysis_rate_hz", 10.0) or 10.0))
        self.ps_ppm.set_value(float(self.settings.get("px_per_mm", 0.0) or 0.0))
        self.ps_snap.set_value(float(self.settings.get("snapshot_interval_s", 2.0) or 0.0))
        self._refresh_dir_label()
        sw = self.sw_enhance
        sw.blockSignals(True)
        sw.setChecked(bool(self.settings.get("display_enhance", True)))
        sw.blockSignals(False)

    def _load_lock_select(self) -> None:
        val = self.settings.get("auto_lock_minutes", 15)
        try:
            v = float(val)
        except Exception:
            v = 15.0
        if v <= 0:
            v = 1.0
        items = [("1", "1 分钟 · 快速验证"), ("5", "5 分钟"), ("10", "10 分钟"),
                 ("15", "15 分钟 · 推荐"), ("30", "30 分钟"), ("60", "60 分钟")]
        key = f"{v:g}"
        if key not in [k for k, _ in items]:
            items.append((key, f"{v:g} 分钟（当前）"))
            items.sort(key=lambda kv: float(kv[0]))
        self.sel_lock.blockSignals(True)
        self.sel_lock.set_items(items, key)
        self.sel_lock.blockSignals(False)

    def _on_auto_lock_changed(self, key: str) -> None:
        if self._loading:
            return
        try:
            v = float(key)
        except Exception:
            return
        self.settings["auto_lock_minutes"] = int(v) if float(v).is_integer() else v
        self._commit()

    def _slider_changed(self, key: str, value: float) -> None:
        if self._loading:
            return
        self.settings[key] = float(value)
        self._save_timer.start()

    def _on_enhance_changed(self, checked: bool) -> None:
        if self._loading:
            return
        self.settings["display_enhance"] = bool(checked)
        self._commit()

    def _commit(self) -> None:
        self._save_timer.stop()
        try:
            self._save_settings()
        except Exception:
            pass
        self.settingsChanged.emit()

    def flush_settings(self) -> None:
        """Commit pending debounced slider edits (call before lock / exit)."""
        if self._save_timer.isActive():
            self._save_timer.stop()
            try:
                self._save_settings()
            except Exception:
                pass
            self.settingsChanged.emit()

    def _refresh_dir_label(self) -> None:
        try:
            p = sessions_dir(self.settings)
        except Exception:
            p = DEFAULT_SESSIONS_DIR
        self.lbl_sessions.setWordWrap(False)
        full = str(p)
        self.lbl_sessions.setToolTip(full)
        try:
            fm = self.lbl_sessions.fontMetrics()
            self.lbl_sessions.setText(fm.elidedText(full, Qt.ElideMiddle, 420))
        except Exception:
            self.lbl_sessions.setText(full)

    # ================================================================== #
    # Actions
    # ================================================================== #
    def _change_pin(self) -> None:
        dlg = ChangePinDialog(self.window())
        try:
            res = dlg.exec()
            msg = dlg.message()
        finally:
            dlg.deleteLater()
        if res:
            toast(self.window(), "ok", "访问 PIN 已更新", msg or "仅保存新的加盐哈希；下次锁定后使用新 PIN。", 3200)
            self.pinChanged.emit()
        else:
            # A failed old-PIN check increments the persistent throttle.  Never
            # echo any PIN material here.
            if msg and "当前 PIN 不正确" in msg:
                toast(self.window(), "warn", "PIN 未更新", msg, 3000)
            self.pinChanged.emit()

    def _import_pin(self) -> None:
        start = str(PIN_SOURCE_FILE.parent if PIN_SOURCE_FILE.parent.exists() else Path.home())
        path, _ = QFileDialog.getOpenFileName(self, "选择包含 PIN 的文本文件", start, "文本文件 (*.txt);;所有文件 (*)")
        if not path:
            return
        ok = confirm(self.window(), "导入 PIN 文件",
                     "将从所选文本文件读取 4–12 位纯数字 PIN，并替换当前访问 PIN。\n"
                     "系统只保存新的加盐 scrypt 哈希，不保存明文；旧 PIN 立即失效。\n\n继续导入？",
                     ok_text="导入并替换")
        if not ok:
            return
        try:
            security.import_pin_file(path)
        except Exception as e:
            toast(self.window(), "error", "导入 PIN 失败", str(e), 4200)
            return
        self._load_lock_select()
        toast(self.window(), "ok", "访问 PIN 已更新", "已根据所选文件重新生成加盐哈希；下次锁定后生效。", 3200)
        self.pinChanged.emit()

    def _choose_sessions_dir(self) -> None:
        cur = sessions_dir(self.settings)
        path = QFileDialog.getExistingDirectory(self, "选择记录根目录", str(cur))
        if not path:
            return
        self.settings["sessions_dir"] = path
        self._refresh_dir_label()
        self._commit()

    def _default_sessions_dir(self) -> None:
        if not str(self.settings.get("sessions_dir") or "").strip():
            self._refresh_dir_label()
            return
        self.settings["sessions_dir"] = ""
        self._refresh_dir_label()
        self._commit()
        toast(self.window(), "info", "记录目录已恢复默认", str(DEFAULT_SESSIONS_DIR), 2400)

    def refresh_diagnostics(self) -> None:
        while self.diag_box.count():
            item = self.diag_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        try:
            rows = backend_diagnostics()
        except Exception as e:
            rows = [{"key": "diag", "label": "诊断", "detail": "", "ok": False, "message": str(e)}]
        n_ok = 0
        for r in rows:
            ok = bool(r.get("ok"))
            n_ok += 1 if ok else 0
            f = QFrame()
            f.setObjectName("Inset")
            fl = QHBoxLayout(f)
            fl.setContentsMargins(10, 6, 10, 6)
            fl.setSpacing(8)
            dot = StatusDot(theme.GREEN if ok else theme.RED, pulsing=False)
            dot.setFixedSize(16, 16)
            fl.addWidget(dot, 0, Qt.AlignTop)
            txt = QWidget()
            txt.setObjectName("Transparent")
            tl = QVBoxLayout(txt)
            tl.setContentsMargins(0, 0, 0, 0)
            tl.setSpacing(1)
            title = QLabel(f"{r.get('label', r.get('key', ''))}  ·  {r.get('detail', '')}")
            title.setStyleSheet(f"color: {theme.TEXT}; font-size: 12px; font-weight: 600;")
            tl.addWidget(title)
            msg = QLabel(str(r.get("message") or ""))
            msg.setObjectName("Muted")
            msg.setWordWrap(True)
            tl.addWidget(msg)
            fl.addWidget(txt, 1)
            self.diag_box.addWidget(f)
        self.pill_diag.set(f"{n_ok}/{len(rows)} 可用", "ok" if n_ok == len(rows) else ("warn" if n_ok else "bad"))

    def _open_gentl_dir(self) -> None:
        try:
            GENTL_DIR.mkdir(parents=True, exist_ok=True)
            ok = QDesktopServices.openUrl(QUrl.fromLocalFile(str(GENTL_DIR)))
            if not ok:
                toast(self.window(), "warn", "无法打开目录", str(GENTL_DIR), 3000)
        except Exception as e:
            toast(self.window(), "error", "无法打开目录", str(e), 3600)
