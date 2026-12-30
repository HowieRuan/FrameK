# -*- coding: utf-8 -*-
"""Daheng Imaging (Galaxy SDK / gxipy) backend."""
from __future__ import annotations

import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from ..paths import SDK_ROOT
from .base import BaseBackend, CameraError, CameraSource, friendly_error, make_info

_SDK_LOCK = threading.Lock()
_GX = None
_DLL_KEEPALIVE: List[Any] = []

_STATE_FLOAT = ("ExposureTime", "Gain", "AcquisitionFrameRate")
_STATE_INT = (
    "Width", "Height", "OffsetX", "OffsetY", "DeviceLinkThroughputLimit",
    "PayloadSize", "DeviceLinkCurrentThroughput", "CurrentAcquisitionFrameRate",
)
_STATE_ENUM = ("AcquisitionFrameRateMode", "TriggerMode", "PixelFormat")


def sdk_available() -> Tuple[bool, str]:
    root = SDK_ROOT
    needed = [root / "APIDll" / "Win64", root / "GenICam" / "bin" / "Win64_x64", root / "Samples" / "Python SDK"]
    missing = [str(p) for p in needed if not p.exists()]
    if missing:
        return False, "未检测到 Galaxy SDK"
    return True, str(root)


def load_gxipy(sdk_root=SDK_ROOT):
    """Import the bundled gxipy module and preload its native dependencies."""
    global _GX
    with _SDK_LOCK:
        if _GX is not None:
            return _GX
        root = sdk_root
        dll_dir = root / "APIDll" / "Win64"
        genicam_dir = root / "GenICam" / "bin" / "Win64_x64"
        samples = root / "Samples" / "Python SDK"
        for p in (dll_dir, genicam_dir, samples):
            if not p.exists():
                raise CameraError(f"Galaxy SDK 路径不存在：{p}")
        import ctypes

        if hasattr(os, "add_dll_directory"):
            _DLL_KEEPALIVE.append(os.add_dll_directory(str(dll_dir)))
            _DLL_KEEPALIVE.append(os.add_dll_directory(str(genicam_dir)))
        os.environ["PATH"] = os.pathsep.join([str(dll_dir), str(genicam_dir), os.environ.get("PATH", "")])
        for folder, name in (
            (dll_dir, "msvcr100.dll"), (dll_dir, "msvcp100.dll"),
            (genicam_dir, "msvcr120.dll"), (genicam_dir, "msvcp120.dll"),
            (genicam_dir, "GCBase_MD_VC120_v3_0.dll"), (genicam_dir, "GenApi_MD_VC120_v3_0.dll"),
        ):
            try:
                _DLL_KEEPALIVE.append(ctypes.WinDLL(str(folder / name)))
            except OSError:
                pass
        if str(samples) not in sys.path:
            sys.path.insert(0, str(samples))
        old_cwd = os.getcwd()
        try:
            os.chdir(str(dll_dir))
            import gxipy  # type: ignore
        except Exception as e:
            raise CameraError(f"Galaxy SDK (gxipy) 加载失败：{e}") from e
        finally:
            try:
                os.chdir(old_cwd)
            except Exception:
                pass
        _GX = gxipy
        return _GX


def enumerate_sources() -> List[CameraSource]:
    gx = load_gxipy()
    try:
        dm = gx.DeviceManager()
        num, infos = dm.update_device_list()
    except Exception as e:
        raise CameraError(friendly_error(e)) from e
    out: List[CameraSource] = []
    for it in infos or []:
        sn = str(it.get("sn", "") or "")
        model = str(it.get("model_name", "") or "Daheng Camera")
        vendor = str(it.get("vendor_name", "") or "Daheng Imaging")
        label = f"{model}" + (f"  ·  {sn}" if sn else "")
        out.append(CameraSource(
            backend="daheng", device_id=sn or str(it.get("index", 1)), label=label,
            vendor=vendor, model=model, serial=sn,
            detail=f"Galaxy SDK · USB3 #{it.get('index', '?')}", kind="camera",
            extra={"index": int(it.get("index", 1) or 1)},
        ))
    return out


class DahengBackend(BaseBackend):
    key = "daheng"
    label = "大恒 Galaxy SDK"

    def __init__(self) -> None:
        super().__init__()
        self.gx = load_gxipy()
        self.dm = None
        self.cam = None

    def open(self, source: CameraSource) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
        gx = self.gx
        try:
            self.dm = gx.DeviceManager()
            num, infos = self.dm.update_device_list()
        except Exception as e:
            raise CameraError(friendly_error(e)) from e
        if not num:
            raise CameraError("未发现大恒相机。请检查 USB3 连接，或选择其他输入源。")
        info = None
        if source.serial:
            for it in infos:
                if str(it.get("sn")) == str(source.serial):
                    info = it
                    break
        if info is None and source.extra.get("index") is not None:
            idx = int(source.extra["index"])
            for it in infos:
                if int(it.get("index", -1)) == idx:
                    info = it
                    break
        if info is None:
            info = infos[0]
        self.source_info = {
            "vendor": str(info.get("vendor_name", "") or "Daheng Imaging"),
            "model": str(info.get("model_name", "") or "Daheng Camera"),
            "serial": str(info.get("sn", "") or ""),
            "display_name": str(info.get("display_name", "") or ""),
            "device_count": int(num),
        }
        try:
            self.cam = self.dm.open_device_by_sn(str(info.get("sn", "")))
            if self.cam is None:
                raise CameraError("打开相机失败（设备可能被占用）")
            try:
                self.cam.TriggerMode.set(0)
            except Exception:
                pass
            try:
                self.cam.data_stream[0].set_acquisition_buffer_number(8)
            except Exception:
                pass
        except Exception as e:
            self.close()
            raise CameraError(friendly_error(e)) from e
        self.info = make_info(source, **self.source_info)
        return self.info, self.read_state(), self.read_caps()

    def close(self) -> None:
        cam, self.cam = self.cam, None
        if cam is not None:
            try:
                if self.streaming:
                    cam.stream_off()
            except Exception:
                pass
            try:
                cam.close_device()
            except Exception:
                pass
        self.streaming = False

    def stream_on(self) -> None:
        if self.cam is None:
            raise CameraError("相机未打开")
        if not self.streaming:
            self.cam.stream_on()
            self.streaming = True

    def stream_off(self) -> None:
        if self.cam is not None and self.streaming:
            try:
                self.cam.stream_off()
            finally:
                self.streaming = False

    def get_frame(self, timeout_ms: int = 100):
        if self.cam is None or not self.streaming:
            return None
        raw = self.cam.data_stream[0].get_image(int(timeout_ms))
        if raw is None:
            return None
        arr = raw.get_numpy_array()
        if arr is None:
            return None
        gray = np.array(arr, copy=True)
        if gray.dtype != np.uint8:
            gray = np.clip(gray, 0, 255).astype(np.uint8)
        if gray.ndim == 3:
            gray = gray[:, :, 0]
        return gray, int(raw.get_frame_id()), int(raw.get_timestamp()), int(raw.get_width()), int(raw.get_height())

    def read_state(self) -> Dict[str, Any]:
        cam = self.cam
        state: Dict[str, Any] = {}
        if cam is None:
            return state
        for name in _STATE_FLOAT:
            try:
                state[name] = float(getattr(cam, name).get())
            except Exception:
                pass
        for name in _STATE_INT:
            try:
                state[name] = int(getattr(cam, name).get())
            except Exception:
                pass
        for name in _STATE_ENUM:
            try:
                val, sym = getattr(cam, name).get()
                state[name] = int(val)
                state[name + "_str"] = str(sym)
            except Exception:
                pass
        return state

    def read_caps(self) -> Dict[str, Any]:
        cam = self.cam
        caps: Dict[str, Any] = {}
        if cam is None:
            return caps

        def num_range(name: str):
            try:
                r = getattr(cam, name).get_range()
                return [r.get("min"), r.get("max"), r.get("inc", 0)]
            except Exception:
                return None

        caps["exposure_us"] = num_range("ExposureTime")
        caps["gain_db"] = num_range("Gain")
        caps["width"] = num_range("Width")
        caps["height"] = num_range("Height")
        caps["fps"] = num_range("AcquisitionFrameRate")
        caps["throughput"] = num_range("DeviceLinkThroughputLimit")
        caps["fps_mode"] = True
        return caps

    def set_params(self, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        cam = self.cam
        if cam is None:
            raise CameraError("相机未打开")
        errors: List[str] = []
        allowed = ("ExposureTime", "Gain", "AcquisitionFrameRate", "AcquisitionFrameRateMode",
                   "DeviceLinkThroughputLimit", "TriggerMode")
        for name, value in params.items():
            if name not in allowed:
                errors.append(f"不支持的参数 {name}")
                continue
            try:
                if name == "DeviceLinkThroughputLimit":
                    value = int(round(float(value) / 1_000_000.0)) * 1_000_000
                getattr(cam, name).set(value)
            except Exception as e:
                errors.append(f"{name}: {friendly_error(e)}")
        return self.read_state(), errors

    def set_roi(self, width: int, height: int) -> Dict[str, Any]:
        cam = self.cam
        if cam is None:
            raise CameraError("相机未打开")
        was = self.streaming
        step_w = int((self.read_caps().get("width") or [8, 1280, 8])[2] or 8)
        step_h = int((self.read_caps().get("height") or [4, 1024, 4])[2] or 4)
        w = max(step_w, int(round(int(width) / step_w)) * step_w)
        h = max(step_h, int(round(int(height) / step_h)) * step_h)
        if was:
            self.stream_off()
            time.sleep(0.05)
        try:
            cam.OffsetX.set(0)
            cam.OffsetY.set(0)
            cam.Width.set(w)
            cam.Height.set(h)
            cam.OffsetX.set(0)
            cam.OffsetY.set(0)
        finally:
            if was:
                time.sleep(0.05)
                self.stream_on()
        return self.read_state()

    def read_stats(self) -> Dict[str, Any]:
        cam = self.cam
        out: Dict[str, Any] = {}
        if cam is None:
            return out
        try:
            ds = cam.data_stream[0]
            for nm in ("StreamDeliveredFrameCount", "StreamLostFrameCount", "StreamIncompleteFrameCount"):
                try:
                    out[nm] = int(getattr(ds, nm).get())
                except Exception:
                    pass
        except Exception:
            pass
        for nm in ("DeviceLinkCurrentThroughput", "CurrentAcquisitionFrameRate"):
            try:
                out[nm] = float(getattr(cam, nm).get())
            except Exception:
                pass
        return out
