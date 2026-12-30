# -*- coding: utf-8 -*-
"""Hikrobot / Hikvision (MVS SDK, MvCameraControl) backend.

The MVS Python wrapper is loaded lazily from the locally installed MVS SDK so
the application starts normally on machines without it.  Devices are opened in
exclusive mode; frames are converted to 8-bit gray inside the SDK whenever the
sensor outputs Bayer / Mono10 / Mono12 / RGB data.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from ctypes import POINTER, byref, c_bool, c_ubyte, cast, memset, sizeof
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .base import BaseBackend, CameraError, CameraSource, friendly_error, make_info, to_gray_uint8

_LOCK = threading.RLock()
_SDK: Optional[Dict[str, Any]] = None
_INITIALIZED = False
_DLL_KEEPALIVE: List[Any] = []

_MVS_ROOT_CANDIDATES = [
    os.environ.get("FRAMEK_MVS_ROOT", ""),
    r"C:\Program Files (x86)\MVS",
    r"C:\Program Files\MVS",
    "/opt/MVS",
]
_RUNTIME_CANDIDATES = [
    os.environ.get("FRAMEK_MVS_RUNTIME", ""),
    r"C:\Program Files (x86)\Common Files\MVS\Runtime\Win64_x64",
    r"C:\Program Files\Common Files\MVS\Runtime\Win64_x64",
    r"C:\Program Files (x86)\Common Files\MVS\Runtime\Win32_i86",
]


def _find_sdk_dirs() -> Tuple[Optional[Path], Optional[Path]]:
    root = None
    for cand in _MVS_ROOT_CANDIDATES:
        if cand and (Path(cand) / "Development" / "Samples" / "Python" / "MvImport" / "MvCameraControl_class.py").exists():
            root = Path(cand)
            break
    if root is None:
        return None, None
    runtime = None
    for cand in _RUNTIME_CANDIDATES:
        if cand and (Path(cand) / "MvCameraControl.dll").exists():
            runtime = Path(cand)
            break
    return root, runtime


def sdk_available() -> Tuple[bool, str]:
    root, runtime = _find_sdk_dirs()
    if root is None:
        return False, "未检测到海康机器人 MVS SDK"
    if runtime is None:
        return False, "未找到 MVS Runtime (MvCameraControl.dll)"
    return True, str(root)


def load_sdk() -> Dict[str, Any]:
    """Import the MVS Python wrapper (idempotent, thread-safe)."""
    global _SDK, _INITIALIZED
    with _LOCK:
        if _SDK is not None:
            return _SDK
        root, runtime = _find_sdk_dirs()
        if root is None or runtime is None:
            raise CameraError("未检测到海康机器人 MVS SDK（需要 MVS 安装及 Python 示例目录）")
        samples = root / "Development" / "Samples" / "Python"
        mvimport = samples / "MvImport"
        if hasattr(os, "add_dll_directory"):
            try:
                _DLL_KEEPALIVE.append(os.add_dll_directory(str(runtime)))
            except OSError:
                pass
        os.environ["PATH"] = str(runtime) + os.pathsep + os.environ.get("PATH", "")
        for p in (str(mvimport), str(samples)):
            if p not in sys.path:
                sys.path.insert(0, p)
        import importlib
        try:
            mvc = importlib.import_module("MvCameraControl_class")
            hdr = importlib.import_module("CameraParams_header")
            const = importlib.import_module("CameraParams_const")
            pix = importlib.import_module("PixelType_header")
        except Exception as e:
            raise CameraError(f"MVS SDK 加载失败：{e}") from e
        _SDK = {"mvc": mvc, "hdr": hdr, "const": const, "pix": pix, "MvCamera": mvc.MvCamera}
        return _SDK


def _ensure_initialized() -> None:
    global _INITIALIZED
    with _LOCK:
        if _INITIALIZED:
            return
        sdk = load_sdk()
        try:
            sdk["MvCamera"].MV_CC_Initialize()
        except Exception as e:
            raise CameraError(f"MVS SDK 初始化失败：{e}") from e
        _INITIALIZED = True


def _dec(arr: Any) -> str:
    try:
        raw = memoryview(arr).tobytes()
    except Exception:
        return ""
    i = raw.find(b"\x00")
    if i >= 0:
        raw = raw[:i]
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("latin-1", "replace")


def _layers(sdk: Dict[str, Any]) -> int:
    c = sdk["const"]
    mask = 0
    for name in ("MV_GIGE_DEVICE", "MV_USB_DEVICE"):
        mask |= int(getattr(c, name, 0))
    return mask


def _enum_raw(sdk: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Enumerate devices and return plain-Python copies of their info."""
    hdr = sdk["hdr"]
    _ensure_initialized()
    dev_list = hdr.MV_CC_DEVICE_INFO_LIST()
    ret = sdk["MvCamera"].MV_CC_EnumDevices(_layers(sdk), dev_list)
    if ret != 0:
        raise CameraError(f"MVS 枚举设备失败 (0x{ret & 0xFFFFFFFF:08X})")
    out: List[Dict[str, Any]] = []
    c = sdk["const"]
    usb_layer = int(getattr(c, "MV_USB_DEVICE", 4))
    for i in range(int(dev_list.nDeviceNum)):
        info = cast(dev_list.pDeviceInfo[i], POINTER(hdr.MV_CC_DEVICE_INFO)).contents
        layer = int(info.nTLayerType)
        if layer == usb_layer:
            u = info.SpecialInfo.stUsb3VInfo
            vendor = _dec(u.chVendorName) or _dec(info.chVendorName)
            model = _dec(u.chModelName)
            serial = _dec(u.chSerialNumber)
            user = _dec(u.chUserDefinedName)
            transport = "USB3"
            ip = ""
        else:
            g = info.SpecialInfo.stGigEInfo
            vendor = _dec(info.chVendorName)
            model = _dec(g.chModelName)
            serial = _dec(g.chSerialNumber)
            user = _dec(g.chUserDefinedName)
            transport = "GigE"
            nip = int(g.nCurrentIp)
            ip = ".".join(str((nip >> s) & 0xFF) for s in (24, 16, 8, 0))
        out.append({
            "index": i, "layer": layer, "vendor": vendor.strip("\x00 ") or "Hikrobot",
            "model": model.strip("\x00 ") or "Camera", "serial": serial.strip("\x00 "),
            "user": user.strip("\x00 "), "transport": transport, "ip": ip,
            "raw": info,
        })
    return out


def enumerate_sources() -> List[CameraSource]:
    sdk = load_sdk()
    out: List[CameraSource] = []
    for d in _enum_raw(sdk):
        sn = d["serial"]
        name = d["model"] + (f"  ·  {sn}" if sn else "")
        if d["transport"] == "GigE" and d["ip"]:
            detail = f"MVS SDK · GigE {d['ip']}"
        else:
            detail = f"MVS SDK · {d['transport']}"
        out.append(CameraSource(
            backend="hikrobot", device_id=sn or f"idx{d['index']}", label=name,
            vendor=d["vendor"], model=d["model"], serial=sn, detail=detail, kind="camera",
            extra={"index": d["index"], "layer": d["layer"]},
        ))
    return out


_STATE_FLOAT = ("ExposureTime", "Gain", "AcquisitionFrameRate")
_STATE_INT = ("Width", "Height", "OffsetX", "OffsetY", "DeviceLinkThroughputLimit", "PayloadSize")


class HikrobotBackend(BaseBackend):
    key = "hikrobot"
    label = "海康机器人 MVS"

    def __init__(self) -> None:
        super().__init__()
        self.sdk = load_sdk()
        self.cam = None
        self._has_rate_enable: Optional[bool] = None

    # -- low level feature helpers ---------------------------------------- #
    def _get_float(self, key: str) -> Tuple[float, float, float]:
        hdr = self.sdk["hdr"]
        st = hdr.MVCC_FLOATVALUE()
        memset(byref(st), 0, sizeof(st))
        ret = self.cam.MV_CC_GetFloatValue(key, st)
        if ret != 0:
            raise CameraError(f"读取 {key} 失败 (0x{ret & 0xFFFFFFFF:08X})")
        return float(st.fCurValue), float(st.fMin), float(st.fMax)

    def _get_int(self, key: str) -> Tuple[int, int, int, int]:
        hdr = self.sdk["hdr"]
        st = hdr.MVCC_INTVALUE_EX()
        memset(byref(st), 0, sizeof(st))
        ret = self.cam.MV_CC_GetIntValueEx(key, st)
        if ret == 0:
            return int(st.nCurValue), int(st.nMin), int(st.nMax), int(st.nInc)
        st2 = hdr.MVCC_INTVALUE()
        memset(byref(st2), 0, sizeof(st2))
        ret = self.cam.MV_CC_GetIntValue(key, st2)
        if ret != 0:
            raise CameraError(f"读取 {key} 失败 (0x{ret & 0xFFFFFFFF:08X})")
        return int(st2.nCurValue), int(st2.nMin), int(st2.nMax), int(st2.nInc)

    def _get_bool(self, key: str) -> bool:
        val = c_bool(False)
        ret = self.cam.MV_CC_GetBoolValue(key, val)
        if ret != 0:
            raise CameraError(f"读取 {key} 失败 (0x{ret & 0xFFFFFFFF:08X})")
        return bool(val.value)

    def _get_enum(self, key: str) -> int:
        hdr = self.sdk["hdr"]
        st = hdr.MVCC_ENUMVALUE()
        memset(byref(st), 0, sizeof(st))
        ret = self.cam.MV_CC_GetEnumValue(key, st)
        if ret != 0:
            raise CameraError(f"读取 {key} 失败 (0x{ret & 0xFFFFFFFF:08X})")
        return int(st.nCurValue)

    def _rate_enable_supported(self) -> bool:
        if self._has_rate_enable is None:
            try:
                self._get_bool("AcquisitionFrameRateEnable")
                self._has_rate_enable = True
            except Exception:
                self._has_rate_enable = False
        return self._has_rate_enable

    # -- lifecycle --------------------------------------------------------- #
    def open(self, source: CameraSource) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
        sdk = self.sdk
        hdr = sdk["hdr"]
        try:
            devices = _enum_raw(sdk)
        except Exception as e:
            raise CameraError(friendly_error(e)) from e
        if not devices:
            raise CameraError("未发现海康机器人 MVS 相机。")
        match = None
        for d in devices:
            if source.serial and d["serial"] == source.serial:
                match = d
                break
        if match is None:
            idx = int(source.extra.get("index", -1))
            for d in devices:
                if d["index"] == idx:
                    match = d
                    break
        if match is None:
            match = devices[0]
        try:
            self.cam = sdk["MvCamera"]()
            ret = self.cam.MV_CC_CreateHandle(match["raw"])
            if ret != 0:
                raise CameraError(f"创建相机句柄失败 (0x{ret & 0xFFFFFFFF:08X})")
            access = int(getattr(sdk["const"], "MV_ACCESS_Exclusive", 1))
            ret = self.cam.MV_CC_OpenDevice(access, 0)
            if ret != 0:
                raise CameraError(f"打开相机失败 (0x{ret & 0xFFFFFFFF:08X})")
            if match["layer"] == int(getattr(sdk["const"], "MV_GIGE_DEVICE", 1)):
                try:
                    pkt = self.cam.MV_CC_GetOptimalPacketSize()
                    if pkt > 0:
                        self.cam.MV_CC_SetIntValue("GevSCPSPacketSize", pkt)
                except Exception:
                    pass
            try:
                self.cam.MV_CC_SetEnumValue("TriggerMode", 0)
            except Exception:
                pass
            try:
                self._get_bool("AcquisitionFrameRateEnable")
                self._has_rate_enable = True
            except Exception:
                self._has_rate_enable = False
        except Exception as e:
            self.close()
            raise CameraError(friendly_error(e)) from e
        self.info = make_info(
            source, vendor=match["vendor"], model=match["model"], serial=match["serial"],
            transport=match["transport"],
        )
        return self.info, self.read_state(), self.read_caps()

    def close(self) -> None:
        cam, self.cam = self.cam, None
        if cam is not None:
            for fn in ("MV_CC_StopGrabbing", "MV_CC_CloseDevice", "MV_CC_DestroyHandle"):
                try:
                    getattr(cam, fn)()
                except Exception:
                    pass
        self.streaming = False

    def stream_on(self) -> None:
        if self.cam is None:
            raise CameraError("相机未打开")
        if not self.streaming:
            ret = self.cam.MV_CC_StartGrabbing()
            if ret != 0:
                raise CameraError(f"启动取流失败 (0x{ret & 0xFFFFFFFF:08X})")
            self.streaming = True

    def stream_off(self) -> None:
        if self.cam is not None and self.streaming:
            try:
                self.cam.MV_CC_StopGrabbing()
            finally:
                self.streaming = False

    def get_frame(self, timeout_ms: int = 100):
        if self.cam is None or not self.streaming:
            return None
        hdr = self.sdk["hdr"]
        pix = self.sdk["pix"]
        st_out = hdr.MV_FRAME_OUT()
        memset(byref(st_out), 0, sizeof(st_out))
        ret = self.cam.MV_CC_GetImageBuffer(st_out, int(max(10, timeout_ms)))
        if ret != 0:
            return None
        try:
            fi = st_out.stFrameInfo
            w, h, length = int(fi.nWidth), int(fi.nHeight), int(fi.nFrameLen)
            mono8 = int(getattr(pix, "PixelType_Gvsp_Mono8", 17301505))
            if int(fi.enPixelType) == mono8 and length >= w * h:
                raw = np.empty(w * h, dtype=np.uint8)
                from ctypes import memmove
                memmove(raw.ctypes.data, st_out.pBufAddr, w * h)
                gray = raw.reshape(h, w).copy()
            else:
                rgb_type = int(getattr(pix, "PixelType_Gvsp_RGB8_Packed", 35127316))
                buf = (c_ubyte * (w * h * 3))()
                param = hdr.MV_CC_PIXEL_CONVERT_PARAM()
                memset(byref(param), 0, sizeof(param))
                param.nWidth = w
                param.nHeight = h
                param.enSrcPixelType = fi.enPixelType
                param.pSrcData = st_out.pBufAddr
                param.nSrcDataLen = length
                param.enDstPixelType = rgb_type
                param.pDstBuffer = cast(buf, POINTER(c_ubyte))
                param.nDstBufferSize = w * h * 3
                ret2 = self.cam.MV_CC_ConvertPixelTypeEx(param)
                if ret2 != 0:
                    raise CameraError(f"像素格式转换失败 (0x{ret2 & 0xFFFFFFFF:08X})")
                rgb = np.frombuffer(buf, dtype=np.uint8, count=w * h * 3).reshape(h, w, 3)
                f = rgb.astype(np.float32)
                gray = np.clip(0.299 * f[..., 0] + 0.587 * f[..., 1] + 0.114 * f[..., 2], 0, 255).astype(np.uint8)
            ts = (int(fi.nDevTimeStampHigh) << 32) | int(fi.nDevTimeStampLow)
            return gray, int(fi.nFrameNum), int(ts), w, h
        finally:
            try:
                self.cam.MV_CC_FreeImageBuffer(st_out)
            except Exception:
                pass

    # -- parameters -------------------------------------------------------- #
    def read_state(self) -> Dict[str, Any]:
        state: Dict[str, Any] = {}
        if self.cam is None:
            return state
        for key in _STATE_FLOAT:
            try:
                state[key] = self._get_float(key)[0]
            except Exception:
                pass
        for key in _STATE_INT:
            try:
                state[key] = self._get_int(key)[0]
            except Exception:
                pass
        try:
            state["PixelFormat"] = self._get_enum("PixelFormat")
        except Exception:
            pass
        state["PixelFormat_str"] = "Mono8 / 8-bit Gray"
        try:
            if self._rate_enable_supported():
                state["AcquisitionFrameRateMode"] = 1 if self._get_bool("AcquisitionFrameRateEnable") else 0
            else:
                state["AcquisitionFrameRateMode"] = 1 if self._get_enum("AcquisitionFrameRateMode") else 0
        except Exception:
            pass
        try:
            state["TriggerMode"] = self._get_enum("TriggerMode")
        except Exception:
            pass
        return state

    def read_caps(self) -> Dict[str, Any]:
        caps: Dict[str, Any] = {}
        if self.cam is None:
            return caps

        def frange(key: str):
            try:
                cur, lo, hi = self._get_float(key)
                return [lo, hi, 0.0]
            except Exception:
                return None

        def irange(key: str):
            try:
                cur, lo, hi, inc = self._get_int(key)
                return [lo, hi, inc]
            except Exception:
                return None

        caps["exposure_us"] = frange("ExposureTime")
        caps["gain_db"] = frange("Gain")
        caps["fps"] = frange("AcquisitionFrameRate")
        caps["width"] = irange("Width")
        caps["height"] = irange("Height")
        caps["throughput"] = irange("DeviceLinkThroughputLimit")
        if self._rate_enable_supported():
            caps["fps_mode"] = True
        else:
            try:
                self._get_enum("AcquisitionFrameRateMode")
                caps["fps_mode"] = True
            except Exception:
                pass
        return caps

    def set_params(self, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        if self.cam is None:
            raise CameraError("相机未打开")
        errors: List[str] = []
        allowed = ("ExposureTime", "Gain", "AcquisitionFrameRate", "AcquisitionFrameRateMode",
                   "DeviceLinkThroughputLimit", "TriggerMode")

        def chk(ret: int, label: str) -> None:
            if ret != 0:
                errors.append(f"{label} 失败 (0x{ret & 0xFFFFFFFF:08X})")

        for name, value in params.items():
            if name not in allowed:
                errors.append(f"不支持的参数 {name}")
                continue
            try:
                if name == "ExposureTime":
                    try:
                        self.cam.MV_CC_SetEnumValue("ExposureAuto", 0)
                    except Exception:
                        pass
                    chk(self.cam.MV_CC_SetFloatValue("ExposureTime", float(value)), "曝光设置")
                elif name == "Gain":
                    try:
                        self.cam.MV_CC_SetEnumValue("GainAuto", 0)
                    except Exception:
                        pass
                    chk(self.cam.MV_CC_SetFloatValue("Gain", float(value)), "增益设置")
                elif name == "AcquisitionFrameRate":
                    chk(self.cam.MV_CC_SetFloatValue("AcquisitionFrameRate", float(value)), "帧率设置")
                elif name == "AcquisitionFrameRateMode":
                    if self._rate_enable_supported():
                        chk(self.cam.MV_CC_SetBoolValue("AcquisitionFrameRateEnable", bool(int(value))), "帧率模式设置")
                    else:
                        chk(self.cam.MV_CC_SetEnumValue("AcquisitionFrameRateMode", int(value)), "帧率模式设置")
                elif name == "DeviceLinkThroughputLimit":
                    chk(self.cam.MV_CC_SetIntValue("DeviceLinkThroughputLimit", int(round(float(value)))), "带宽限制设置")
                elif name == "TriggerMode":
                    chk(self.cam.MV_CC_SetEnumValue("TriggerMode", int(value)), "触发模式设置")
            except Exception as e:
                errors.append(f"{name}: {friendly_error(e)}")
        return self.read_state(), errors

    def set_roi(self, width: int, height: int) -> Dict[str, Any]:
        if self.cam is None:
            raise CameraError("相机未打开")
        was = self.streaming
        caps = self.read_caps()
        sw = int((caps.get("width") or [8, 1280, 8])[2] or 1)
        sh = int((caps.get("height") or [4, 1024, 4])[2] or 1)
        w = max(sw, int(round(int(width) / sw)) * sw)
        h = max(sh, int(round(int(height) / sh)) * sh)
        if was:
            self.stream_off()
            time.sleep(0.05)
        try:
            for key, val in (("OffsetX", 0), ("OffsetY", 0), ("Width", w), ("Height", h), ("OffsetX", 0), ("OffsetY", 0)):
                ret = self.cam.MV_CC_SetIntValue(key, int(val))
                if ret != 0:
                    raise CameraError(f"ROI 设置 {key} 失败 (0x{ret & 0xFFFFFFFF:08X})")
        finally:
            if was:
                time.sleep(0.05)
                self.stream_on()
        return self.read_state()
