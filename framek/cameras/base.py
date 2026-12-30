# -*- coding: utf-8 -*-
"""Backend-neutral camera types shared by all drivers and the capture worker."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


class CameraError(RuntimeError):
    pass


@dataclass
class CameraSource:
    """A selectable input device (or media file / simulator)."""

    backend: str
    device_id: str
    label: str
    vendor: str = ""
    model: str = ""
    serial: str = ""
    detail: str = ""
    kind: str = "camera"          # camera | uvc | file | demo
    simulated: bool = False
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.backend}|{self.device_id}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "backend": self.backend, "device_id": self.device_id, "label": self.label,
            "vendor": self.vendor, "model": self.model, "serial": self.serial,
            "detail": self.detail, "kind": self.kind, "simulated": self.simulated,
            "extra": self.extra,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "CameraSource":
        return cls(
            backend=d["backend"], device_id=d["device_id"], label=d.get("label", ""),
            vendor=d.get("vendor", ""), model=d.get("model", ""), serial=d.get("serial", ""),
            detail=d.get("detail", ""), kind=d.get("kind", "camera"),
            simulated=bool(d.get("simulated", False)), extra=dict(d.get("extra") or {}),
        )


@dataclass
class FramePacket:
    seq: int
    frame_id: int
    cam_ts_ns: int
    host_t: float
    mono_t: float
    gray: np.ndarray
    simulated: bool = False
    kind: str = "camera"


def friendly_error(exc: BaseException) -> str:
    text = str(exc) or type(exc).__name__
    low = text.lower()
    if ("been open" in low or "is open" in low or "repeat" in low or "access" in low
            or "opened" in low or "0x80110005" in low or "exclusive" in low
            or "in use" in low or "busy" in low):
        return "设备正被其他程序占用（如 GalaxyView / MVS）。请关闭占用程序后重试，或改用其他输入源 / 合成演示。"
    if "not found" in low or "offline" in low or "no device" in low:
        return "未发现设备或设备已离线，请检查数据线与供电。"
    return text


def _to_u8(a: np.ndarray) -> np.ndarray:
    if a.dtype == np.uint8:
        return np.ascontiguousarray(a)
    mx = float(a.max()) if a.size else 0.0
    f = a.astype(np.float32)
    if mx > 255.0:
        # 16-bit container (Mono10/12 left or right aligned): normalise by
        # the container's full range so the display gain stays predictable.
        bits = 16 if a.dtype == np.uint16 or mx > 4095 else 12
        f = f * (255.0 / float((1 << bits) - 1))
    return np.clip(f, 0.0, 255.0).astype(np.uint8)


def to_gray_uint8(data: Any, width: int, height: int, fmt: str = "") -> np.ndarray:
    """Best-effort conversion of backend buffers into a 2-D uint8 gray frame."""
    arr = np.asarray(data)
    w, h = int(width), int(height)
    if w <= 0 or h <= 0:
        raise CameraError("无效的帧尺寸")
    total = w * h
    fmt_l = str(fmt).lower()
    if arr.ndim == 3:
        a = arr[:h, :w, :3]
        if a.ndim == 3 and a.shape[2] == 3:
            f = a.astype(np.float32)
            # BGR order for OpenCV; weights differ by <2% in the worst case,
            # so the same luminance formula is used for RGB-packed buffers.
            return np.clip(0.114 * f[..., 0] + 0.587 * f[..., 1] + 0.299 * f[..., 2], 0, 255).astype(np.uint8)
    if "bayer" in fmt_l and arr.dtype == np.uint8 and arr.size >= total:
        raw = np.ascontiguousarray(arr.reshape(-1)[:total].reshape(h, w))
        try:
            import cv2
            key = fmt_l.replace("bayer", "")[:2]
            code = {
                "rg": cv2.COLOR_BayerRG2BGR, "gr": cv2.COLOR_BayerGR2BGR,
                "gb": cv2.COLOR_BayerGB2BGR, "bg": cv2.COLOR_BayerBG2BGR,
            }.get(key, cv2.COLOR_BayerRG2BGR)
            return cv2.cvtColor(cv2.cvtColor(raw, code), cv2.COLOR_BGR2GRAY)
        except Exception:
            return raw
    if arr.dtype == np.uint8 and arr.size >= total * 3:
        flat = arr.reshape(-1)[: total * 3].reshape(h, w, 3)
        f = flat.astype(np.float32)
        return np.clip(0.114 * f[..., 0] + 0.587 * f[..., 1] + 0.299 * f[..., 2], 0, 255).astype(np.uint8)
    if arr.size >= total:
        return _to_u8(arr.reshape(-1)[:total].reshape(h, w))
    raise CameraError(f"无法解析像素格式：{fmt or arr.dtype}（{arr.size} 字节，期望 ≥ {total}）")


class BaseBackend:
    """Synchronous driver interface. All calls happen on the capture thread."""

    key = "base"
    label = "Base"

    def __init__(self) -> None:
        self.info: Dict[str, Any] = {}
        self.streaming = False

    # lifecycle -----------------------------------------------------------
    def open(self, source: CameraSource) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError

    def stream_on(self) -> None:
        raise NotImplementedError

    def stream_off(self) -> None:
        raise NotImplementedError

    def get_frame(self, timeout_ms: int = 100) -> Optional[Tuple[np.ndarray, int, int, int, int]]:
        """Return ``(gray, frame_id, timestamp_ns, width, height)`` or ``None``."""
        raise NotImplementedError

    # parameters ----------------------------------------------------------
    def read_state(self) -> Dict[str, Any]:
        return {}

    def read_caps(self) -> Dict[str, Any]:
        return {}

    def set_params(self, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        state = self.read_state()
        errors = [f"参数 {k} 不受当前设备支持" for k in params]
        return state, errors

    def set_roi(self, width: int, height: int) -> Dict[str, Any]:
        raise CameraError("当前输入源不支持 ROI 设置")

    def read_stats(self) -> Dict[str, Any]:
        return {}


def make_info(source: CameraSource, **extra: Any) -> Dict[str, Any]:
    info = {
        "backend": source.backend,
        "kind": source.kind,
        "simulated": bool(source.simulated),
        "vendor": source.vendor or source.backend,
        "model": source.model or source.label,
        "serial": source.serial or "",
        "label": source.label,
        "device_id": source.device_id,
    }
    info.update(extra)
    return info
