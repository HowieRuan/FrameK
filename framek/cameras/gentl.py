# -*- coding: utf-8 -*-
"""Generic GenTL / GenICam backend via the ``harvesters`` library.

Any vendor that ships a GenTL Producer (.cti) becomes usable: Basler pylon,
FLIR/Teledyne Spinnaker, The Imaging Source, Matrix Vision, Hikrobot, Daheng
and others.  CTI files are discovered from (in order): ``FRAMEK_GENTL_PATH``,
``GENICAM_GENTL64_PATH``, the project ``gentl/`` folder, and known vendor
install locations for Daheng Galaxy SDK and Hikrobot MVS.
"""
from __future__ import annotations

from contextlib import contextmanager
import glob
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import numpy as np

from ..paths import GENTL_DIR
from .base import BaseBackend, CameraError, CameraSource, friendly_error, make_info, to_gray_uint8


@contextmanager
def _quiet_native_stderr():
    """Swallow C-level stderr chatter from some GenTL producers.

    Daheng's GxGVTL / GxUSBTL / GxU3VTL print dozens of "GenTL producer does
    not implement ..." lines straight to file descriptor 2 while enumerating.
    They are harmless but look like errors in a console, so fd 2 is pointed at
    the null device for the duration of the call.  Python exceptions are not
    affected; in a windowed (no-console) build the dup simply fails and the
    block runs unchanged.
    """
    try:
        sys.stderr.flush()  # type: ignore[union-attr]
    except Exception:
        pass
    try:
        saved = os.dup(2)
    except Exception:
        yield
        return
    try:
        null_fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(null_fd, 2)
        finally:
            os.close(null_fd)
    except Exception:
        os.close(saved)
        yield
        return
    try:
        yield
    finally:
        try:
            os.dup2(saved, 2)
        except Exception:
            pass
        try:
            os.close(saved)
        except Exception:
            pass


def _split_env_paths(value: str) -> List[str]:
    return [p for p in value.split(os.pathsep) if p.strip()]


def find_ctis() -> List[str]:
    """Return existing GenTL Producer (.cti) files in deterministic order."""
    found: List[str] = []
    seen = set()

    def add(p: str) -> None:
        if not p:
            return
        path = Path(p)
        if path.is_dir():
            candidates = sorted(path.glob("*.cti"))
        elif path.suffix.lower() == ".cti" and path.exists():
            candidates = [path]
        else:
            candidates = []
        for c in candidates:
            key = os.path.normcase(os.path.abspath(str(c)))
            if key not in seen and c.exists():
                seen.add(key)
                found.append(str(c.resolve()))

    # 1) Explicit env vars (file or directory entries)
    for env_name in ("FRAMEK_GENTL_PATH", "GENICAM_GENTL64_PATH"):
        for entry in _split_env_paths(os.environ.get(env_name, "")):
            add(entry)
    # 2) Project drop-in folder + optional genicam subfolder
    add(str(GENTL_DIR))
    add(str(GENTL_DIR / "genicam"))
    # 3) Daheng Galaxy SDK
    for cti in ("GxU3VTL.cti", "GxGVTL.cti", "GxUSBTL.cti"):
        add(str(Path(r"C:\Program Files\Daheng Imaging\GalaxySDK\GenTL\Win64") / cti))
    # 4) Hikrobot MVS
    for cti in ("MvProducerU3V.cti", "MvProducerGEV.cti"):
        add(str(Path(r"C:\Program Files (x86)\Common Files\MVS\Runtime\Win64_x64") / cti))
    # 5) Basler pylon (common install roots, shallow recursive glob)
    for base in (r"C:\Program Files\Basler", r"C:\Program Files (x86)\Basler", r"C:\Program Files\Common Files\Basler"):
        if os.path.isdir(base):
            for p in sorted(glob.glob(os.path.join(base, "pylon*", "Runtime", "**", "*.cti"), recursive=True)):
                add(p)
    return found


def sdk_available() -> Tuple[bool, str]:
    try:
        import harvesters  # noqa: F401
    except Exception:
        return False, "未安装 harvesters (pip install harvesters)"
    ctis = find_ctis()
    if not ctis:
        return False, "harvesters 可用，但未找到 GenTL Producer (.cti)"
    return True, f"harvesters + {len(ctis)} 个 GenTL Producer"


def _import_harvester():
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from harvesters.core import Harvester  # type: ignore
        return Harvester
    except Exception as e:
        raise CameraError("未安装 harvesters；通用 GenTL 后端不可用（pip install harvesters）") from e


def _load_harvester(Harvester):
    ctis = find_ctis()
    if not ctis:
        raise CameraError("未找到 GenTL Producer (.cti)。请将厂商 .cti 放入 gentl/ 目录或设置 FRAMEK_GENTL_PATH。")
    h = Harvester()
    added = 0
    with _quiet_native_stderr():
        for c in ctis:
            try:
                h.add_file(c)
                added += 1
            except Exception:
                continue
    if added == 0:
        raise CameraError("GenTL Producer 加载失败")
    with _quiet_native_stderr():
        h.update()
    return h


def _sym(value: Any) -> str:
    s = getattr(value, "symbolic", None)
    if s is not None:
        return str(s)
    return str(value).split(".")[-1]


def enumerate_sources() -> List[CameraSource]:
    Harvester = _import_harvester()
    h = _load_harvester(Harvester)
    out: List[CameraSource] = []
    try:
        seen = set()
        for idx, dev in enumerate(h.device_info_list):
            vendor = str(getattr(dev, "vendor", "") or "").strip()
            model = str(getattr(dev, "model", "") or "").strip()
            serial = str(getattr(dev, "serial_number", "") or "").strip()
            key = (vendor.lower(), model.lower(), serial)
            if key in seen:
                continue
            seen.add(key)
            label = (" ".join(x for x in (vendor, model) if x) or "GenTL Camera")
            if serial:
                label += f"  ·  {serial}"
            out.append(CameraSource(
                backend="gentl", device_id=serial or f"idx{idx}", label=label,
                vendor=vendor or "GenTL", model=model or "Camera", serial=serial,
                detail="GenTL / GenICam (harvesters)", kind="camera",
                extra={"index": idx},
            ))
    finally:
        try:
            with _quiet_native_stderr():
                h.reset()
        except Exception:
            pass
    return out


def _gentl_gray(data: Any, w: int, h: int, fmt: str) -> np.ndarray:
    fmt_l = str(fmt).lower()
    total = w * h
    arr = np.asarray(data)
    if fmt_l.startswith("mono") and not fmt_l.startswith("mono8") and arr.size:
        raw = arr.tobytes()
        if len(raw) >= total * 2:
            u16 = np.frombuffer(raw, dtype="<u2", count=total).reshape(h, w)
            shift = 2 if "10" in fmt_l else (4 if "12" in fmt_l else (6 if "14" in fmt_l else 8))
            return np.clip(u16 >> shift, 0, 255).astype(np.uint8)
    return to_gray_uint8(data, w, h, fmt)


class GenTLBackend(BaseBackend):
    key = "gentl"
    label = "通用 GenTL / GenICam"

    def __init__(self) -> None:
        super().__init__()
        self._h = None
        self._ia = None
        self._frame_id = 0

    # -- lifecycle --------------------------------------------------------- #
    def open(self, source: CameraSource) -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
        Harvester = _import_harvester()
        try:
            h = _load_harvester(Harvester)
        except Exception as e:
            raise CameraError(friendly_error(e)) from e
        self._h = h
        dev = None
        try:
            for d in h.device_info_list:
                if source.serial and str(getattr(d, "serial_number", "")) == source.serial:
                    dev = d
                    break
            if dev is None:
                idx = int(source.extra.get("index", -1))
                if 0 <= idx < len(h.device_info_list):
                    dev = h.device_info_list[idx]
            if dev is None:
                raise CameraError("GenTL 设备已离线，请重新扫描设备。")
            with _quiet_native_stderr():
                self._ia = h.create(dev)
            nm = self._ia.remote_device.node_map
            for name, val in (("TriggerMode", "Off"), ("AcquisitionMode", "Continuous")):
                try:
                    if hasattr(nm, name):
                        setattr(nm, name, val)
                except Exception:
                    pass
            # Prefer 8-bit gray output; keeps the pipeline fast and unambiguous.
            try:
                pf = nm.PixelFormat
                symbols = [str(getattr(e, "symbolic", e)) for e in pf.entries]
                if "Mono8" in symbols and _sym(pf.value) != "Mono8":
                    pf.value = "Mono8"
            except Exception:
                pass
            self.info = make_info(
                source,
                vendor=str(getattr(nm, "DeviceVendorName").value) if hasattr(nm, "DeviceVendorName") else source.vendor,
                model=str(getattr(nm, "DeviceModelName").value) if hasattr(nm, "DeviceModelName") else source.model,
                serial=str(getattr(nm, "DeviceSerialNumber").value) if hasattr(nm, "DeviceSerialNumber") else source.serial,
            )
        except Exception as e:
            self.close()
            raise CameraError(friendly_error(e)) from e
        return self.info, self.read_state(), self.read_caps()

    def close(self) -> None:
        ia, self._ia = self._ia, None
        h, self._h = self._h, None
        if ia is not None:
            try:
                if self.streaming:
                    ia.stop()
            except Exception:
                pass
            try:
                ia.destroy()
            except Exception:
                pass
        if h is not None:
            try:
                with _quiet_native_stderr():
                    h.reset()
            except Exception:
                pass
        self.streaming = False

    def stream_on(self) -> None:
        if self._ia is None:
            raise CameraError("相机未打开")
        if not self.streaming:
            self._ia.start()
            self.streaming = True

    def stream_off(self) -> None:
        if self._ia is not None and self.streaming:
            try:
                self._ia.stop()
            finally:
                self.streaming = False

    def get_frame(self, timeout_ms: int = 100):
        if self._ia is None or not self.streaming:
            return None
        try:
            with self._ia.fetch(timeout=max(0.05, timeout_ms / 1000.0)) as buffer:
                comps = buffer.payload.components
                if not comps:
                    return None
                comp = comps[0]
                w, h = int(comp.width), int(comp.height)
                fmt = str(getattr(comp, "data_format", "") or "")
                data = np.array(comp.data, copy=True)
                gray = _gentl_gray(data, w, h, fmt)
                self._frame_id += 1
                return gray, self._frame_id, time.time_ns(), w, h
        except Exception as e:
            name = type(e).__name__.lower()
            if "timeout" in name or "empty" in name or "acquire" in name and "not" in str(e).lower():
                return None
            raise CameraError(friendly_error(e)) from e

    # -- parameters -------------------------------------------------------- #
    def _nm(self):
        if self._ia is None:
            raise CameraError("相机未打开")
        return self._ia.remote_device.node_map

    def _num_range(self, nm, name: str, is_int: bool):
        try:
            node = getattr(nm, name)
        except Exception:
            return None
        try:
            lo = node.min
            hi = node.max
            try:
                inc = node.inc
            except Exception:
                inc = 0
            conv = int if is_int else float
            return [conv(lo), conv(hi), conv(inc)]
        except Exception:
            return None

    def read_state(self) -> Dict[str, Any]:
        state: Dict[str, Any] = {}
        try:
            nm = self._nm()
        except Exception:
            return state
        for name, conv in (("ExposureTime", float), ("Gain", float), ("AcquisitionFrameRate", float),
                           ("Width", int), ("Height", int), ("OffsetX", int), ("OffsetY", int),
                           ("DeviceLinkThroughputLimit", int), ("PayloadSize", int)):
            try:
                state[name] = conv(getattr(nm, name).value)
            except Exception:
                pass
        try:
            state["PixelFormat_str"] = _sym(nm.PixelFormat.value)
        except Exception:
            pass
        try:
            if hasattr(nm, "AcquisitionFrameRateMode"):
                state["AcquisitionFrameRateMode"] = 1 if _sym(nm.AcquisitionFrameRateMode.value) == "On" else 0
            elif hasattr(nm, "AcquisitionFrameRateEnable"):
                state["AcquisitionFrameRateMode"] = 1 if bool(nm.AcquisitionFrameRateEnable.value) else 0
        except Exception:
            pass
        try:
            state["TriggerMode"] = 0 if _sym(nm.TriggerMode.value) == "Off" else 1
        except Exception:
            pass
        return state

    def read_caps(self) -> Dict[str, Any]:
        caps: Dict[str, Any] = {}
        try:
            nm = self._nm()
        except Exception:
            return caps
        caps["exposure_us"] = self._num_range(nm, "ExposureTime", False)
        caps["gain_db"] = self._num_range(nm, "Gain", False)
        caps["width"] = self._num_range(nm, "Width", True)
        caps["height"] = self._num_range(nm, "Height", True)
        caps["fps"] = self._num_range(nm, "AcquisitionFrameRate", False)
        caps["throughput"] = self._num_range(nm, "DeviceLinkThroughputLimit", True)
        try:
            if hasattr(nm, "AcquisitionFrameRateMode") or hasattr(nm, "AcquisitionFrameRateEnable"):
                caps["fps_mode"] = True
        except Exception:
            pass
        return caps

    def set_params(self, params: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        nm = self._nm()
        errors: List[str] = []
        allowed = ("ExposureTime", "Gain", "AcquisitionFrameRate", "AcquisitionFrameRateMode",
                   "DeviceLinkThroughputLimit", "TriggerMode")
        for name, value in params.items():
            if name not in allowed:
                errors.append(f"不支持的参数 {name}")
                continue
            try:
                if name == "ExposureTime":
                    for auto in ("ExposureAuto",):
                        if hasattr(nm, auto):
                            try:
                                setattr(nm, auto, "Off")
                            except Exception:
                                pass
                    nm.ExposureTime.value = float(value)
                elif name == "Gain":
                    if hasattr(nm, "GainAuto"):
                        try:
                            nm.GainAuto.value = "Off"
                        except Exception:
                            pass
                    nm.Gain.value = float(value)
                elif name == "AcquisitionFrameRate":
                    nm.AcquisitionFrameRate.value = float(value)
                elif name == "AcquisitionFrameRateMode":
                    on = bool(int(value))
                    if hasattr(nm, "AcquisitionFrameRateMode"):
                        nm.AcquisitionFrameRateMode.value = "On" if on else "Off"
                    elif hasattr(nm, "AcquisitionFrameRateEnable"):
                        nm.AcquisitionFrameRateEnable.value = on
                    else:
                        raise CameraError("相机不支持帧率模式控制")
                elif name == "DeviceLinkThroughputLimit":
                    if hasattr(nm, "DeviceLinkThroughputLimitMode"):
                        try:
                            nm.DeviceLinkThroughputLimitMode.value = "On"
                        except Exception:
                            pass
                    nm.DeviceLinkThroughputLimit.value = int(round(float(value)))
                elif name == "TriggerMode":
                    nm.TriggerMode.value = "Off" if int(value) == 0 else "On"
            except Exception as e:
                errors.append(f"{name}: {friendly_error(e)}")
        return self.read_state(), errors

    def set_roi(self, width: int, height: int) -> Dict[str, Any]:
        nm = self._nm()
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
                if hasattr(nm, key):
                    setattr(nm, key, int(val))
        finally:
            if was:
                time.sleep(0.05)
                self.stream_on()
        return self.read_state()
