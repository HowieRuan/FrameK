# -*- coding: utf-8 -*-
"""Tests for the offline media (image / video) backend used for replay and validation."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402

from framek.cameras.base import CameraError, CameraSource  # noqa: E402
from framek.cameras.opencv_backend import FileBackend, media_source  # noqa: E402


def _write_png(path: Path, gray: np.ndarray) -> None:
    ok, buf = cv2.imencode(".png", gray)
    assert ok
    buf.tofile(str(path))


def _pattern(i: int) -> np.ndarray:
    img = np.full((160, 320), 220, np.uint8)
    half = 40 + i * 2
    img[60:100, 160 - half:160 + half] = 25
    return img


class TestMediaBackend(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="framek_media_")
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_media_source_types(self):
        png = self.base / "快照 01.png"
        _write_png(png, _pattern(0))
        src = media_source(png)
        self.assertIsNotNone(src)
        self.assertEqual(src.backend, "file")
        self.assertEqual(src.kind, "file")
        self.assertIn("PNG", src.detail)
        self.assertIsNone(media_source(self.base / "missing.png"))
        bad = self.base / "notes.txt"
        bad.write_text("x", encoding="utf-8")
        self.assertIsNone(media_source(bad))

    def test_still_image_frames(self):
        png = self.base / "still.png"
        gray = _pattern(3)
        _write_png(png, gray)
        b = FileBackend()
        info, state, caps = b.open(media_source(png))
        self.assertEqual(info["width"], 320)
        self.assertEqual(info["height"], 160)
        b.stream_on()
        got = None
        for _ in range(20):
            got = b.get_frame(50)
            if got is not None:
                break
        self.assertIsNotNone(got)
        frame, fid, ts, w, h = got
        self.assertEqual((w, h), (320, 160))
        self.assertEqual(frame.shape, gray.shape)
        self.assertTrue(np.array_equal(frame, gray))
        b.stream_off()
        self.assertIsNone(b.get_frame(10))
        b.close()

    def test_missing_file_raises(self):
        b = FileBackend()
        src = CameraSource(backend="file", device_id=str(self.base / "nope.png"),
                           label="nope.png", extra={"path": str(self.base / "nope.png")})
        with self.assertRaises(CameraError):
            b.open(src)
        b.close()

    def test_video_loops(self):
        avi = self.base / "grow.avi"
        writer = cv2.VideoWriter(str(avi), cv2.VideoWriter_fourcc(*"MJPG"), 25.0, (320, 160))
        if not writer.isOpened():
            self.skipTest("MJPG VideoWriter not available in this OpenCV build")
        for i in range(8):
            writer.write(cv2.cvtColor(_pattern(i), cv2.COLOR_GRAY2BGR))
        writer.release()
        src = media_source(avi)
        self.assertIsNotNone(src)
        self.assertIn("AVI", src.detail)
        b = FileBackend()
        info, state, caps = b.open(src)
        self.assertEqual((info["width"], info["height"]), (320, 160))
        b.stream_on()
        frames = []
        for _ in range(40):
            got = b.get_frame(60)
            if got is not None:
                frames.append(got)
                if len(frames) >= 10:
                    break
        self.assertGreaterEqual(len(frames), 9)
        # widths must change across frames (the bar grows in the clip)
        widths = []
        for frame, *_ in frames:
            row = frame[80] < 100
            widths.append(int(row.sum()))
        self.assertGreater(max(widths), min(widths))
        # loop: frame ids keep increasing, frame count can pass the clip length
        self.assertGreater(frames[-1][1], frames[0][1])
        b.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
