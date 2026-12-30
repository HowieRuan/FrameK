# -*- coding: utf-8 -*-
"""Qt threads: background device scanning and frame acquisition.

Threading model
---------------
* ``CaptureWorker`` (QThread) exclusively owns the opened backend handle.
  The GUI talks to it through a thread-safe command queue and reads only the
  newest frame from a lock-protected slot (latest-frame delivery, so the UI
  never queues stale frames when the sensor runs at 100+ fps).
* Parameter updates, ROI changes and streaming start/stop are serialized in
  the worker thread; the GUI never touches SDK objects.
"""
from __future__ import annotations

import queue
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QThread, Signal

from . import create_backend, scan_sources
from .base import CameraError, CameraSource, FramePacket, friendly_error


class DeviceScanner(QThread):
    """Enumerates all camera backends without blocking the UI."""

    scanned = Signal(list, list)   # sources: List[CameraSource], status: List[dict]

    def __init__(self, skip: Tuple[str, ...] = (), parent=None) -> None:
        super().__init__(parent)
        self.skip = tuple(skip)

    def run(self) -> None:
        try:
            sources, status = scan_sources(self.skip)
        except Exception as e:  # defensive: scan_sources already catches per-backend errors
            sources, status = [], [{"key": "scan", "label": "设备扫描", "ok": False, "count": 0,
                                    "message": friendly_error(e), "elapsed": 0.0}]
        self.scanned.emit(sources, status)


class CaptureWorker(QThread):
    opened = Signal(dict)          # {"info", "state", "caps"}
    failed = Signal(str)           # open failed
    stream_failed = Signal(str)    # acquisition interrupted
    state_changed = Signal(dict)
    stats = Signal(dict)
    params_failed = Signal(str)

    def __init__(self, source: CameraSource, parent=None) -> None:
        super().__init__(parent)
        self.source = source
        self._cmds: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self._lock = threading.Lock()
        self._latest: Optional[FramePacket] = None
        self._seq = 0
        self._stop = False
        self._backend = None

    # -- GUI-thread API ---------------------------------------------------- #
    def enqueue(self, cmd: str, payload: Any = None) -> None:
        self._cmds.put((cmd, payload))

    def take_latest(self) -> Optional[FramePacket]:
        with self._lock:
            return self._latest

    def request_stop(self) -> None:
        self._stop = True
        self._cmds.put(("close", None))

    def _publish(self, pkt: Optional[FramePacket]) -> None:
        with self._lock:
            self._latest = pkt

    def _emit_stats(self, payload: Dict[str, Any]) -> None:
        self.stats.emit(payload)

    # -- thread main ------------------------------------------------------- #
    def run(self) -> None:
        backend = None
        try:
            backend = create_backend(self.source.backend)
            info, state, caps = backend.open(self.source)
        except Exception as e:
            self.failed.emit(friendly_error(e))
            try:
                if backend is not None:
                    backend.close()
            except Exception:
                pass
            return
        self._backend = backend
        self.opened.emit({"info": info, "state": state, "caps": caps})

        streaming = False
        want_stream = False
        want_stop = False
        frames_total = 0
        seq = 0
        win_frames = 0
        win_t0 = time.monotonic()
        last_emit = win_t0
        last_sdk_poll = 0.0
        sdk_stats: Dict[str, Any] = {}
        payload_size = int(state.get("PayloadSize") or 0)
        kind = self.source.kind
        simulated = bool(self.source.simulated)

        def zero_stats() -> Dict[str, Any]:
            return {"streaming": False, "mode": kind, "fps": 0.0, "received": frames_total,
                    "lost": int(sdk_stats.get("StreamLostFrameCount", 0)),
                    "incomplete": int(sdk_stats.get("StreamIncompleteFrameCount", 0)),
                    "delivered": 0, "throughput_mbps": 0.0, "device_fps": 0.0}

        try:
            while True:
                # ---- commands ------------------------------------------- #
                closing = False
                while True:
                    try:
                        cmd, payload = self._cmds.get_nowait()
                    except queue.Empty:
                        break
                    if cmd == "close":
                        closing = True
                        break
                    try:
                        if cmd == "start":
                            want_stop = False
                            want_stream = True
                        elif cmd == "stop":
                            want_stream = False
                            want_stop = True
                        elif cmd == "set":
                            st, errs = backend.set_params(dict(payload or {}))
                            if st:
                                if st.get("PayloadSize"):
                                    payload_size = int(st["PayloadSize"])
                                self.state_changed.emit(st)
                            if errs:
                                self.params_failed.emit("；".join(errs))
                        elif cmd == "set_roi":
                            st = backend.set_roi(int(payload["width"]), int(payload["height"]))
                            if st:
                                if st.get("PayloadSize"):
                                    payload_size = int(st["PayloadSize"])
                                self.state_changed.emit(st)
                    except Exception as e:
                        self.params_failed.emit(friendly_error(e))
                if closing or self._stop:
                    break

                # ---- stream start --------------------------------------- #
                if not streaming and want_stream and not want_stop:
                    try:
                        backend.stream_on()
                        streaming = True
                        want_stream = False
                        frames_total = 0
                        win_frames = 0
                        win_t0 = time.monotonic()
                        last_emit = win_t0
                        sdk_stats = {}
                    except Exception as e:
                        want_stream = False
                        self.stream_failed.emit(f"启动取流失败：{friendly_error(e)}")

                # ---- stream stop ---------------------------------------- #
                if streaming and want_stop:
                    try:
                        backend.stream_off()
                    except Exception:
                        pass
                    streaming = False
                    want_stop = False
                    self._publish(None)
                    self._emit_stats(zero_stats())

                if streaming:
                    # ---- fetch one frame -------------------------------- #
                    frame = None
                    try:
                        frame = backend.get_frame(60)
                    except Exception as e:
                        self.stream_failed.emit(f"取流中断：{friendly_error(e)}")
                        try:
                            backend.stream_off()
                        except Exception:
                            pass
                        streaming = False
                        want_stream = False
                        want_stop = False
                        self._publish(None)
                        self._emit_stats(zero_stats())
                        continue
                    now = time.monotonic()
                    if frame is not None:
                        gray, fid, ts, w, h = frame
                        frames_total += 1
                        win_frames += 1
                        seq += 1
                        self._publish(FramePacket(seq, int(fid), int(ts), time.time(), now, gray,
                                                  simulated=simulated, kind=kind))
                    if now - last_emit >= 0.25:
                        dt = max(1e-3, now - win_t0)
                        fps = win_frames / dt if (frames_total > 0 and dt > 0.03) else 0.0
                        if now - last_sdk_poll >= 0.5:
                            try:
                                sdk_stats = backend.read_stats() or {}
                            except Exception:
                                sdk_stats = {}
                            last_sdk_poll = now
                        tput = float(sdk_stats.get("DeviceLinkCurrentThroughput", 0.0) or 0.0) / 1e6
                        if tput <= 0.0 and payload_size > 0:
                            tput = payload_size * fps / 1e6
                        dev_fps = float(sdk_stats.get("CurrentAcquisitionFrameRate", 0.0) or 0.0)
                        self._emit_stats({
                            "streaming": True, "mode": kind, "fps": round(float(fps), 2),
                            "received": frames_total,
                            "lost": int(sdk_stats.get("StreamLostFrameCount", 0)),
                            "incomplete": int(sdk_stats.get("StreamIncompleteFrameCount", 0)),
                            "delivered": int(sdk_stats.get("StreamDeliveredFrameCount", frames_total)),
                            "throughput_mbps": round(tput, 2),
                            "device_fps": round(dev_fps if dev_fps > 0 else fps, 2),
                        })
                        last_emit = now
                        win_t0 = now
                        win_frames = 0
                else:
                    time.sleep(0.004)
        finally:
            try:
                if backend.streaming:
                    backend.stream_off()
            except Exception:
                pass
            try:
                backend.close()
            except Exception:
                pass
            self._publish(None)
            self._emit_stats(zero_stats())
