# -*- coding: utf-8 -*-
"""Modal dialogs in the FrameK visual language (frameless, dark, rounded)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Tuple

import numpy as np
from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QImage, QPixmap,
                           QPainter, QPainterPath)
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFrame,
                               QGraphicsDropShadowEffect, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QSizePolicy, QVBoxLayout,
                               QWidget)

from .. import security, theme


class BaseDialog(QDialog):
    def __init__(self, parent, title: str, width: int = 440, sub: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("Dialog")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self._drag_off: Optional[QPoint] = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 24)
        self.card = QFrame()
        self.card.setObjectName("DialogCard")
        self.card.setFixedWidth(int(width))
        outer.addWidget(self.card)
        try:
            sh = QGraphicsDropShadowEffect(self.card)
            sh.setBlurRadius(38)
            sh.setOffset(0, 8)
            sh.setColor(QColor(0, 0, 0, 160))
            self.card.setGraphicsEffect(sh)
        except Exception:
            pass
        self.body = QVBoxLayout(self.card)
        self.body.setContentsMargins(22, 16, 22, 20)
        self.body.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(8)
        self._title = QLabel(title)
        self._title.setObjectName("DialogTitle")
        head.addWidget(self._title)
        head.addStretch(1)
        btn_x = QPushButton("✕")
        btn_x.setObjectName("IconBtn")
        btn_x.setFixedSize(28, 28)
        btn_x.setCursor(Qt.PointingHandCursor)
        btn_x.setFocusPolicy(Qt.NoFocus)
        btn_x.setToolTip("关闭 (Esc)")
        btn_x.clicked.connect(self.reject)
        head.addWidget(btn_x)
        self.body.addLayout(head)
        if sub:
            lbl = QLabel(sub)
            lbl.setObjectName("DialogText")
            lbl.setWordWrap(True)
            self.body.addWidget(lbl)

    def add_buttons(self, ok_text: str = "确定", cancel_text: str = "取消", ok_style: str = "AccentBtn",
                    ok: Optional[QPushButton] = None) -> QPushButton:
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        if cancel_text:
            b = QPushButton(cancel_text)
            b.setObjectName("GhostBtn")
            b.setMinimumHeight(36)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(self.reject)
            row.addWidget(b)
        if ok is None:
            ok = QPushButton(ok_text)
            ok.setMinimumHeight(36)
            ok.setMinimumWidth(92)
            ok.setCursor(Qt.PointingHandCursor)
            ok.setDefault(True)
        ok.setObjectName(ok_style)
        ok.clicked.connect(self.accept)
        row.addWidget(ok)
        self.body.addLayout(row)
        self._ok = ok
        return ok

    def center_on_parent(self) -> None:
        self.adjustSize()
        parent = self.parentWidget()
        screen = None
        try:
            screen = (parent.window().screen() if parent is not None else None) or QApplication.primaryScreen()
        except Exception:
            screen = QApplication.primaryScreen()
        if parent is not None:
            w = parent.window()
            cx, cy = w.frameGeometry().center().x(), w.frameGeometry().center().y()
        elif screen is not None:
            g = screen.availableGeometry()
            cx, cy = g.center().x(), g.center().y()
        else:
            return
        x = cx - self.width() // 2
        y = cy - self.height() // 2
        if screen is not None:
            g = screen.availableGeometry()
            x = max(g.left() + 6, min(x, g.right() - self.width() - 6))
            y = max(g.top() + 6, min(y, g.bottom() - self.height() - 6))
        self.move(x, y)

    def exec(self) -> int:
        self.center_on_parent()
        return super().exec()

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


def _error_label() -> QLabel:
    lbl = QLabel("")
    lbl.setObjectName("DialogError")
    lbl.setWordWrap(True)
    lbl.setMinimumHeight(18)
    return lbl


class TextPromptDialog(BaseDialog):
    def __init__(self, parent, title: str, label: str, default: str = "", placeholder: str = "",
                 ok_text: str = "确定", max_len: int = 60, sub: str = "") -> None:
        super().__init__(parent, title, width=420, sub=sub)
        lbl = QLabel(label)
        lbl.setObjectName("DialogText")
        self.body.addWidget(lbl)
        self.edit = QLineEdit()
        self.edit.setMaxLength(int(max_len))
        self.edit.setText(default or "")
        self.edit.setPlaceholderText(placeholder)
        self.edit.setMinimumHeight(38)
        self.edit.setStyleSheet("font-size: 13px; padding: 6px 10px;")
        self.body.addWidget(self.edit)
        self._ok = self.add_buttons(ok_text=ok_text)
        self.edit.textChanged.connect(lambda t: self._ok.setEnabled(bool(t.strip())))
        self._ok.setEnabled(bool((default or "").strip()))
        self.edit.returnPressed.connect(self._accept)
        self._ok.clicked.disconnect()
        self._ok.clicked.connect(self._accept)

    def _accept(self) -> None:
        if self.edit.text().strip():
            self.accept()

    def exec(self) -> int:
        r = super().exec()
        return r

    def value(self) -> str:
        return self.edit.text().strip()


def get_text(parent, title: str, label: str, default: str = "", placeholder: str = "",
             ok_text: str = "确定", max_len: int = 60, sub: str = "") -> Optional[str]:
    d = TextPromptDialog(parent, title, label, default, placeholder, ok_text, max_len, sub)
    try:
        if d.exec() == QDialog.Accepted:
            return d.value()
        return None
    finally:
        d.deleteLater()


class ConfirmDialog(BaseDialog):
    def __init__(self, parent, title: str, text: str, ok_text: str = "确认", danger: bool = False) -> None:
        super().__init__(parent, title, width=420)
        lbl = QLabel(text)
        lbl.setObjectName("DialogText")
        lbl.setWordWrap(True)
        lbl.setMinimumWidth(340)
        lbl.setStyleSheet("font-size: 13px; line-height: 150%;")
        self.body.addWidget(lbl)
        self.add_buttons(ok_text=ok_text, ok_style="DangerBtn" if danger else "AccentBtn")


def confirm(parent, title: str, text: str, ok_text: str = "确认", danger: bool = False) -> bool:
    d = ConfirmDialog(parent, title, text, ok_text, danger)
    try:
        return d.exec() == QDialog.Accepted
    finally:
        d.deleteLater()


class StartSessionDialog(BaseDialog):
    def __init__(self, parent, default_name: str, target_dir: str) -> None:
        super().__init__(parent, "开始记录会话", width=470,
                         sub="记录会写入 CSV 时序、会话元数据与快照原图，构成可复核的证据链。")
        k1 = QLabel("实验名称")
        k1.setObjectName("FieldLabel")
        self.body.addWidget(k1)
        self.name_edit = QLineEdit(default_name)
        self.name_edit.setMaxLength(40)
        self.name_edit.setMinimumHeight(38)
        self.name_edit.setStyleSheet("font-size: 13px; padding: 6px 10px;")
        self.body.addWidget(self.name_edit)
        k2 = QLabel("样品 / 备注（可选）")
        k2.setObjectName("FieldLabel")
        self.body.addWidget(k2)
        self.note_edit = QLineEdit("")
        self.note_edit.setMaxLength(120)
        self.note_edit.setPlaceholderText("例如：PAAm 水凝胶 10% / DI 水 / 25 ℃")
        self.note_edit.setMinimumHeight(38)
        self.note_edit.setStyleSheet("font-size: 13px; padding: 6px 10px;")
        self.body.addWidget(self.note_edit)
        path_lbl = QLabel(f"保存位置：{target_dir}")
        path_lbl.setObjectName("Muted")
        path_lbl.setWordWrap(True)
        self.body.addWidget(path_lbl)
        self._ok = self.add_buttons(ok_text="开始记录")
        self.name_edit.textChanged.connect(lambda t: self._ok.setEnabled(bool(t.strip())))
        self.name_edit.returnPressed.connect(self._accept)
        self.note_edit.returnPressed.connect(self._accept)
        self._ok.clicked.disconnect()
        self._ok.clicked.connect(self._accept)

    def _accept(self) -> None:
        if self.name_edit.text().strip():
            self.accept()

    def values(self) -> Tuple[str, str]:
        return self.name_edit.text().strip(), self.note_edit.text().strip()


class ChangePinDialog(BaseDialog):
    def __init__(self, parent) -> None:
        super().__init__(parent, "修改访问 PIN", width=420,
                         sub="PIN 为 4–12 位纯数字；仅保存新的加盐哈希，旧 PIN 与明文不会落盘。")
        self._msg = ""
        lbl = QLabel("当前 PIN")
        lbl.setObjectName("FieldLabel")
        self.body.addWidget(lbl)
        self.old_edit = self._field("当前 PIN", False)
        self.body.addWidget(self.old_edit)
        lbl = QLabel("新 PIN")
        lbl.setObjectName("FieldLabel")
        self.body.addWidget(lbl)
        self.new_edit = self._field("新 PIN（4–12 位纯数字）", True)
        self.body.addWidget(self.new_edit)
        lbl = QLabel("确认新 PIN")
        lbl.setObjectName("FieldLabel")
        self.body.addWidget(lbl)
        self.conf_edit = self._field("再次输入新 PIN", True)
        self.body.addWidget(self.conf_edit)
        self.err = _error_label()
        self.body.addWidget(self.err)
        self._ok = self.add_buttons(ok_text="更新 PIN")
        self._ok.clicked.disconnect()
        self._ok.clicked.connect(self._apply)
        self.conf_edit.returnPressed.connect(self._apply)
        self.new_edit.returnPressed.connect(self.conf_edit.setFocus)

    def _field(self, placeholder: str, digit_guard: bool) -> QLineEdit:
        le = QLineEdit()
        le.setEchoMode(QLineEdit.Password)
        le.setMaxLength(12)
        le.setPlaceholderText(placeholder)
        le.setMinimumHeight(36)
        le.setAlignment(Qt.AlignCenter)
        le.setStyleSheet(f"letter-spacing: 7px; font-family: '{theme.num_family()}'; font-size: 15px;")
        le.textEdited.connect(lambda t, e=le: self._guard(t, e, digit_guard))
        return le

    def _guard(self, text: str, edit: QLineEdit, digit_guard: bool) -> None:
        clean = "".join(ch for ch in text if ch.isdigit())[:12]
        if clean != text:
            edit.setText(clean)
        self.err.setText("")

    def _apply(self) -> None:
        old = self.old_edit.text()
        new = self.new_edit.text()
        conf = self.conf_edit.text()
        if not old:
            self.err.setText("请输入当前 PIN")
            return
        if not security.validate_pin(new):
            self.err.setText("新 PIN 需为 4–12 位纯数字")
            return
        if new != conf:
            self.err.setText("两次输入的新 PIN 不一致")
            return
        if new == old:
            self.err.setText("新 PIN 不能与当前 PIN 相同")
            return
        ok, msg = security.set_new_pin(new, old_pin=old)
        self._msg = msg
        if not ok:
            self.err.setText(msg)
            return
        self.accept()

    def message(self) -> str:
        return self._msg


class ImagePreviewDialog(BaseDialog):
    """Load and show a recorded snapshot (Unicode paths safe)."""

    def __init__(self, parent, path: str, title: str = "快照预览") -> None:
        super().__init__(parent, title, width=820)
        self.path = str(path)
        self.body.setSpacing(10)
        self._img_lbl = QLabel("正在载入…")
        self._img_lbl.setAlignment(Qt.AlignCenter)
        self._img_lbl.setMinimumSize(640, 420)
        self._img_lbl.setStyleSheet("background: #05090D; border: 1px solid #16283A; border-radius: 10px; color: #607A92;")
        self.body.addWidget(self._img_lbl, 1)
        self._info = QLabel("")
        self._info.setObjectName("Muted")
        self.body.addWidget(self._info)
        row = QHBoxLayout()
        row.setSpacing(8)
        btn_folder = QPushButton("打开所在文件夹")
        btn_folder.setObjectName("GhostBtn")
        btn_folder.setMinimumHeight(34)
        btn_folder.setCursor(Qt.PointingHandCursor)
        btn_folder.clicked.connect(self._open_folder)
        row.addWidget(btn_folder)
        row.addStretch(1)
        btn_close = QPushButton("关闭")
        btn_close.setObjectName("AccentBtn")
        btn_close.setMinimumHeight(34)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        self.body.addLayout(row)
        self._load()

    def _load(self) -> None:
        try:
            import cv2
            raw = np.fromfile(self.path, dtype=np.uint8)
            img = cv2.imdecode(raw, cv2.IMREAD_UNCHANGED)
            if img is None:
                raise ValueError("无法解码图像")
            if img.ndim == 3:
                img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.shape[2] >= 3 else img[..., 0]
            img = np.ascontiguousarray(img)
            if img.dtype != np.uint8:
                img = cv2.normalize(img, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
            h, w = img.shape[:2]
            qimg = QImage(img.data, w, h, img.strides[0], QImage.Format_Grayscale8).copy()
            self._pix = QPixmap.fromImage(qimg)
            self._orig = (w, h)
            self._info.setText(f"{Path(self.path).name}   ·   原始灰度 {w}×{h}   ·   存档未经过显示增强")
            self._rescale()
        except Exception as e:
            self._pix = None
            self._info.setText(f"无法载入图像：{e}")
            self._img_lbl.setText("无法载入图像")

    def _rescale(self) -> None:
        if getattr(self, "_pix", None) is None:
            return
        avail = QSize(760, 520)
        pm = self._pix.scaled(avail, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self._img_lbl.setPixmap(pm)
        self._img_lbl.setMinimumSize(760, 520)

    def _open_folder(self) -> None:
        try:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.path).parent)))
        except Exception:
            pass


def open_image_preview(parent, path: str, title: str = "快照预览") -> None:
    d = ImagePreviewDialog(parent, path, title)
    try:
        d.exec()
    finally:
        d.deleteLater()
