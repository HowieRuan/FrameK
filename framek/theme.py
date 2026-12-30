# -*- coding: utf-8 -*-
"""Visual language for FrameK: a dark optical-instrument theme.

Palette rationale
-----------------
* Near-black graphite surfaces keep attention on the image and the numbers.
* A single teal accent means "live / valid measurement".
* Amber is reserved for recording and warnings, red for faults, violet for
  user events — colour always carries meaning, never decoration.
* Bahnschrift (DIN-style) is used for readouts and Consolas for identifiers,
  giving the UI the feel of a laboratory instrument rather than a web page.
"""
from __future__ import annotations

import sys
from typing import Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

# --------------------------------------------------------------------------- #
# Tokens
# --------------------------------------------------------------------------- #
BG = "#070B10"
BG_DEEP = "#05080C"
SURFACE = "#0C141D"
SURFACE_2 = "#101C29"
SURFACE_3 = "#162737"
INSET = "#091018"
HAIR = "#1A2A3B"
HAIR_STRONG = "#294258"
TEXT = "#E9F2F9"
TEXT_2 = "#93A9BF"
TEXT_3 = "#607A92"
ACCENT = "#36D6BF"
ACCENT_HI = "#8DF3E4"
ACCENT_DARK = "#0F3A39"
AMBER = "#F4B740"
AMBER_BG = "#2B1F0E"
RED = "#FF6070"
RED_BG = "#2C1418"
GREEN = "#4CDE9C"
BLUE = "#5EAEFF"
VIOLET = "#A78BFA"


_FAMILY_CACHE: dict = {}


def _available_family(*names: str) -> str:
    key = names
    if key in _FAMILY_CACHE:
        return _FAMILY_CACHE[key]
    chosen = names[-1]
    try:
        from PySide6.QtGui import QGuiApplication
        if QGuiApplication.instance() is not None:
            fams = set(QFontDatabase.families())
            for n in names:
                if n in fams:
                    chosen = n
                    break
            _FAMILY_CACHE[key] = chosen
    except Exception:
        pass
    return chosen


def ui_family() -> str:
    return _available_family("Microsoft YaHei UI", "Segoe UI", "PingFang SC", "Noto Sans CJK SC", "Arial")


def num_family() -> str:
    return _available_family("Bahnschrift", "DIN Alternate", "Segoe UI", "Arial")


def mono_family() -> str:
    return _available_family("Consolas", "Cascadia Mono", "DejaVu Sans Mono", "Courier New")


def font(size: int = 10, weight: QFont.Weight = QFont.Normal, family: Optional[str] = None,
         spacing: float = 0.0) -> QFont:
    f = QFont(family or ui_family())
    f.setPixelSize(int(size))
    f.setWeight(weight)
    if spacing:
        f.setLetterSpacing(QFont.AbsoluteSpacing, float(spacing))
    return f


def num_font(size: int = 24, weight: QFont.Weight = QFont.DemiBold, spacing: float = 0.0) -> QFont:
    return font(size, weight, num_family(), spacing)


def apply_app_font(app) -> None:
    f = QFont(ui_family())
    f.setPixelSize(13)
    app.setFont(f)


# --------------------------------------------------------------------------- #
# Global stylesheet
# --------------------------------------------------------------------------- #
def _build_qss() -> str:
    return f"""
QMainWindow#MainWindow {{ background: {BG}; }}
QWidget#RootPage, QWidget#Transparent {{ background: transparent; }}

QLabel {{ background: transparent; color: {TEXT}; }}
QLabel#CardTitle {{ color: #D7E6F2; font-size: 12px; font-weight: 700; letter-spacing: 1px; }}
QLabel#FieldLabel {{ color: {TEXT_2}; font-size: 12px; }}
QLabel#Muted {{ color: {TEXT_3}; font-size: 11px; }}
QLabel#Tiny {{ color: {TEXT_3}; font-size: 11px; }}
QLabel#Mono {{ color: #A8BED2; font-family: "{mono_family()}"; font-size: 11px; }}
QLabel#Unit {{ color: {TEXT_3}; font-size: 12px; font-weight: 600; }}
QLabel#PageTitle {{ color: {TEXT}; font-size: 22px; font-weight: 700; }}
QLabel#PageSub {{ color: {TEXT_2}; font-size: 12px; }}
QLabel#Wordmark {{ color: {TEXT}; font-family: "{num_family()}"; font-size: 17px; font-weight: 700; letter-spacing: 3px; }}

QFrame#Card {{ background: {SURFACE}; border: 1px solid {HAIR}; border-radius: 14px; }}
QFrame#Inset {{ background: {INSET}; border: 1px solid #142232; border-radius: 10px; }}
QFrame#HLine {{ background: {HAIR}; border: none; max-height: 1px; min-height: 1px; }}
QFrame#VLine {{ background: {HAIR}; border: none; max-width: 1px; min-width: 1px; }}
QFrame#AccentBar {{ background: {ACCENT}; border: none; border-radius: 1px; }}
QFrame#HeaderBar {{ background: #080E15; border-bottom: 1px solid #142130; }}
QFrame#FooterBar {{ background: {BG_DEEP}; border-top: 1px solid #121E2C; }}
QFrame#ImageFrame {{ background: #04070A; border: 1px solid {HAIR}; border-radius: 14px; }}
QFrame#ViewBar {{ background: rgba(8, 14, 21, 224); border: 1px solid #1E3246; border-radius: 10px; }}

QFrame#LockCard {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #101C29, stop:1 #0A121B); border: 1px solid #233A50; border-radius: 22px; }}
QLabel#LockWord {{ color: #E9F2F9; font-family: "{num_family()}"; font-size: 16px; font-weight: 700; letter-spacing: 3px; }}
QLabel#LockTitle {{ color: {TEXT}; font-size: 23px; font-weight: 700; }}
QLabel#LockSub {{ color: {TEXT_2}; font-size: 12px; }}
QLabel#LockMsg {{ font-size: 12px; font-weight: 600; color: {TEXT_3}; }}
QLabel#LockFoot {{ color: #5C7690; font-size: 11px; }}
QLabel#LockInfo {{ background: #0B1824; border: 1px solid #1C3348; border-radius: 10px; padding: 11px 13px; color: #A9BFD2; font-size: 12px; }}
QLineEdit#PinField {{ background: #08121B; border: 1px solid #1E3449; border-radius: 9px; padding: 4px 10px; color: {TEXT}; }}
QLineEdit#PinField:focus {{ border-color: #2C7772; background: #0A1620; }}
QPushButton#WinBtn, QPushButton#WinCloseBtn {{ background: transparent; border: 1px solid transparent; border-radius: 7px; color: #7F96AC; font-size: 13px; font-weight: 700; padding: 0px; }}
QPushButton#WinBtn:hover {{ background: #16283A; border-color: #243A50; color: #DCE9F4; }}
QPushButton#WinBtn:pressed {{ background: #0E1A27; }}
QPushButton#WinCloseBtn:hover {{ background: #7A2330; border-color: #A83242; color: #FFE8EA; }}
QPushButton#WinCloseBtn:pressed {{ background: #5C1822; }}

QFrame#DialogCard {{ background: #0D1925; border: 1px solid #263E55; border-radius: 16px; }}
QLabel#DialogTitle {{ color: {TEXT}; font-size: 16px; font-weight: 700; }}
QLabel#DialogText {{ color: {TEXT_2}; font-size: 12px; }}
QLabel#DialogError {{ color: {RED}; font-size: 12px; font-weight: 600; }}
QPushButton#LinkBtn {{ background: transparent; border: none; color: {TEXT_2}; font-size: 11px; font-weight: 600; padding: 2px 4px; }}
QPushButton#LinkBtn:hover {{ color: {ACCENT_HI}; }}
QPushButton#LinkBtn:disabled {{ color: #3E5367; }}

QLabel#BigValue {{ color: {TEXT}; font-family: "{num_family()}"; font-size: 46px; font-weight: 600; }}
QLabel#BigUnit {{ color: {TEXT_3}; font-size: 15px; font-weight: 600; }}
QLabel#DeltaValue {{ font-family: "{num_family()}"; font-size: 25px; font-weight: 600; }}
QLabel#MetricKey {{ color: {TEXT_3}; font-size: 10px; font-weight: 600; letter-spacing: 0.5px; }}
QLabel#MetricVal {{ color: #D2E2F0; font-family: "{num_family()}"; font-size: 15px; font-weight: 600; }}
QFrame#Tile {{ background: {INSET}; border: 1px solid #16283A; border-radius: 10px; }}

QLabel#ClockTime {{ color: {TEXT}; font-family: "{num_family()}"; font-size: 17px; font-weight: 600; letter-spacing: 0.5px; }}
QLabel#ClockDate {{ color: {TEXT_3}; font-size: 10px; }}
QLabel#FooterText {{ color: {TEXT_2}; font-size: 11px; }}
QLabel#FooterMono {{ color: #B4C8DA; font-family: "{mono_family()}"; font-size: 11px; }}

QPushButton#EventBtn {{ background: #0E1A26; border: 1px solid #1D3247; color: #C4D6E6; border-radius: 8px; padding: 6px 6px; font-size: 12px; font-weight: 600; }}
QPushButton#EventBtn:hover {{ background: #132638; border-color: #2C4C69; color: {TEXT}; }}
QPushButton#EventBtn:pressed {{ background: #0A141E; }}
QPushButton#EventBtn:disabled {{ color: #42566A; border-color: #132030; }}
QPushButton#EventBtn[tone="snap"] {{ color: {ACCENT_HI}; border-color: #1D4E4C; background: #0C2226; }}
QPushButton#EventBtn[tone="snap"]:hover {{ background: #103035; border-color: #2A6A65; }}

QListWidget#PlainList {{ background: transparent; border: none; outline: none; }}
QListWidget#PlainList::item {{ border: none; padding: 0; margin: 0; }}
QListWidget#PlainList::item:selected {{ background: transparent; }}
QTextEdit#NoteEdit {{ background: {INSET}; border: 1px solid #1C2E42; border-radius: 8px; padding: 6px 8px; color: {TEXT}; font-size: 12px; }}

QLabel#Pill {{ border-radius: 9px; padding: 2px 8px; font-size: 11px; font-weight: 700; }}
QLabel#Pill[tone="ok"] {{ background: #0E2E2A; color: #74EBD7; border: 1px solid #1B564E; }}
QLabel#Pill[tone="warn"] {{ background: {AMBER_BG}; color: {AMBER}; border: 1px solid #5C441C; }}
QLabel#Pill[tone="bad"] {{ background: {RED_BG}; color: {RED}; border: 1px solid #5C2831; }}
QLabel#Pill[tone="info"] {{ background: #0E2338; color: {BLUE}; border: 1px solid #1F4468; }}
QLabel#Pill[tone="violet"] {{ background: #1E1836; color: #C4B0FF; border: 1px solid #3B2F6B; }}
QLabel#Pill[tone="muted"] {{ background: #101B27; color: {TEXT_2}; border: 1px solid {HAIR}; }}

QPushButton#NavTab {{ background: transparent; border: none; color: #8198AE; font-size: 13px; font-weight: 600; padding: 7px 14px; border-radius: 8px; }}
QPushButton#NavTab:hover {{ color: #DCE9F4; background: #0F1A25; }}
QPushButton#NavTab:checked {{ color: {ACCENT_HI}; background: #0E2530; }}

QPushButton#GhostBtn {{ background: #0F1A26; border: 1px solid #1F3246; color: #C9DBEA; border-radius: 8px; padding: 6px 12px; font-size: 12px; font-weight: 600; }}
QPushButton#GhostBtn:hover {{ background: #14273A; border-color: #2D4C66; }}
QPushButton#GhostBtn:pressed {{ background: #0B1520; }}
QPushButton#GhostBtn:disabled {{ color: #465B6E; border-color: #162331; background: #0B131C; }}
QPushButton#GhostBtn:checked {{ color: {ACCENT_HI}; border-color: #1F6159; background: #0E2A2D; }}

QPushButton#AccentBtn {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #46E0CA, stop:1 #1EA9A3); color: #032321; border: none; border-radius: 9px; padding: 8px 16px; font-weight: 700; font-size: 13px; }}
QPushButton#AccentBtn:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #63EDDA, stop:1 #29BCB3); }}
QPushButton#AccentBtn:pressed {{ background: #1A918D; }}
QPushButton#AccentBtn:disabled {{ background: #143138; color: #5A8587; }}

QPushButton#RecordBtn {{ background: #2B1F0F; border: 1px solid #6A4A1E; color: {AMBER}; border-radius: 9px; padding: 8px 14px; font-weight: 700; font-size: 13px; }}
QPushButton#RecordBtn:hover {{ background: #3A2912; border-color: #8B6326; }}
QPushButton#RecordBtn[recording="true"] {{ background: #521C22; border: 1px solid #A53A46; color: #FFD9DC; }}
QPushButton#RecordBtn[recording="true"]:hover {{ background: #66222A; }}
QPushButton#RecordBtn:disabled {{ background: #17120B; border-color: #2D2415; color: #6C5A3B; }}

QPushButton#DangerBtn {{ background: #2A1418; border: 1px solid #5E2932; color: #FF9CA5; border-radius: 8px; padding: 6px 12px; font-size: 12px; font-weight: 600; }}
QPushButton#DangerBtn:hover {{ background: #3A1A20; }}

QPushButton#IconBtn {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 5px 8px; color: {TEXT_2}; font-size: 12px; font-weight: 600; }}
QPushButton#IconBtn:hover {{ background: #122030; border-color: #1F354B; color: {TEXT}; }}
QPushButton#IconBtn:checked {{ background: #0E2A2D; border-color: #1F6159; color: {ACCENT_HI}; }}
QPushButton#IconBtn:disabled {{ color: #3F5366; }}

QPushButton#SegBtn {{ background: transparent; border: none; border-radius: 7px; padding: 5px 6px; color: #8198AE; font-size: 12px; font-weight: 600; }}
QPushButton#SegBtn:hover {{ color: {TEXT}; }}
QPushButton#SegBtn:checked {{ background: #15303A; color: {ACCENT_HI}; font-weight: 700; }}
QFrame#Seg {{ background: {INSET}; border: 1px solid #162535; border-radius: 9px; }}

QPushButton#KeyBtn {{ background: #101C29; border: 1px solid #1C2E42; border-radius: 12px; color: {TEXT}; font-family: "{num_family()}"; font-size: 22px; font-weight: 500; }}
QPushButton#KeyBtn:hover {{ background: #15293C; border-color: #2E4F69; }}
QPushButton#KeyBtn:pressed {{ background: #0B1622; }}
QPushButton#KeyBtn:disabled {{ color: #3E5367; background: #0B131C; border-color: #131F2C; }}
QPushButton#KeyAct {{ background: #0C1621; border: 1px solid #172839; border-radius: 12px; color: {TEXT_2}; font-size: 13px; font-weight: 600; }}
QPushButton#KeyAct:hover {{ background: #122233; color: {TEXT}; }}
QPushButton#KeyAct:disabled {{ color: #3A4E62; }}
QPushButton#UnlockBtn {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3FDFC9, stop:1 #1FA9A2); color: #032321; border: none; border-radius: 12px; padding: 11px 18px; font-size: 14px; font-weight: 700; }}
QPushButton#UnlockBtn:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #62EFDC, stop:1 #2CBDB4); }}
QPushButton#UnlockBtn:pressed {{ background: #1B9692; }}
QPushButton#UnlockBtn:disabled {{ background: #11262D; color: #547A7D; }}

QPushButton#SelectBtn {{ background: {INSET}; border: 1px solid #1C2E42; border-radius: 9px; color: {TEXT}; text-align: left; padding: 7px 10px; font-size: 12px; font-weight: 600; }}
QPushButton#SelectBtn:hover {{ border-color: #2D4C66; background: #0B1621; }}
QPushButton#SelectBtn:disabled {{ color: #4A6074; border-color: #142131; }}
QPushButton#SelectBtn::menu-indicator {{ image: none; width: 0px; }}

QComboBox {{ background: {INSET}; border: 1px solid #1C2E42; border-radius: 8px; color: {TEXT}; padding: 5px 10px; }}
QMenu {{ background: #0D1824; border: 1px solid #223850; border-radius: 10px; padding: 6px; color: {TEXT}; }}
QMenu::item {{ padding: 7px 22px 7px 12px; border-radius: 6px; font-size: 12px; color: #C8DAE9; }}
QMenu::item:selected {{ background: #15303A; color: {ACCENT_HI}; }}
QMenu::item:disabled {{ color: #4A6074; }}
QMenu::separator {{ height: 1px; background: #1A2B3D; margin: 5px 6px; }}

QLineEdit {{ background: {INSET}; border: 1px solid #1C2E42; border-radius: 8px; padding: 6px 10px; color: {TEXT}; selection-background-color: #1B5A59; selection-color: #FFFFFF; font-size: 12px; }}
QLineEdit:focus {{ border-color: #2C6E6A; }}
QLineEdit:disabled {{ color: #4A6074; }}
QLineEdit#SearchBox {{ padding-left: 10px; }}

QDoubleSpinBox, QSpinBox {{ background: {INSET}; border: 1px solid #1C2E42; border-radius: 7px; padding: 4px 6px; color: {TEXT}; font-family: "{num_family()}"; font-size: 13px; font-weight: 600; selection-background-color: #1B5A59; }}
QDoubleSpinBox:focus, QSpinBox:focus {{ border-color: #2C6E6A; }}
QDoubleSpinBox:disabled, QSpinBox:disabled {{ color: #4A6074; border-color: #142131; }}
QDoubleSpinBox::up-button, QSpinBox::up-button, QDoubleSpinBox::down-button, QSpinBox::down-button {{ width: 14px; border: none; background: transparent; }}
QDoubleSpinBox::up-arrow, QSpinBox::up-arrow {{ image: none; border-left: 3px solid transparent; border-right: 3px solid transparent; border-bottom: 4px solid #6A859E; margin-bottom: 2px; }}
QDoubleSpinBox::down-arrow, QSpinBox::down-arrow {{ image: none; border-left: 3px solid transparent; border-right: 3px solid transparent; border-top: 4px solid #6A859E; margin-top: 2px; }}
QDoubleSpinBox::up-arrow:disabled, QSpinBox::up-arrow:disabled {{ border-bottom-color: #2E3F50; }}
QDoubleSpinBox::down-arrow:disabled, QSpinBox::down-arrow:disabled {{ border-top-color: #2E3F50; }}

QScrollArea#PanelScroll {{ background: transparent; border: none; }}
QScrollArea#PanelScroll > QWidget > QWidget {{ background: transparent; }}
QScrollArea#PanelScroll QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px 0; }}
QScrollArea#PanelScroll QScrollBar::handle:vertical {{ background: #22384C; border-radius: 3px; min-height: 30px; }}
QScrollArea#PanelScroll QScrollBar::handle:vertical:hover {{ background: #31506A; }}
QScrollArea#PanelScroll QScrollBar::add-line:vertical, QScrollArea#PanelScroll QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollArea#PanelScroll QScrollBar::add-page:vertical, QScrollArea#PanelScroll QScrollBar::sub-page:vertical {{ background: transparent; }}

QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #203548; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #2F4D67; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #203548; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}

QToolTip {{ background: #0F1C29; color: #DCE9F4; border: 1px solid #2A445D; padding: 5px 8px; border-radius: 6px; }}

QListWidget#RecordList {{ background: transparent; border: none; outline: none; }}
QListWidget#RecordList::item {{ border: none; margin: 0 0 6px 0; padding: 0; background: transparent; }}
QListWidget#RecordList::item:selected {{ background: transparent; }}

QFrame#SessionItem {{ background: #0B1621; border: 1px solid #17293B; border-radius: 10px; }}
QFrame#SessionItem:hover {{ border-color: #2B4862; background: #0D1B28; }}
QFrame#SessionItem[sel="true"] {{ background: #0E232D; border: 1px solid #2C7A73; }}
QLabel#DetailTitle {{ color: {TEXT}; font-size: 20px; font-weight: 700; }}
QLabel#DetailNote {{ color: {TEXT_2}; font-size: 12px; }}
QToolButton#ThumbBtn {{ background: #091018; border: 1px solid #1A2A3B; border-radius: 10px; color: #93A9BF; font-size: 11px; padding: 6px 4px; }}
QToolButton#ThumbBtn:hover {{ border-color: #2C7A73; background: #0C1A24; color: #E9F2F9; }}
QToolButton#ThumbBtn:pressed {{ background: #071018; }}
QScrollArea#HScroll, QScrollArea#VScroll {{ background: transparent; border: none; }}
QScrollArea#HScroll > QWidget > QWidget, QScrollArea#VScroll > QWidget > QWidget {{ background: transparent; }}
QScrollArea#VScroll QScrollBar:vertical {{ width: 6px; }}
QFrame#EmptyState {{ background: #0A121B; border: 1px dashed #1D3044; border-radius: 14px; }}
QFrame#EventRow {{ background: transparent; border: none; border-bottom: 1px solid #142334; }}
"""


_QSS_CACHE: Optional[str] = None


def app_qss() -> str:
    global _QSS_CACHE
    if _QSS_CACHE is None:
        _QSS_CACHE = _build_qss()
    return _QSS_CACHE


def repolish(w: QWidget) -> None:
    try:
        w.style().unpolish(w)
        w.style().polish(w)
        w.update()
    except Exception:
        pass


def set_pill(label, text: str, tone: str = "muted") -> None:
    """Update a QLabel used as a status pill (tone: ok|warn|bad|info|violet|muted)."""
    label.setText(text)
    label.setProperty("tone", tone)
    repolish(label)


def apply_windows_dark_titlebar(widget: QWidget) -> None:
    """Request a dark native title bar on Windows 10/11 (best effort)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        dwm = ctypes.windll.dwmapi
        value = ctypes.c_int(1)
        # 20: DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 2004+), 19: older builds
        for attr in (20, 19):
            try:
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
            except Exception:
                pass
        # 35/36: caption / text colour (Windows 11)
        caption = ctypes.c_int(0x00150E08)  # COLORREF 0x00BBGGRR of #080E15
        text = ctypes.c_int(0x00F9F2E9)
        try:
            dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), ctypes.sizeof(caption))
            dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text), ctypes.sizeof(text))
        except Exception:
            pass
    except Exception:
        pass


def save_window_icon(path: str) -> None:
    """Create a simple branded app icon pixmap (used for taskbar/window icon)."""
    size = 64
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#0C1A24"))
    p.drawRoundedRect(QRectF(0, 0, size, size), 14, 14)
    p.setBrush(Qt.NoBrush)
    p.setPen(QColor("#36D6BF"))
    from PySide6.QtGui import QPen
    pen = QPen(QColor("#36D6BF"), 4.2)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.drawArc(QRectF(14, 14, 36, 36), 35 * 16, 110 * 16)
    p.drawArc(QRectF(14, 14, 36, 36), 215 * 16, 110 * 16)
    p.drawLine(11, 32, 53, 32)
    p.setPen(QPen(QColor("#F4B740"), 4.2, Qt.SolidLine, Qt.RoundCap))
    p.drawPoint(32, 32)
    p.end()
    try:
        pm.save(path, "PNG")
    except Exception:
        pass
