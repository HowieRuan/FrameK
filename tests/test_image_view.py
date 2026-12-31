# -*- coding: utf-8 -*-
"""Interaction tests for the measurement rail on the image view (offscreen Qt).

Covers the vertical-axis drag regression: moving / resizing a vertical rail must
follow the mouse along y (edges) and x (strip centre) instead of jumping to the
right edge of the image.
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

from framek.analysis import AXIS_H, AXIS_V, EdgeResult, Rail
from framek.app import create_application
from framek.cameras.base import FramePacket
from framek.ui.image_view import ImageView

IMG_W, IMG_H = 640, 480


class TestRailInteraction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_application([])

    def setUp(self):
        self.view = ImageView()
        self.view.resize(920, 640)
        self.view.show()
        self.app.processEvents()
        gray = np.zeros((IMG_H, IMG_W), np.uint8)
        pkt = FramePacket(seq=1, frame_id=1, cam_ts_ns=0, host_t=0.0, mono_t=0.0,
                          gray=gray, simulated=True, kind="demo")
        qimg = QImage(IMG_W, IMG_H, QImage.Format_Grayscale8)
        self.view.set_frame(pkt, qimg)
        self.view._fit_mode = True
        self.edited = []
        self.view.railEdited.connect(self.edited.append)
        self.draw_modes = []
        self.view.drawModeChanged.connect(self.draw_modes.append)
        self.app.processEvents()

    def tearDown(self):
        self.view.close()
        self.view.deleteLater()
        self.app.processEvents()

    # -- helpers -----------------------------------------------------------
    def _set_rail(self, axis: str, a1: float, a2: float, center: float, band: float = 80.0):
        rail = Rail(axis=axis, a1=a1, a2=a2, center=center, band=band, search=24.0,
                    smooth=1.5, polarity="auto", enabled=True, track=True, detect=True)
        res = EdgeResult(ok=True, left=a1, right=a2, width=abs(a2 - a1))
        self.view.set_measurement(rail, res, None)
        self.app.processEvents()
        return rail

    def _w(self, ix: float, iy: float) -> QPoint:
        x, y = self.view._to_widget(ix, iy)
        return QPoint(int(round(x)), int(round(y)))

    def _img_scale(self) -> float:
        return self.view._scale_now()

    def _drag(self, start: QPoint, end: QPoint, steps: int = 4):
        QTest.mousePress(self.view, Qt.LeftButton, Qt.NoModifier, start)
        self.app.processEvents()
        for i in range(1, steps + 1):
            t = i / float(steps)
            p = QPoint(int(round(start.x() + (end.x() - start.x()) * t)),
                       int(round(start.y() + (end.y() - start.y()) * t)))
            QTest.mouseMove(self.view, p)
            self.app.processEvents()
        QTest.mouseRelease(self.view, Qt.LeftButton, Qt.NoModifier, end)
        self.app.processEvents()

    # -- tests -------------------------------------------------------------
    def test_vertical_move_follows_mouse(self):
        rail = self._set_rail(AXIS_V, a1=140.0, a2=330.0, center=300.0, band=80.0)
        s = self._img_scale()
        mid = 0.5 * (rail.a1 + rail.a2)
        start = self._w(rail.center, mid)
        self.assertEqual(self.view._hit_test(start.x(), start.y()), "move")
        dx_px, dy_px = 36, 27
        end = QPoint(start.x() + dx_px, start.y() + dy_px)
        self._drag(start, end)
        dx, dy = dx_px / s, dy_px / s
        self.assertAlmostEqual(rail.center, 300.0 + dx, delta=2.5)
        self.assertAlmostEqual(rail.a1, 140.0 + dy, delta=2.5)
        self.assertAlmostEqual(rail.a2, 330.0 + dy, delta=2.5)
        self.assertAlmostEqual(rail.a2 - rail.a1, 190.0, delta=0.01)   # width preserved
        self.assertLess(rail.center, IMG_W - 5, "vertical move must not jump to the right edge")
        self.assertIn("move", self.edited)
        self.assertEqual(self.edited[-1], "final")

    def test_vertical_move_clamps_at_edges(self):
        rail = self._set_rail(AXIS_V, a1=140.0, a2=330.0, center=600.0, band=80.0)
        mid = 0.5 * (rail.a1 + rail.a2)
        start = self._w(rail.center, mid)
        end = QPoint(start.x() + 260, start.y())
        self._drag(start, end)
        self.assertAlmostEqual(rail.center, IMG_W - 1.0, delta=0.01)
        self.assertAlmostEqual(rail.a1, 140.0, delta=0.01)
        self.assertAlmostEqual(rail.a2, 330.0, delta=0.01)

    def test_vertical_handle_hit_and_drag(self):
        rail = self._set_rail(AXIS_V, a1=140.0, a2=330.0, center=300.0, band=80.0)
        # correct handle position: along y at the strip's x centre
        p1 = self._w(rail.center, rail.a1)
        p2 = self._w(rail.center, rail.a2)
        self.assertEqual(self.view._hit_test(p1.x(), p1.y()), "a1")
        self.assertEqual(self.view._hit_test(p2.x(), p2.y()), "a2")
        # the transposed position (old buggy placement) must not hit a handle
        wrong = self._w(rail.a1, rail.center)
        self.assertNotIn(self.view._hit_test(wrong.x(), wrong.y()), ("a1", "a2"))
        s = self._img_scale()
        dy_px = 24
        self._drag(p1, QPoint(p1.x(), p1.y() + dy_px))
        self.assertAlmostEqual(rail.a1, 140.0 + dy_px / s, delta=2.5)
        self.assertAlmostEqual(rail.a2, 330.0, delta=0.01)
        self.assertAlmostEqual(rail.center, 300.0, delta=0.01)
        self.assertIn("handles", self.edited)

    def test_vertical_band_edge_drag(self):
        rail = self._set_rail(AXIS_V, a1=140.0, a2=330.0, center=300.0, band=80.0)
        mid = 0.5 * (rail.a1 + rail.a2)
        # left edge of the vertical strip (band_lo) is at center - band/2
        left = self._w(rail.center - rail.band * 0.5, mid)
        hit = self.view._hit_test(left.x(), left.y())
        self.assertEqual(hit, "band_lo")
        s = self._img_scale()
        dx_px = 24
        self._drag(left, QPoint(left.x() + dx_px, left.y()))
        dx = dx_px / s
        self.assertAlmostEqual(rail.center, 300.0 + dx * 0.5, delta=2.5)
        self.assertAlmostEqual(rail.band, 80.0 - dx, delta=2.5)
        self.assertAlmostEqual(rail.a1, 140.0, delta=0.01)
        self.assertIn("band", self.edited)

    def test_horizontal_move_and_handles_still_work(self):
        rail = self._set_rail(AXIS_H, a1=200.0, a2=420.0, center=240.0, band=80.0)
        s = self._img_scale()
        # edge handle hit at (a1, center)
        h1 = self._w(rail.a1, rail.center)
        self.assertEqual(self.view._hit_test(h1.x(), h1.y()), "a1")
        # move strip by (+30, -18) widget px
        mid = 0.5 * (rail.a1 + rail.a2)
        start = self._w(mid, rail.center)
        self.assertEqual(self.view._hit_test(start.x(), start.y()), "move")
        self._drag(start, QPoint(start.x() + 30, start.y() - 18))
        self.assertAlmostEqual(rail.a1, 200.0 + 30.0 / s, delta=2.5)
        self.assertAlmostEqual(rail.a2, 420.0 + 30.0 / s, delta=2.5)
        self.assertAlmostEqual(rail.center, 240.0 - 18.0 / s, delta=2.5)
        self.assertAlmostEqual(rail.a2 - rail.a1, 220.0, delta=0.01)

    def test_vertical_draw_mode(self):
        rail = self._set_rail(AXIS_V, a1=100.0, a2=200.0, center=320.0, band=80.0)
        self.view.set_draw_armed(True)
        p0 = self._w(520.0, 90.0)
        p1 = self._w(560.0, 370.0)
        QTest.mousePress(self.view, Qt.LeftButton, Qt.NoModifier, p0)
        self.app.processEvents()
        QTest.mouseMove(self.view, p1)
        self.app.processEvents()
        QTest.mouseRelease(self.view, Qt.LeftButton, Qt.NoModifier, p1)
        self.app.processEvents()
        self.assertAlmostEqual(rail.a1, 90.0, delta=2.5)
        self.assertAlmostEqual(rail.a2, 370.0, delta=2.5)
        self.assertAlmostEqual(rail.center, 540.0, delta=2.5)
        self.assertFalse(self.view.is_draw_armed())
        self.assertEqual(self.edited[-1], "draw")
        self.assertEqual(self.draw_modes[-1], False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
