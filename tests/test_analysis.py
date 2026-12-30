# -*- coding: utf-8 -*-
"""Headless unit tests for the virtual-micrometer edge detection core."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from framek.analysis import (AXIS_H, AXIS_V, Rail, detect_edges, follow_edges,
                             make_rail, rail_extent, rail_from_config, rail_to_config,
                             reacquire_edges, snap_edges)

RNG = np.random.default_rng(7)


def sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -60.0, 60.0)))


def synthetic(h, w, left, right, top=None, bottom=None, bg=210.0, fg=30.0,
              blur=1.1, noise=0.0, polarity="dark", seed=7):
    x = np.arange(w, dtype=np.float32)[None, :]
    y = np.arange(h, dtype=np.float32)[:, None]
    inside = sigmoid((x - left) / blur) * sigmoid((right - x) / blur)
    if top is not None:
        inside = inside * sigmoid((y - top) / blur) * sigmoid((bottom - y) / blur)
    img = bg + (fg - bg) * inside if polarity == "dark" else fg + (bg - fg) * inside
    if noise:
        img = img + np.random.default_rng(seed).normal(0, noise, img.shape)
    return np.clip(img, 0, 255).astype(np.uint8)


class TestDetectEdges(unittest.TestCase):
    def test_horizontal_dark_subpixel(self):
        img = synthetic(400, 640, 233.42, 411.73)
        rail = Rail(axis=AXIS_H, a1=232.0, a2=413.0, center=200.0, band=120.0,
                    polarity="dark", search=20.0)
        res = detect_edges(img, rail)
        self.assertTrue(res.ok, res.message)
        self.assertAlmostEqual(res.width, 411.73 - 233.42, delta=0.12)
        self.assertAlmostEqual(res.left, 233.42, delta=0.15)
        self.assertAlmostEqual(res.right, 411.73, delta=0.15)

    def test_horizontal_bright(self):
        img = synthetic(400, 640, 120.3, 500.6, bg=220.0, fg=30.0, polarity="bright")
        rail = make_rail(AXIS_H, 640, 400, band=100, a1_frac=0.16, a2_frac=0.81)
        rail.search = 30.0
        rail.polarity = "bright"
        res = detect_edges(img, rail)
        self.assertTrue(res.ok, res.message)
        self.assertAlmostEqual(res.width, 500.6 - 120.3, delta=0.2)

    def test_vertical_noisy(self):
        img = synthetic(480, 640, 100, 600, top=151.37, bottom=311.81, blur=0.9, noise=1.5)
        rail = make_rail(AXIS_V, 640, 480, band=180, a1_frac=0.31, a2_frac=0.66)
        rail.search = 18.0
        res = detect_edges(img, rail)
        self.assertTrue(res.ok, res.message)
        self.assertAlmostEqual(res.width, 311.81 - 151.37, delta=0.35)

    def test_flat_image_rejected(self):
        img = np.full((200, 300), 128, np.uint8)
        rail = make_rail(AXIS_H, 300, 200, band=50)
        res = detect_edges(img, rail)
        self.assertFalse(res.ok)
        self.assertTrue(res.message)
        self.assertLess(min(res.strength_l, res.strength_r), rail.min_strength)

    def test_disabled_rail(self):
        img = synthetic(200, 300, 80, 220)
        rail = make_rail(AXIS_H, 300, 200)
        rail.enabled = False
        res = detect_edges(img, rail)
        self.assertFalse(res.ok)
        self.assertIn("关闭", res.message)


class TestFollowEdges(unittest.TestCase):
    def test_tracks_large_shift_beyond_initial_search_radius(self):
        # Initial edges at 200 / 400 with a narrow +/-12 px search window.
        rail = Rail(axis=AXIS_H, a1=200.0, a2=400.0, center=150.0, band=80.0,
                    search=12.0, polarity="dark", track=True)
        moved_l, moved_r = 160.0, 470.0          # sample grew a lot (width 240 -> 310)
        img = synthetic(300, 640, moved_l, moved_r)
        first = detect_edges(img, rail)
        self.assertFalse(first.ok, "edge outside the initial search window must fail at first")
        # Now start from the original position and grow gradually, frame by frame.
        rail = Rail(axis=AXIS_H, a1=200.0, a2=400.0, center=150.0, band=80.0,
                    search=12.0, polarity="dark", track=True)
        for step in range(1, 31):
            l = 200.0 - (40.0 * step / 30.0)
            r = 400.0 + (70.0 * step / 30.0)
            frame = synthetic(300, 640, l, r)
            res = detect_edges(frame, rail)
            self.assertTrue(res.ok, f"lost lock at step {step}: {res.message}")
            self.assertAlmostEqual(res.width, r - l, delta=0.3)
            self.assertTrue(follow_edges(rail, res, alpha=0.2))

    def test_without_track_rail_does_not_move(self):
        rail = Rail(axis=AXIS_H, a1=100.0, a2=300.0, center=100.0, band=60.0, track=False)
        res = detect_edges(synthetic(200, 500, 120.0, 320.0), rail)
        self.assertTrue(res.ok)
        self.assertFalse(follow_edges(rail, res, alpha=0.5))
        self.assertEqual((rail.a1, rail.a2), (100.0, 300.0))


class TestRailConfig(unittest.TestCase):
    def test_round_trip_proportions_survive_resize(self):
        rail = make_rail(AXIS_H, 1280, 1024, band=90, a1_frac=0.25, a2_frac=0.75, center_frac=0.4)
        rail.polarity = "bright"
        rail.search = 20.0
        rail.smooth = 2.0
        rail.min_strength = 3.0
        rail.track = False
        cfg = rail_to_config(rail, 1280, 1024)
        for key in ("axis", "polarity", "band", "search", "smooth", "min_strength",
                    "enabled", "track", "a1_frac", "a2_frac", "center_frac"):
            self.assertIn(key, cfg)
        r2 = rail_from_config(cfg, 640, 512)
        self.assertAlmostEqual(r2.a1, 0.25 * 639.0, delta=0.5)
        self.assertAlmostEqual(r2.a2, 0.75 * 639.0, delta=0.5)
        self.assertAlmostEqual(r2.center, 0.4 * 511.0, delta=0.5)
        self.assertEqual(r2.polarity, "bright")
        self.assertEqual(r2.search, 20.0)
        self.assertEqual(r2.smooth, 2.0)
        self.assertEqual(r2.min_strength, 3.0)
        self.assertFalse(r2.track)

    def test_resize_keeps_other_settings(self):
        prev = {"custom": 1, "band": 55.0}
        rail = Rail(axis=AXIS_V, a1=50.0, a2=250.0, center=100.0, band=70.0)
        cfg = rail_to_config(rail, 400, 300, prev)
        self.assertEqual(cfg["custom"], 1)
        self.assertEqual(cfg["band"], 70.0)
        self.assertEqual(cfg["axis"], AXIS_V)

    def test_extent_matches_search_window(self):
        rail = Rail(axis=AXIS_H, a1=200.0, a2=400.0, center=100.0, band=50.0, search=20.0)
        (l0, l1), (r0, r1) = rail_extent(rail, 640)
        self.assertAlmostEqual(l0, 180.0, delta=0.1)
        self.assertAlmostEqual(l1, 220.0, delta=0.1)
        self.assertAlmostEqual(r0, 380.0, delta=0.1)
        self.assertAlmostEqual(r1, 420.0, delta=0.1)

    def test_clamp_keeps_rail_inside_frame(self):
        rail = Rail(axis=AXIS_H, a1=-50.0, a2=9999.0, center=5000.0, band=5000.0, search=999.0)
        rail.clamp(640, 480)
        self.assertGreaterEqual(rail.a1, 0.0)
        self.assertLessEqual(rail.a2, 639.0)
        self.assertLessEqual(rail.center, 479.0)
        self.assertLessEqual(rail.band, 480.0)
        self.assertLessEqual(rail.search, 200.0)


class TestSmartEdges(unittest.TestCase):
    def test_auto_polarity_picks_dark_and_bright(self):
        for pol, kw in (("dark", {}), ("bright", {"bg": 230.0, "fg": 20.0})):
            img = synthetic(300, 640, 200.3, 420.7, polarity=pol, **kw)
            rail = Rail(axis=AXIS_H, a1=195.0, a2=425.0, center=150.0, band=80.0,
                        polarity="auto", search=20.0)
            res = detect_edges(img, rail)
            self.assertTrue(res.ok, res.message)
            self.assertEqual(res.polarity_used, pol)
            self.assertAlmostEqual(res.width, 420.7 - 200.3, delta=0.2)
            self.assertEqual(res.message, "锁定")

    def test_auto_threshold_rejects_noise_manual_can_override(self):
        rng = np.random.default_rng(3)
        yy, xx = np.mgrid[0:240, 0:640]
        noise = np.clip(120 + 8 * np.sin(xx / 37.0) + 6 * np.sin(yy / 23.0)
                        + rng.normal(0, 4, size=(240, 640)), 0, 255).astype(np.uint8)
        auto = Rail(axis=AXIS_H, a1=120.0, a2=520.0, center=120.0, band=80.0,
                    polarity="auto", search=60.0, auto_threshold=True)
        res = detect_edges(noise, auto)
        self.assertFalse(res.ok, "noise-only profile must not lock with auto threshold")
        self.assertEqual(res.message, "边缘对比度不足")
        self.assertGreaterEqual(res.threshold, 1.0)
        self.assertGreaterEqual(res.threshold, min(res.strength_l, res.strength_r))

        manual = Rail(axis=AXIS_H, a1=120.0, a2=520.0, center=120.0, band=80.0,
                      polarity="auto", search=60.0, auto_threshold=False, min_strength=0.05)
        res2 = detect_edges(noise, manual)
        # The manual threshold is deliberately far below the noise: detection
        # obeys the user's choice instead of silently overriding it.
        self.assertEqual(res2.threshold, 0.05)
        self.assertTrue(res2.ok)

    def test_auto_threshold_scales_with_noise(self):
        clean = synthetic(300, 640, 200.0, 420.0, noise=0.0)
        noisy = synthetic(300, 640, 200.0, 420.0, noise=12.0, seed=11)
        def run(img, auto):
            rail = Rail(axis=AXIS_H, a1=200.0, a2=420.0, center=150.0, band=80.0,
                        polarity="dark", search=20.0, auto_threshold=auto, min_strength=1.0)
            return detect_edges(img, rail)
        c_auto = run(clean, True)
        c_manual = run(clean, False)
        n_auto = run(noisy, True)
        self.assertTrue(c_auto.ok and n_auto.ok)
        self.assertAlmostEqual(c_auto.threshold, 1.0, places=6)   # quiet floor
        self.assertAlmostEqual(c_manual.threshold, 1.0, places=6)
        self.assertGreater(n_auto.threshold, 1.0)                 # adapts to noise
        self.assertAlmostEqual(n_auto.width, 220.0, delta=0.6)

    def test_snap_edges_from_arbitrary_rail(self):
        img = synthetic(400, 800, 310.4, 560.6, noise=2.0, seed=5)
        rail = Rail(axis=AXIS_H, a1=120.0, a2=680.0, center=200.0, band=100.0,
                    polarity="auto", search=10.0)
        snap = snap_edges(img, rail)
        self.assertTrue(snap.ok, snap.message)
        self.assertEqual(snap.polarity_used, "dark")
        self.assertAlmostEqual(snap.left, 310.4, delta=0.4)
        self.assertAlmostEqual(snap.right, 560.6, delta=0.4)
        self.assertAlmostEqual(snap.width, 250.2, delta=0.4)

        bright = synthetic(400, 800, 220.2, 480.3, polarity="bright", bg=230.0, fg=20.0)
        snap_b = snap_edges(bright, Rail(axis=AXIS_H, a1=100.0, a2=700.0, center=200.0,
                                         band=80.0, polarity="auto"))
        self.assertTrue(snap_b.ok, snap_b.message)
        self.assertEqual(snap_b.polarity_used, "bright")
        self.assertAlmostEqual(snap_b.left, 220.2, delta=0.4)
        # manual polarity is respected: asking for "dark" on a bright bar fails
        snap_wrong = snap_edges(bright, Rail(axis=AXIS_H, a1=100.0, a2=700.0, center=200.0,
                                             band=80.0, polarity="dark"))
        self.assertFalse(snap_wrong.ok)
        flat = snap_edges(np.full((200, 400), 128, np.uint8),
                          Rail(axis=AXIS_H, a1=100.0, a2=300.0, center=100.0, band=60.0))
        self.assertFalse(flat.ok)

    def test_reacquire_recovers_after_jump_and_guards_width(self):
        rail = Rail(axis=AXIS_H, a1=200.0, a2=400.0, center=150.0, band=80.0,
                    search=12.0, polarity="auto", track=True)
        for k in range(20):
            frame = synthetic(300, 640, 200.0 - k, 400.0 + 2.0 * k)
            res = detect_edges(frame, rail)
            self.assertTrue(res.ok, (k, res.message))
            self.assertTrue(follow_edges(rail, res, 0.25))
        jumped = synthetic(300, 640, 140.0, 470.0)       # far outside ±search
        lost = detect_edges(jumped, rail)
        self.assertFalse(lost.ok)
        rq = reacquire_edges(jumped, rail)
        self.assertTrue(rq.ok, rq.message)
        self.assertEqual(rq.message, "自动重捕")
        self.assertAlmostEqual(rq.width, 330.0, delta=0.5)
        # A pair whose width jumped far outside the nominal ruler (160 px from
        # an 80 px rail) is rejected even though both edges were found.
        narrow = Rail(axis=AXIS_H, a1=280.0, a2=360.0, center=150.0, band=80.0,
                      search=12.0, polarity="dark", track=True)
        wider = synthetic(300, 640, 240.0, 400.0)
        bad = reacquire_edges(wider, narrow)
        self.assertFalse(bad.ok)
        self.assertIn("宽度突变", bad.message)
        # edges outside even the widened windows simply fail to re-acquire
        tiny = synthetic(300, 640, 300.0, 322.0)
        missed = reacquire_edges(tiny, rail)
        self.assertFalse(missed.ok)

    def test_config_round_trip_new_fields(self):
        rail = rail_from_config({"polarity": "auto", "detect": False, "auto_threshold": False,
                                 "min_strength": 7.5}, 640, 480)
        self.assertEqual(rail.polarity, "auto")
        self.assertFalse(rail.detect)
        self.assertFalse(rail.auto_threshold)
        self.assertEqual(rail.min_strength, 7.5)
        cfg = rail_to_config(rail, 640, 480)
        self.assertEqual(cfg["polarity"], "auto")
        self.assertIs(cfg["detect"], False)
        self.assertIs(cfg["auto_threshold"], False)
        default = rail_from_config({}, 640, 480)
        self.assertTrue(default.detect and default.auto_threshold)
        self.assertEqual(default.polarity, "auto")


if __name__ == "__main__":
    unittest.main(verbosity=2)
