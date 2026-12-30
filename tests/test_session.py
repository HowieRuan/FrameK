# -*- coding: utf-8 -*-
"""Unit tests for session recording, history, CSV export and summaries."""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from framek.session import (CSV_FIELDS, SessionWriter, export_csv, list_sessions,
                                load_samples, safe_filename, save_gray_npy, save_gray_png,
                                summarize)


def _meta(name="Test 溶胀/样品", **extra):
    m = {
        "app": "FrameK", "app_version": "test", "name": name, "note": "单元测试备注",
        "source": {"backend": "demo", "label": "合成演示", "simulated": True},
        "baseline_px": 400.0, "baseline_mode": "auto",
    }
    m.update(extra)
    return m


def _row(i, width=400.0, locked=1):
    return {
        "elapsed_s": i * 0.1, "time_iso": "2026-01-01T00:00:00.000",
        "width_px": width if locked else float("nan"),
        "width_mm": float("nan"), "swelling_pct": (width - 400.0) / 400.0 * 100.0 if locked else float("nan"),
        "left_px": 100.0, "right_px": 100.0 + width if locked else float("nan"),
        "locked": locked, "strength_left": 3.0, "strength_right": 3.1,
        "mean_gray": 170.0, "fps": 30.0, "exposure_us": 8000, "gain_db": 0.0, "note": "",
    }


class TestSessionWriter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="framek_test_")
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_full_session_lifecycle(self):
        w = SessionWriter(self.base, _meta())
        self.assertTrue(w.dir.is_dir())
        self.assertTrue((w.dir / "timeseries.csv").is_file())
        self.assertTrue(w.snap_dir.is_dir())
        self.assertIn("Test", w.dir.name)

        for i in range(20):
            w.write_row(_row(i, width=400.0 + i * 1.5, locked=0 if i in (5, 6, 7) else 1))
        gray = (np.arange(64 * 48, dtype=np.uint32) % 256).astype(np.uint8).reshape(48, 64)
        rel = w.save_snapshot(gray, 1.25, tag="开始溶胀")
        self.assertIsNotNone(rel)
        self.assertTrue((w.dir / rel).is_file())
        self.assertTrue(rel.startswith("snapshots/"))

        w.add_event({"elapsed_s": 0.0, "kind": "start", "label": "开始记录", "note": "", "snapshot": None})
        w.add_event({"elapsed_s": 1.25, "kind": "preset", "label": "开始溶胀", "note": "", "snapshot": rel})
        w.add_event({"elapsed_s": 2.0, "kind": "stop", "label": "停止记录", "note": "手动停止", "snapshot": None})
        meta = w.finalize(note="手动停止")

        self.assertEqual(meta["status"], "completed")
        self.assertIsNotNone(meta["ended_at"])
        self.assertEqual(len(meta["events"]), 3)
        self.assertEqual(meta["snapshots"], [rel])

        on_disk = json.loads((w.dir / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["status"], "completed")
        self.assertEqual(on_disk["samples"], 20)
        self.assertAlmostEqual(on_disk["duration_s"], 1.9, places=6)

        # CSV: header + 20 rows, UTF-8 BOM for Excel, finite where locked
        with open(w.dir / "timeseries.csv", "r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(list(rows[0].keys()), CSV_FIELDS)
        self.assertEqual(len(rows), 20)
        self.assertEqual(rows[12]["locked"], "1")
        self.assertEqual(rows[6]["locked"], "0")

        samples = load_samples(w.dir / "timeseries.csv")
        self.assertIsNotNone(samples)
        self.assertEqual(samples["total"], 20)
        self.assertEqual(int(samples["locked"].sum()), 17)
        summary = summarize(on_disk, samples)
        self.assertAlmostEqual(summary["locked_ratio"], 85.0, places=6)
        self.assertAlmostEqual(summary["min_width"], 400.0, places=5)
        self.assertAlmostEqual(summary["max_width"], 428.5, places=5)
        self.assertAlmostEqual(summary["final_swelling"], 7.125, places=3)

        # history
        listed = list_sessions(self.base)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["name"], "Test 溶胀/样品")
        self.assertEqual(Path(listed[0]["_dir"]), w.dir)

        # export
        dst = self.base / "exported.csv"
        self.assertTrue(export_csv(w.dir, dst))
        self.assertEqual(dst.read_bytes(), (w.dir / "timeseries.csv").read_bytes())

    def test_snapshot_ignored_after_finalize(self):
        w = SessionWriter(self.base, _meta("finalized"))
        w.finalize()
        self.assertIsNone(w.save_snapshot(np.zeros((8, 8), np.uint8), 0.1))
        w.write_row(_row(0))
        self.assertEqual(w.meta["samples"], 0)

    def test_unique_session_dirs(self):
        w1 = SessionWriter(self.base, _meta("same"))
        w2 = SessionWriter(self.base, _meta("same"))
        self.assertNotEqual(w1.dir, w2.dir)
        self.assertTrue(w2.dir.name.endswith("_2"))
        w1.finalize(); w2.finalize()

    def test_safe_filename_and_unicode_png(self):
        self.assertEqual(safe_filename("  a/b:c*d?  "), "a_b_c_d")
        self.assertEqual(safe_filename(""), "session")
        self.assertEqual(safe_filename("...."), "session")
        self.assertLessEqual(len(safe_filename("x" * 100)), 40)

        tmp = self.base / "溶胀 目录"
        tmp.mkdir()
        gray = (np.arange(16 * 16, dtype=np.uint8) * 3).reshape(16, 16)
        self.assertTrue(save_gray_png(tmp / "快照 t01.png", gray))
        self.assertTrue(save_gray_npy(tmp / "快照 t01.npy", gray))
        back = np.load(tmp / "快照 t01.npy")
        self.assertTrue(np.array_equal(back, gray))
        import cv2
        # cv2.imread cannot open non-ASCII paths on Windows; decode bytes instead.
        img = cv2.imdecode(np.fromfile(str(tmp / "快照 t01.png"), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
        self.assertIsNotNone(img)
        self.assertEqual(img.shape, gray.shape)
        self.assertTrue(np.array_equal(img, gray))

    def test_broken_session_ignored_by_history(self):
        (self.base / "not_a_session").mkdir()
        (self.base / "not_a_session" / "session.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(list_sessions(self.base), [])
        self.assertIsNone(load_samples(self.base / "missing.csv"))
        self.assertFalse(export_csv(self.base / "missing", self.base / "out.csv"))
        for key in ("peak_swelling", "final_swelling", "min_width", "max_width", "locked_ratio"):
            self.assertTrue(np.isnan(summarize({})[key]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
