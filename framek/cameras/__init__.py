# -*- coding: utf-8 -*-
"""Vendor-neutral camera layer for FrameK."""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from .base import BaseBackend, CameraError, CameraSource, FramePacket, friendly_error, to_gray_uint8

BACKEND_LABELS: Dict[str, str] = {
    "daheng": "大恒 Galaxy SDK",
    "hikrobot": "海康机器人 MVS",
    "gentl": "通用 GenTL / GenICam",
    "opencv": "UVC / OpenCV",
    "file": "媒体文件",
    "demo": "合成演示",
}


def create_backend(key: str) -> BaseBackend:
    """Instantiate a backend lazily so missing SDKs never break startup."""
    if key == "daheng":
        from .daheng import DahengBackend
        return DahengBackend()
    if key == "hikrobot":
        from .hikrobot import HikrobotBackend
        return HikrobotBackend()
    if key == "gentl":
        from .gentl import GenTLBackend
        return GenTLBackend()
    if key == "opencv":
        from .opencv_backend import UvcBackend
        return UvcBackend()
    if key == "file":
        from .opencv_backend import FileBackend
        return FileBackend()
    if key == "demo":
        from .demo import DemoBackend
        return DemoBackend()
    raise CameraError(f"未知的相机后端：{key}")


def _enumerators():
    from . import daheng, gentl, hikrobot, opencv_backend
    return [
        ("daheng", "大恒 Galaxy SDK", "USB3 Vision · gxipy", daheng.enumerate_sources),
        ("hikrobot", "海康机器人 MVS", "USB3 / GigE · MvCameraControl", hikrobot.enumerate_sources),
        ("gentl", "通用 GenTL / GenICam", "harvesters · 任意 .cti Producer", gentl.enumerate_sources),
        ("opencv", "UVC / OpenCV", "USB 视频设备 / 虚拟摄像头", opencv_backend.enumerate_sources),
    ]


def scan_sources(skip: Tuple[str, ...] = ()) -> Tuple[List[CameraSource], List[Dict[str, Any]]]:
    """Enumerate every backend.  Never raises: failures are reported in status."""
    import time
    sources: List[CameraSource] = []
    status: List[Dict[str, Any]] = []
    for key, label, detail, fn in _enumerators():
        if key in skip:
            status.append({"key": key, "label": label, "detail": detail, "ok": True, "count": -1,
                           "skipped": True, "message": "已连接，本次跳过扫描", "elapsed": 0.0})
            continue
        t0 = time.monotonic()
        try:
            found = fn() or []
            sources.extend(found)
            status.append({"key": key, "label": label, "detail": detail, "ok": True, "count": len(found),
                           "skipped": False, "message": f"{len(found)} 台设备" if found else "未发现设备",
                           "elapsed": round(time.monotonic() - t0, 2)})
        except Exception as e:
            status.append({"key": key, "label": label, "detail": detail, "ok": False, "count": 0,
                           "skipped": False, "message": friendly_error(e),
                           "elapsed": round(time.monotonic() - t0, 2)})
    # De-duplicate generic GenTL devices that are already exposed by a native backend.
    native_serials = {s.serial for s in sources if s.backend in ("daheng", "hikrobot") and s.serial}
    native_models = {s.model.lower() for s in sources if s.backend in ("daheng", "hikrobot")}
    kept: List[CameraSource] = []
    for s in sources:
        if s.backend == "gentl":
            if s.serial and s.serial in native_serials:
                continue
            if not s.serial and s.model.lower() in native_models:
                continue
        kept.append(s)
    from .demo import demo_source
    kept.append(demo_source())
    status.append({"key": "demo", "label": "合成演示", "detail": "内置模拟样品", "ok": True, "count": 1,
                   "skipped": False, "message": "始终可用（非实测）", "elapsed": 0.0})
    return kept, status


def backend_diagnostics() -> List[Dict[str, Any]]:
    """Fast availability check without enumerating devices (for Settings)."""
    out: List[Dict[str, Any]] = []
    for key, label, detail, fn in _enumerators():
        try:
            if key == "daheng":
                from .daheng import sdk_available
                ok, msg = sdk_available()
            elif key == "hikrobot":
                from .hikrobot import sdk_available
                ok, msg = sdk_available()
            elif key == "gentl":
                from .gentl import sdk_available
                ok, msg = sdk_available()
            else:
                from .opencv_backend import sdk_available
                ok, msg = sdk_available()
        except Exception as e:
            ok, msg = False, str(e)
        out.append({"key": key, "label": label, "detail": detail, "ok": bool(ok), "message": msg})
    return out
