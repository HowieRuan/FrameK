# -*- coding: utf-8 -*-
"""Manage the application PIN.

Usage (run from the project root):
    python tools/set_pin.py import [--file D:\\DATA\\RHW\\PIN.txt]
    python tools/set_pin.py set
    python tools/set_pin.py verify
    python tools/set_pin.py status

The plain-text PIN is never printed or stored by this tool; only a salted
scrypt hash is written to config/security.json.
"""
from __future__ import annotations

import argparse
import getpass
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from framek import security  # noqa: E402
from framek.paths import LOCK_STATE_FILE, PIN_SOURCE_FILE, SECURITY_FILE  # noqa: E402


def cmd_import(args: argparse.Namespace) -> int:
    try:
        rec = security.import_pin_file(Path(args.file))
    except security.PinConfigError as e:
        print(f"[FAIL] {e}")
        return 2
    print(f"[OK] PIN 已从文件导入并仅保存加盐哈希：{SECURITY_FILE}")
    print(f"     PIN 长度 {rec['pin_len']} 位；scrypt N={rec['n']}, r={rec['r']}, p={rec['p']}")
    return 0


def cmd_set(_: argparse.Namespace) -> int:
    old = None
    if security.load_security() is not None:
        old = getpass.getpass("当前 PIN: ")
        res = security.verify_pin(old)
        if not res["ok"]:
            print("[FAIL] 当前 PIN 不正确或处于冷却期")
            return 2
    new1 = getpass.getpass("新 PIN（4–12 位数字）: ")
    new2 = getpass.getpass("再次输入新 PIN: ")
    if new1 != new2:
        print("[FAIL] 两次输入不一致")
        return 2
    ok, msg = security.set_new_pin(new1, old)
    print(("[OK] " if ok else "[FAIL] ") + msg)
    return 0 if ok else 2


def cmd_verify(_: argparse.Namespace) -> int:
    pin = getpass.getpass("PIN: ")
    res = security.verify_pin(pin)
    if res["ok"]:
        print("[OK] PIN 验证通过（失败计数已清零）")
        return 0
    if res.get("error") == "throttled":
        print(f"[LOCKED] 请 {res['wait']:.1f} 秒后再试")
    else:
        wait = res.get("wait", 0)
        extra = f"，需等待 {wait:.0f} 秒" if wait else ""
        print(f"[FAIL] PIN 不正确（连续失败 {res.get('failures', 0)} 次{extra}）")
    return 1


def cmd_status(_: argparse.Namespace) -> int:
    rec = security.load_security()
    print(f"hash config : {'OK' if rec else 'MISSING'}  ({SECURITY_FILE})")
    if rec:
        print(f"PIN length  : {rec.get('pin_len')} digits (hash only; plaintext not stored)")
        print(f"KDF         : scrypt N={rec['n']} r={rec['r']} p={rec['p']} updated {rec.get('updated_at')}")
    print(f"PIN source  : {PIN_SOURCE_FILE}  exists={PIN_SOURCE_FILE.exists()}")
    st = security._load_state()
    rem = security.lock_remaining()
    print(f"failures    : {st['failures']}  locked_until={time.strftime('%H:%M:%S', time.localtime(st['locked_until'])) if rem > 0 else '-'}  remaining={rem:.1f}s")
    return 0 if rec else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="FrameK PIN management")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("import", help="读取 PIN 文本文件并生成加盐哈希（不保存明文）")
    p.add_argument("--file", default=str(PIN_SOURCE_FILE))
    p.set_defaults(func=cmd_import)
    p = sub.add_parser("set", help="交互式修改 PIN")
    p.set_defaults(func=cmd_set)
    p = sub.add_parser("verify", help="交互式验证 PIN")
    p.set_defaults(func=cmd_verify)
    p = sub.add_parser("status", help="查看 PIN 配置与节流状态")
    p.set_defaults(func=cmd_status)
    args = ap.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
