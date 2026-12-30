# -*- coding: utf-8 -*-
"""UVC / USB-Video cameras and local media files via OpenCV.

* ``UvcBackend`` — any DirectShow / V4L2 webcam, USB microscope or capture
  dongle.  Preview + measurement only; hardware parameter access varies too
  much between UVC devices, so controls are intentionally disabled.
* ``FileBackend`` — still images and videos replayed through the same capture
  pipeline, useful for offline optical analysis and for evaluating FrameK
  without hardware attached.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .base import BaseBackend, CameraError, CameraSource, friendly_error, make_info, to_gray_uint8

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
VIDEO_EXT = {".mp4", ".avi", ".mov", ".mkv", ".wmv", ".m4v", ".mpg", ".mpeg", ".webm"}


def _cv2():
    try:
        import cv2  # type: ignore
        return cv2
    except Exception as e:
        raise CameraError("未安装 OpenCV (opencv-python)；UVC 与文件输入不可用") from e


def sdk_available() -> Tuple[bool, str]:
    try:
        import cv2
        return True, f"OpenCV {cv2.__version__}"
    except Exception:
        return False, "未安装 opencv-python"


# --------------------------------------------------------------------------- #
# UVC
# --------------------------------------------------------------------------- #
def _uvc_indices() -> List[int]:
    raw = os.environ.get("FRAMEK_UVC_INDICES", "0,1,2,3")
    out: List[int] = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            out.append(int(part))
    return out[:8]


def _open_uvc(index: int):
    cv2 = _cv2()
    if os.name == "nt":
        cap = cv2.VideoCapture(int(index), cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(int(index))
        return cap
    return cv2.VideoCapture(int(index))


def enumerate_sources() -> List[CameraSource]:
    cv2 = _cv2()
    out: List[CameraSource] = []
    for idx in _uvc_indices():
        cap = None
        try:
            cap = _open_uvc(idx)
            if cap is None or not cap.isOpened():
                continue
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            detail = f"UVC / DirectShow · {w}×{h}" + (f" @ {fps:.0f} fps" if fps > 0 else "")
            out.append(CameraSource(
                backend="opencv", device_id=f"uvc:{idx}", label=f"USB 视频设备 #{idx}",
                vendor="UVC", model=f"USB Video Device #{idx}", serial=f"UVC{idx}",
                detail=detail, kind="uvc", extra={"index": idx},
            ))
        except Exception:
            continue
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
    return out


class UvcBackend(BaseBackend):
    key = "opencv"
    label = "UVC / OpenCV"

    def __init__(self) -> None:
        super().__init__()
        self.cv2 = _cv2()
        self.cap = None
        self.index = 0
        self._frame_id = 0

    def open(self, source: CameraSource) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
        self.index = int(source.extra.get("index", 0))
        cap = _open_uvc(self.index)
        if cap is None or not cap.isOpened():
            if cap is not None:
                cap.release()
            raise CameraError(f"无法打开 USB 视频设备 #{self.index}（可能被其他程序占用）")
        self.cap = cap
        try:
            cap.set(self.cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            pass
        w = int(cap.get(self.cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(self.cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        self.info = make_info(source, width=w, height=h, vendor="UVC", model=source.label, note="UVC 设备仅支持预览与测量")
        return self.info, self.read_state(), self.read_caps()

    def close(self) -> None:
        cap, self.cap = self.cap, None
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
        self.streaming = False

    def stream_on(self) -> None:
        if self.cap is None:
            raise CameraError("UVC 设备未打开")
        self.streaming = True

    def stream_off(self) -> None:
        self.streaming = False

    def get_frame(self, timeout_ms: int = 100):
        if self.cap is None or not self.streaming:
            return None
        ret, frame = self.cap.read()
        if not ret or frame is None:
            time.sleep(0.005)
            return None
        if frame.ndim == 2:
            gray = np.ascontiguousarray(frame)
        else:
            gray = self.cv2.cvtColor(frame, self.cv2.COLOR_BGR2GRAY)
        self._frame_id += 1
        h, w = gray.shape[:2]
        return gray, self._frame_id, time.time_ns(), int(w), int(h)

    def read_state(self) -> Dict[str, Any]:
        state: Dict[str, Any] = {"PixelFormat_str": "UVC → Mono8"}
        if self.cap is not None:
            try:
                w = int(self.cap.get(self.cv2.CAP_PROP_FRAME_WIDTH) or 0)
                h = int(self.cap.get(self.cv2.CAP_PROP_FRAME_HEIGHT) or 0)
                if w > 0:
                    state["Width"] = w
                if h > 0:
                    state["Height"] = h
            except Exception:
                pass
        return state

    def read_caps(self) -> Dict[str, Any]:
        return {}

    def set_params(self, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        return self.read_state(), ["UVC 设备不支持通过 FrameK 调节相机参数"]


# --------------------------------------------------------------------------- #
# Media file
# --------------------------------------------------------------------------- #
def media_source(path: str | Path) -> Optional[CameraSource]:
    p = Path(path)
    if not p.exists() or not p.is_file():
        return None
    ext = p.suffix.lower()
    if ext in IMAGE_EXT:
        kind = "图像"
    elif ext in VIDEO_EXT:
        kind = "视频"
    else:
        return None
    return CameraSource(
        backend="file", device_id=str(p.resolve()), label=p.name,
        vendor="MEDIA", model=p.name, serial="", detail=f"{kind} · {p.suffix.upper().lstrip('.')}",
        kind="file", simulated=False, extra={"path": str(p.resolve())},
    )


class FileBackend(BaseBackend):
    key = "file"
    label = "图像 / 视频文件"

    def __init__(self) -> None:
        super().__init__()
        self.cv2 = _cv2()
        self.path = ""
        self.cap = None
        self._still: Optional[np.ndarray] = None
        self._is_image = False
        self._frame_id = 0
        self._next_t = 0.0
        self._play_fps = 10.0
        self._loop_count = 0

    def open(self, source: CameraSource) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
        path = str(source.extra.get("path") or source.device_id)
        p = Path(path)
        if not p.exists():
            raise CameraError(f"文件不存在：{path}")
        self.path = str(p.resolve())
        ext = p.suffix.lower()
        if ext in IMAGE_EXT:
            try:
                raw = np.fromfile(self.path, dtype=np.uint8)
                img = self.cv2.imdecode(raw, self.cv2.IMREAD_UNCHANGED)
            except Exception as e:
                raise CameraError(f"无法读取图像：{friendly_error(e)}") from e
            if img is None:
                raise CameraError("无法解码图像文件")
            if img.ndim == 3:
                if img.shape[2] == 4:
                    img = self.cv2.cvtColor(img, self.cv2.COLOR_BGRA2GRAY)
                else:
                    img = self.cv2.cvtColor(img, self.cv2.COLOR_BGR2GRAY)
            elif img.dtype != np.uint8:
                img = to_gray_uint8(img, img.shape[1], img.shape[0])
            self._still = np.ascontiguousarray(img)
            self._is_image = True
            self._play_fps = 10.0
            h, w = self._still.shape[:2]
        else:
            cap = self.cv2.VideoCapture(self.path)
            if not cap.isOpened():
                raise CameraError("无法打开视频文件（编码格式不受支持？）")
            self.cap = cap
            self._is_image = False
            w = int(cap.get(self.cv2.CAP_PROP_FRAME_WIDTH) or 0)
            h = int(cap.get(self.cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            fps = float(cap.get(self.cv2.CAP_PROP_FPS) or 0.0)
            self._play_fps = float(min(60.0, max(5.0, fps if fps > 0 else 15.0)))
        self._next_t = time.monotonic()
        self._frame_id = 0
        self.info = make_info(source, width=w, height=h, path=self.path, replay_fps=self._play_fps)
        return self.info, self.read_state(), self.read_caps()

    def close(self) -> None:
        cap, self.cap = self.cap, None
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass
        self._still = None
        self.streaming = False

    def stream_on(self) -> None:
        if self.cap is None and self._still is None:
            raise CameraError("媒体文件未打开")
        self.streaming = True
        self._next_t = time.monotonic()

    def stream_off(self) -> None:
        self.streaming = False

    def get_frame(self, timeout_ms: int = 100):
        if not self.streaming:
            return None
        now = time.monotonic()
        wait = self._next_t - now
        if wait > 0:
            time.sleep(min(wait, max(0.004, timeout_ms / 1000.0)))
            if time.monotonic() < self._next_t:
                return None
        period = 1.0 / self._play_fps
        if self._is_image:
            gray = self._still
        else:
            ret, frame = self.cap.read()
            if not ret or frame is None:
                self._loop_count += 1
                self.cap.set(self.cv2.CAP_PROP_POS_FRAMES, 0)
                ret, frame = self.cap.read()
                if not ret or frame is None:
                    return None
            gray = self.cv2.cvtColor(frame, self.cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        self._frame_id += 1
        t = time.monotonic()
        self._next_t = max(self._next_t + period, t - 0.25 * period)
        if self._next_t - t > 2.0 * period:
            self._next_t = t + period
        h, w = gray.shape[:2]
        return np.ascontiguousarray(gray), self._frame_id, time.time_ns(), int(w), int(h)

    def read_state(self) -> Dict[str, Any]:
        state: Dict[str, Any] = {"PixelFormat_str": "静帧 → Mono8" if self._is_image else "视频 → Mono8"}
        w = h = 0
        if self._is_image and self._still is not None:
            h, w = self._still.shape[:2]
        elif self.cap is not None:
            w = int(self.cap.get(self.cv2.CAP_PROP_FRAME_WIDTH) or 0)
            h = int(self.cap.get(self.cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if w > 0:
            state["Width"] = w
        if h > 0:
            state["Height"] = h
        state["AcquisitionFrameRate"] = round(self._play_fps, 2)
        return state

    def read_caps(self) -> Dict[str, Any]:
        return {}

    def set_params(self, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        return self.read_state(), ["媒体文件回放不支持相机参数调节"]
