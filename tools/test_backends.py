# -*- coding: utf-8 -*-
"""Dev smoke test for the multi-backend camera layer (not needed at runtime)."""
import sys, time, tempfile, os
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
from framek.cameras import scan_sources, backend_diagnostics
from framek.cameras.worker import CaptureWorker
from framek.cameras.base import CameraSource

app = QCoreApplication.instance() or QCoreApplication(sys.argv)


def run_worker(source, seconds=3.0, after_opened=None, mid_actions=None):
    w = CaptureWorker(source)
    res = {"opened": None, "failed": [], "stream_failed": [], "params_failed": [], "states": [], "stats": [], "latest": None}
    def on_opened(d):
        res["opened"] = d
        w.enqueue("start")
        if after_opened:
            after_opened(w, d)
    w.opened.connect(on_opened)
    w.failed.connect(lambda s: (res["failed"].append(s), app.quit()))
    w.stream_failed.connect(lambda s: res["stream_failed"].append(s))
    w.params_failed.connect(lambda s: res["params_failed"].append(s))
    w.state_changed.connect(lambda s: res["states"].append(s))
    w.stats.connect(lambda s: res["stats"].append(s))
    loop = QEventLoop()
    timers = []
    if mid_actions:
        for delay, fn in mid_actions:
            t = QTimer(); t.setSingleShot(True); t.timeout.connect(lambda fn=fn, w=w: fn(w, res)); t.start(int(delay * 1000)); timers.append(t)
    def finish():
        res["latest"] = w.take_latest()
        w.request_stop()
        w.wait(6000)
        res["finished"] = w.isFinished()
        loop.quit()
    t = QTimer(); t.setSingleShot(True); t.timeout.connect(finish); t.start(int(seconds * 1000))
    w.start()
    loop.exec()
    return res


if __name__ == "__main__":
    t0 = time.time()
    sources, status = scan_sources()
    print("SCAN %.1fs" % (time.time() - t0))
    for st in status:
        print("  backend", st["key"], "ok=", st["ok"], "count=", st["count"], "msg=", st["message"], "t=", st["elapsed"])
    for s in sources:
        print("  source", s.key, "|", s.label, "|", s.detail)
    print("DIAGNOSTICS:", [(d["key"], d["ok"], d["message"]) for d in backend_diagnostics()])

    # 1) demo
    demo = [s for s in sources if s.backend == "demo"][0]
    res = run_worker(demo, 2.5, mid_actions=[
        (0.6, lambda w, r: w.enqueue("set", {"ExposureTime": 4000.0, "Gain": 3.0, "AcquisitionFrameRateMode": 1, "AcquisitionFrameRate": 30.0})),
        (1.2, lambda w, r: w.enqueue("set_roi", {"width": 640, "height": 480})),
    ])
    print("DEMO failed:", res["failed"], res["stream_failed"], res["params_failed"], "states:", len(res["states"]), "last state:", {k: res["states"][-1].get(k) for k in ("Width", "Height", "ExposureTime", "Gain")} if res["states"] else None)
    print("  latest:", None if not res["latest"] else (res["latest"].seq, res["latest"].gray.shape, int(res["latest"].gray.min()), int(res["latest"].gray.max()), round(float(res["latest"].gray.mean()), 1)))
    print("  stats last streaming:", [s for s in res["stats"] if s.get("streaming")][-1:] )

    # 2) real Daheng via gxipy
    dg = [s for s in sources if s.backend == "daheng"]
    if dg:
        res = run_worker(dg[0], 3.0)
        op = res["opened"] or {}
        print("DAHENG failed:", res["failed"], res["stream_failed"], "opened:", op.get("info"), "state:", {k: op.get("state", {}).get(k) for k in ("Width", "Height", "ExposureTime", "Gain", "AcquisitionFrameRateMode")})
        print("  latest:", None if not res["latest"] else (res["latest"].seq, res["latest"].gray.shape, float(res["latest"].gray.mean())))
        sts = [s for s in res["stats"] if s.get("streaming")]
        print("  fps max:", max((s["fps"] for s in sts), default=0), "last:", sts[-1:] , "finished:", res["finished"])

    # 3) real Daheng via generic GenTL (harvesters) — skipped native dedupe, so open explicitly
    try:
        from framek.cameras import gentl as gentl_mod
        gsrc = [s for s in gentl_mod.enumerate_sources()]
        print("GENTL raw sources:", [s.label for s in gsrc])
        if gsrc:
            res = run_worker(gsrc[0], 3.5)
            op = res["opened"] or {}
            print("GENTL failed:", res["failed"], res["stream_failed"], "opened:", op.get("info"))
            print("  state:", {k: op.get("state", {}).get(k) for k in ("Width", "Height", "ExposureTime", "Gain", "AcquisitionFrameRateMode", "PixelFormat_str")})
            print("  caps:", op.get("caps"))
            print("  latest:", None if not res["latest"] else (res["latest"].seq, res["latest"].gray.shape, float(res["latest"].gray.mean())))
            sts = [s for s in res["stats"] if s.get("streaming")]
            print("  fps max:", max((s["fps"] for s in sts), default=0), "last:", sts[-1:], "finished:", res["finished"])
    except Exception as e:
        print("GENTL test error:", type(e).__name__, e)

    # 4) media file (still image + video)
    try:
        import cv2, numpy as np
        tmp = Path(tempfile.mkdtemp(prefix="sf_test_"))
        img = np.full((480, 640, 3), 220, np.uint8)
        cv2.rectangle(img, (220, 0), (420, 479), (30, 30, 30), -1)
        cv2.imwrite(str(tmp / "still.png"), img)
        from framek.cameras.opencv_backend import media_source
        ms = media_source(tmp / "still.png")
        res = run_worker(ms, 1.6)
        op = res["opened"] or {}
        print("FILE still failed:", res["failed"], "state:", op.get("state"), "latest:", None if not res["latest"] else res["latest"].gray.shape)
        vw = cv2.VideoWriter(str(tmp / "clip.avi"), cv2.VideoWriter_fourcc(*"MJPG"), 15.0, (320, 240))
        for i in range(20):
            fr = np.full((240, 320, 3), 200, np.uint8)
            cv2.rectangle(fr, (100 + i, 0), (220 + i, 239), (20, 20, 20), -1)
            vw.write(fr)
        vw.release()
        ms2 = media_source(tmp / "clip.avi")
        res = run_worker(ms2, 2.0)
        op = res["opened"] or {}
        sts = [s for s in res["stats"] if s.get("streaming")]
        print("FILE video failed:", res["failed"], "state:", op.get("state"), "latest:", None if not res["latest"] else res["latest"].gray.shape, "stats:", sts[-1:] )
    except Exception as e:
        import traceback; traceback.print_exc()
    print("DONE")
