# -*- coding: utf-8 -*-
"""Application bootstrap and the PIN lock ↔ main window controller.

Security invariant
------------------
At startup only :class:`LockScreen` exists.  The main window (and with it every
camera backend, worker thread and live image) is constructed *after* a
successful PIN verification.  Locking destroys the main window, stops the
capture worker and releases the device; the lock screen remains the only
window while locked.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from PySide6.QtCore import QEvent, QObject, QPoint, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from . import APP_NAME, APP_NAME_CN, __version__, theme
from .paths import load_settings, save_settings
from .ui.lock_screen import LockScreen
from .ui.main_window import MainWindow
from .widgets import app_icon

import warnings

_ACTIVITY_EVENTS = {
    QEvent.MouseButtonPress,
    QEvent.MouseButtonRelease,
    QEvent.MouseButtonDblClick,
    QEvent.MouseMove,
    QEvent.Wheel,
    QEvent.KeyPress,
    QEvent.KeyRelease,
    QEvent.TouchBegin,
    QEvent.TouchUpdate,
}


class FrameKController(QObject):
    """Owns the lock screen, and creates/destroys the main window around it."""

    def __init__(self, app: QApplication) -> None:
        super().__init__(app)
        self.app = app
        self.settings: Dict[str, Any] = load_settings()
        self.main: Optional[MainWindow] = None
        self.lock = LockScreen()
        self._quitting = False
        self._in_modal_lock = False
        self._modal_tries = 0
        self._last_activity = time.monotonic()
        self._lock_reason = ""
        self._idle_timer = QTimer(self)
        self._idle_timer.setInterval(250)
        self._idle_timer.timeout.connect(self._on_idle_tick)
        self.lock.unlocked.connect(self._on_unlocked)
        self.lock.set_background_provider(self._background_status)
        self.lock.installEventFilter(self)
        self.app.installEventFilter(self)
        self.app.aboutToQuit.connect(self._on_about_to_quit)

    def _background_status(self):
        """(recording_in_background, elapsed_s, reason) reported to the lock screen.

        True only while the workspace is hidden behind the lock screen *and* a
        recording session is still running in the background.
        """
        w = self.main
        if self._quitting or w is None or not w.isHidden():
            return (False, 0.0, "")
        try:
            wb = w.workbench
            if wb.is_recording():
                return (True, float(wb.recording_elapsed()), self._lock_reason or "idle")
        except Exception:
            pass
        return (False, 0.0, "")

    # ================================================================== #
    # Startup / persistence
    # ================================================================== #
    def start(self) -> None:
        self.lock.reload("startup")
        self.lock.show()
        self.lock.raise_()
        self.lock.activateWindow()
        self.lock.setFocus(Qt.OtherFocusReason)

    def _save_settings(self) -> None:
        try:
            save_settings(self.settings)
        except Exception:
            pass

    def _idle_minutes(self) -> float:
        try:
            v = float(self.settings.get("auto_lock_minutes", 15) or 15)
        except Exception:
            v = 15.0
        if not (v > 0):
            v = 15.0
        return min(24 * 60.0, max(1.0, v))

    # ================================================================== #
    # Unlock → build the main window
    # ================================================================== #
    def _on_unlocked(self) -> None:
        if self._quitting:
            return
        w = self.main
        if w is not None:
            # A recording kept running in the background while locked: the
            # workspace is still alive.  Bring the very same window back without
            # touching the camera, the analysis timers or the session writer.
            try:
                self.lock.hide()
            except Exception:
                pass
            try:
                if w.isMinimized():
                    w.showNormal()
                else:
                    w.show()
                w.raise_()
                w.activateWindow()
                w.setFocus(Qt.OtherFocusReason)
            except Exception:
                pass
            self._last_activity = time.monotonic()
            self._in_modal_lock = False
            self._modal_tries = 0
            self._idle_timer.start()
            self._on_idle_tick()
            return
        self.lock.hide()
        prefer = str(self.settings.get("last_source") or "").strip() or None
        try:
            w = MainWindow(self.settings, self._save_settings, prefer_source=prefer)
        except Exception as e:
            # Extremely defensive: if the workspace cannot be built, return to
            # the lock screen rather than leaving a half-created window around.
            self.lock.reload("startup")
            self.lock._show_reason_message(f"无法启动工作区：{e}", "bad")
            self.lock.show()
            return
        self.main = w
        w.lockRequested.connect(lambda: self._lock("manual"))
        w.closeRequested.connect(lambda: self._lock("manual"))
        w.quitRequested.connect(self.quit)
        self._place_main(w)
        w.show()
        w.raise_()
        w.activateWindow()
        self._last_activity = time.monotonic()
        self._in_modal_lock = False
        self._modal_tries = 0
        self._idle_timer.start()
        self._on_idle_tick()

    def _place_main(self, w: MainWindow) -> None:
        try:
            scr = QGuiApplication.screenAt(QPoint(*_cursor_pos())) or QGuiApplication.primaryScreen()
            if scr is None:
                w.resize(1640, 912)
                return
            avail = scr.availableGeometry()
            width = min(1640, max(1280, avail.width() - 24))
            height = min(912, max(760, avail.height() - 70))
            w.resize(width, height)
            # Place so the native title bar + frame stays inside the work area.
            x = avail.x() + max(0, (avail.width() - width) // 2)
            y = avail.y() + max(0, (avail.height() - (height + 32)) // 2)
            w.move(x, y)
        except Exception:
            pass

    # ================================================================== #
    # Main window → lock (destroy main window, release camera)
    # ================================================================== #
    def _lock(self, reason: str = "manual") -> None:
        if self._quitting:
            return
        if self.main is None:
            return
        self._idle_timer.stop()
        self._in_modal_lock = False
        self._modal_tries = 0
        self._lock_reason = reason
        w = self.main

        # An experiment that is being recorded must never be interrupted by a
        # lock.  Only hide the workspace behind the PIN lock screen; the camera
        # worker, analysis timers, CSV rows and snapshot writer keep running in
        # the background.  (Quitting the app still stops and finalises it.)
        keep_running = False
        try:
            keep_running = bool(w.workbench.is_recording())
        except Exception:
            keep_running = False
        if keep_running:
            try:
                w.hide()
            except Exception:
                pass
            try:
                self.lock.reload(reason)
                self.lock.show()
                self.lock.raise_()
                self.lock.activateWindow()
                self.lock.setFocus(Qt.OtherFocusReason)
            except Exception:
                pass
            return

        note = {"idle": "空闲自动锁定", "manual": "手动锁定"}.get(reason, "应用退出")
        self.main = None
        # Hide the live view first; nothing from the session is visible once
        # the lock transition begins.
        try:
            w.hide()
        except Exception:
            pass
        try:
            self.lock.reload(reason)
            self.lock.show()
            self.lock.raise_()
            self.lock.activateWindow()
            self.lock.setFocus(Qt.OtherFocusReason)
        except Exception:
            pass
        try:
            w.prepare_forced_close(note)
        except Exception:
            pass
        try:
            w.close()
            w.deleteLater()
        except Exception:
            pass

    # ================================================================== #
    # Idle auto-lock
    # ================================================================== #
    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        et = event.type()
        if obj is self.lock and et == QEvent.Close and not self._quitting:
            # Alt+F4 / close on the lock screen quits the application cleanly.
            QTimer.singleShot(0, self.quit)
            return False
        if self.main is not None and not self._quitting and et in _ACTIVITY_EVENTS:
            self._last_activity = time.monotonic()
        return False

    def _on_idle_tick(self) -> None:
        w = self.main
        if w is None or self._quitting or not self._idle_timer.isActive() or w.isHidden():
            return
        minutes = self._idle_minutes()
        total = minutes * 60.0
        remaining = total - (time.monotonic() - self._last_activity)
        if remaining > 0:
            w.set_lock_countdown(remaining)
            self._in_modal_lock = False
            self._modal_tries = 0
            return
        w.set_lock_countdown(0.0)
        if not self._in_modal_lock:
            self._in_modal_lock = True
            self._modal_tries = 0
        # A modal dialog (session name, PIN change, file dialog, …) cannot be
        # destroyed underneath its nested event loop: dismiss it first, then
        # lock as soon as control returns.
        modal = QApplication.activeModalWidget()
        if modal is not None and modal is not w:
            if self._modal_tries < 25:
                self._modal_tries += 1
                try:
                    modal.reject()
                except Exception:
                    try:
                        modal.close()
                    except Exception:
                        pass
                QTimer.singleShot(60, self._on_idle_tick)
                return
        self._lock("idle")

    # ================================================================== #
    # Quit
    # ================================================================== #
    def _teardown_main(self, note: str) -> None:
        w = self.main
        self.main = None
        if w is None:
            return
        try:
            w.hide()
        except Exception:
            pass
        try:
            w.prepare_forced_close(note)
        except Exception:
            pass
        try:
            w.close()
            w.deleteLater()
        except Exception:
            pass

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._idle_timer.stop()
        self._teardown_main("应用退出")
        try:
            self.lock.hide()
        except Exception:
            pass
        self.app.quit()

    def _on_about_to_quit(self) -> None:
        self._quitting = True
        self._idle_timer.stop()
        self._teardown_main("应用退出")


def _cursor_pos():
    try:
        from PySide6.QtGui import QCursor
        p = QCursor.pos()
        return p.x(), p.y()
    except Exception:
        return 0, 0


def create_application(argv=None) -> QApplication:
    # Reuse an existing QApplication (e.g. when tests or embedding code already
    # created one) instead of failing with "a QApplication instance already exists".
    app = QApplication.instance()
    if app is None:
        app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(f"{APP_NAME} · {APP_NAME_CN}")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("FrameK")
    app.setWindowIcon(app_icon())
    try:
        app.setStyle("Fusion")
    except Exception:
        pass
    theme.apply_app_font(app)
    app.setStyleSheet(theme.app_qss())
    # Fluent widgets (only the InfoBar toast is still used) default to a light
    # palette; switch them to dark so notifications match the instrument theme.
    try:
        from qfluentwidgets import Theme, setTheme, setThemeColor  # type: ignore
        setTheme(Theme.DARK)
        setThemeColor(theme.ACCENT)
    except Exception:
        pass
    app.setQuitOnLastWindowClosed(False)
    return app


def run(argv=None) -> int:
    # pyqtgraph 0.13.7 + PySide 6.7 emit a harmless RuntimeWarning while a
    # deleted ViewBox disconnects Qt's destroyed() signal on window teardown.
    warnings.filterwarnings("ignore", message=r"Failed to disconnect .*destroyed", category=RuntimeWarning)
    app = create_application(argv)
    controller = FrameKController(app)
    controller.start()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(run())
