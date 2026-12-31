# -*- coding: utf-8 -*-
"""PIN-gate smoke test (offscreen Qt): the main window must not exist before unlock.

Runs fully isolated in a temporary config folder, so it never touches the real
PIN hash, settings or sessions.  No camera backend is started (the device scan
is disabled in this test), so it also runs on machines without any camera.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TEMP_PIN = "4826"


class TestPinGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="framek_ui_")
        base = Path(cls.tmp.name)

        from framek import paths, security
        cls._orig = (paths.CONFIG_DIR, paths.SECURITY_FILE, paths.LOCK_STATE_FILE,
                     paths.SETTINGS_FILE, paths.DEFAULT_SESSIONS_DIR,
                     security.CONFIG_DIR, security.SECURITY_FILE, security.LOCK_STATE_FILE)
        paths.CONFIG_DIR = base
        paths.SECURITY_FILE = base / "security.json"
        paths.LOCK_STATE_FILE = base / "lock_state.json"
        paths.SETTINGS_FILE = base / "settings.json"
        paths.DEFAULT_SESSIONS_DIR = base / "sessions"
        security.CONFIG_DIR = base
        security.SECURITY_FILE = paths.SECURITY_FILE
        security.LOCK_STATE_FILE = paths.LOCK_STATE_FILE
        security.save_security(security.hash_pin(TEMP_PIN))
        security.reset_throttle()

        from PySide6.QtWidgets import QApplication
        from framek.app import FrameKController, create_application
        from framek.ui.main_window import MainWindow
        from framek.ui.workbench import WorkbenchPage
        cls.QApplication = QApplication
        cls.MainWindow = MainWindow
        cls._orig_startup = WorkbenchPage.startup
        WorkbenchPage.startup = lambda self, prefer_key=None: None  # no hardware scan

        cls.app = create_application([])
        cls.ctl = FrameKController(cls.app)
        cls.ctl.settings["sessions_dir"] = str(base / "sessions")
        cls.ctl.start()
        cls.app.processEvents()

    @classmethod
    def tearDownClass(cls):
        from framek import paths, security
        from framek.ui.workbench import WorkbenchPage
        WorkbenchPage.startup = cls._orig_startup
        try:
            cls.ctl._quitting = False
            cls.ctl.quit()
        except Exception:
            pass
        for w in list(cls.QApplication.topLevelWidgets()):
            try:
                w.deleteLater()
            except Exception:
                pass
        cls.app.processEvents()
        (paths.CONFIG_DIR, paths.SECURITY_FILE, paths.LOCK_STATE_FILE, paths.SETTINGS_FILE,
         paths.DEFAULT_SESSIONS_DIR, security.CONFIG_DIR, security.SECURITY_FILE,
         security.LOCK_STATE_FILE) = cls._orig
        cls.tmp.cleanup()

    def _type_pin(self, pin: str) -> None:
        for ch in pin:
            self.ctl.lock._on_digit(ch)

    def _wait(self, ms: int = 350) -> None:
        from PySide6.QtTest import QTest
        QTest.qWait(ms)
        self.app.processEvents()

    def _visible_toplevel_names(self):
        return sorted(type(w).__name__ for w in self.QApplication.topLevelWidgets() if w.isVisible())

    def test_lock_during_recording_keeps_workspace_in_background(self):
        """A lock while recording must only hide the UI; the session keeps running."""
        ctl = self.ctl
        if ctl.main is None:
            self._type_pin(TEMP_PIN)
            self._wait(600)
        self.assertIsNotNone(ctl.main)
        w = ctl.main
        wb = w.workbench

        class _FakeSession:          # no camera / files needed for the controller logic
            pass

        wb._session = _FakeSession()
        wb._rec_t0 = __import__("time").monotonic() - 3.0
        self.addCleanup(lambda: setattr(wb, "_session", None))
        self.assertTrue(wb.is_recording())

        # ---- manual lock while "recording": hide only, never stop or destroy
        w.lockRequested.emit()
        self._wait(350)
        self.assertIs(ctl.main, w, "workspace must stay alive while recording")
        self.assertTrue(w.isHidden() and not w.isVisible())
        self.assertTrue(ctl.lock.isVisible())
        self.assertEqual(self._visible_toplevel_names(), ["LockScreen"])
        self.assertTrue(wb.is_recording(), "locking must not stop the experiment")
        self.assertIn("后台记录中", ctl.lock._pill.text())
        self.assertIn("实验记录后台进行中", ctl.lock._sub.text())
        self._wait(750)              # background ticker updates the elapsed time
        self.assertIn("实验记录后台进行中", ctl.lock._sub.text())
        self.assertTrue(wb.is_recording())
        self.assertTrue(w.isHidden())

        # ---- unlock returns to the very same window, recording untouched
        self._type_pin(TEMP_PIN)
        self._wait(700)
        self.assertIs(ctl.main, w, "the same workspace window must come back")
        self.assertTrue(w.isVisible())
        self.assertFalse(ctl.lock.isVisible())
        self.assertEqual(self._visible_toplevel_names(), ["MainWindow"])
        self.assertTrue(wb.is_recording())

        # ---- without an active recording the next lock destroys the window as before
        wb._session = None
        w.lockRequested.emit()
        self._wait(350)
        self.assertIsNone(ctl.main)
        self.assertTrue(ctl.lock.isVisible())
        self.assertEqual(self._visible_toplevel_names(), ["LockScreen"])
        self.assertIn("本机锁定", ctl.lock._pill.text())
        self.assertNotIn("实验记录后台进行中", ctl.lock._sub.text())

    def test_pin_gate_lifecycle(self):
        ctl = self.ctl
        # 1. locked at startup: only the lock screen exists, no main window
        self.assertTrue(ctl.lock.isVisible())
        self.assertIsNone(ctl.main)
        self.assertEqual(self._visible_toplevel_names(), ["LockScreen"])
        self.assertEqual([w for w in self.QApplication.topLevelWidgets() if isinstance(w, self.MainWindow)], [])

        # 2. wrong PIN keeps the gate closed and does not create a window
        self._type_pin("0000")
        self._wait(350)
        self.assertIsNone(ctl.main)
        self.assertTrue(ctl.lock.isVisible())
        self.assertEqual(self._visible_toplevel_names(), ["LockScreen"])
        self.assertIn("不正确", ctl.lock._msg.text())
        from framek import security
        self.assertEqual(security.failure_count(), 1)

        # 3. correct PIN -> 160 ms confirmation delay -> main window, lock hidden
        self._type_pin(TEMP_PIN)
        self._wait(60)
        self.assertIsNone(ctl.main, "main window must not appear before the confirmation delay")
        self._wait(450)
        self.assertIsNotNone(ctl.main)
        self.assertTrue(ctl.main.isVisible())
        self.assertFalse(ctl.lock.isVisible())
        self.assertEqual(self._visible_toplevel_names(), ["MainWindow"])
        self.assertEqual(security.failure_count(), 0)

        # 4. manual lock destroys the main window and returns to the lock screen
        ctl.main.lockRequested.emit()
        self._wait(250)
        self.assertIsNone(ctl.main)
        self.assertTrue(ctl.lock.isVisible())
        self.assertEqual(self._visible_toplevel_names(), ["LockScreen"])
        self.assertEqual([w for w in self.QApplication.topLevelWidgets() if isinstance(w, self.MainWindow)], [])

        # 5. unlocking again rebuilds a fresh main window
        self._type_pin(TEMP_PIN)
        self._wait(600)
        self.assertIsNotNone(ctl.main)
        self.assertTrue(ctl.main.isVisible())
        self.assertFalse(ctl.lock.isVisible())


if __name__ == "__main__":
    unittest.main(verbosity=2)
