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
                                 make_rail, rail_extent, rail_from_config, rail_to_config)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
