# -*- coding: utf-8 -*-
"""PIN gate: salted scrypt verifier + persistent progressive throttle.

Security model
--------------
* The plain-text PIN file is only read by ``tools/set_pin.py`` (or explicitly
  via :func:`import_pin_file`).  The application itself verifies against a
  salted scrypt hash stored in ``config/security.json``; the PIN is never
  written to logs, source code or session files.
* Failed attempts are persisted in ``config/lock_state.json`` so restarting
  the application does not reset the throttle.
* This is an application-level access gate for a lab workstation, not a
  replacement for OS disk encryption / Windows account security.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .paths import CONFIG_DIR, LOCK_STATE_FILE, PIN_SOURCE_FILE, SECURITY_FILE

SCRYPT_N = 2 ** 15          # 32768
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_MAXMEM = 128 * 1024 * 1024
SALT_BYTES = 16
FREE_ATTEMPTS = 1           # first wrong PIN has no forced delay
PIN_RE = re.compile(r"^\d{4,12}$")

# Forced wait after the n-th consecutive failure (seconds).
THROTTLE_SECONDS = {2: 5, 3: 15, 4: 30, 5: 60, 6: 120, 7: 300}
MAX_THROTTLE = 300


class PinConfigError(RuntimeError):
    pass


def normalize_pin(raw: str) -> str:
    """Trim BOM/whitespace/CR/LF around the PIN, keep inner characters."""
    return raw.replace("\ufeff", "").strip()


def validate_pin(pin: str) -> bool:
    return bool(PIN_RE.fullmatch(pin))


def read_pin_file(path: Path | str = PIN_SOURCE_FILE) -> str:
    p = Path(path)
    if not p.exists():
        raise PinConfigError(f"PIN 文件不存在：{p}")
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "gbk"):
        try:
            text = raw.decode(enc)
            break
        except Exception:
            continue
    else:
        raise PinConfigError("PIN 文件编码无法识别")
    pin = normalize_pin(text)
    if not validate_pin(pin):
        raise PinConfigError("PIN 格式无效：需要 4–12 位纯数字")
    return pin


def _derive(pin: str, salt: bytes, n: int, r: int, p: int, dklen: int) -> bytes:
    return hashlib.scrypt(pin.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=dklen, maxmem=SCRYPT_MAXMEM)


def hash_pin(pin: str) -> Dict[str, Any]:
    if not validate_pin(pin):
        raise PinConfigError("PIN 格式无效：需要 4–12 位纯数字")
    salt = secrets.token_bytes(SALT_BYTES)
    dk = _derive(pin, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, SCRYPT_DKLEN)
    return {
        "version": 1,
        "kdf": "scrypt",
        "n": SCRYPT_N,
        "r": SCRYPT_R,
        "p": SCRYPT_P,
        "salt": salt.hex(),
        "hash": dk.hex(),
        "pin_len": len(pin),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _check_record(rec: Dict[str, Any]) -> None:
    # Bound KDF parameters so a tampered file cannot cause unbounded memory/CPU use.
    if rec.get("kdf") != "scrypt" or rec.get("version") != 1:
        raise PinConfigError("security.json 格式不受支持")
    n, r, p, dklen = int(rec["n"]), int(rec["r"]), int(rec["p"]), len(bytes.fromhex(rec["hash"]))
    if n < 2 ** 12 or n > 2 ** 20 or n & (n - 1) or r < 1 or r > 32 or p < 1 or p > 16 or dklen != 32:
        raise PinConfigError("security.json 参数超出安全范围")
    if len(bytes.fromhex(rec["salt"])) < 8:
        raise PinConfigError("security.json 盐值无效")


def verify_record(pin: str, rec: Dict[str, Any]) -> bool:
    try:
        _check_record(rec)
    except Exception:
        return False
    if not validate_pin(pin):
        return False
    salt = bytes.fromhex(rec["salt"])
    expected = bytes.fromhex(rec["hash"])
    try:
        got = _derive(pin, salt, int(rec["n"]), int(rec["r"]), int(rec["p"]), len(expected))
    except Exception:
        return False
    return hmac.compare_digest(got, expected)


def save_security(rec: Dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SECURITY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    tmp.replace(SECURITY_FILE)


def load_security() -> Optional[Dict[str, Any]]:
    if not SECURITY_FILE.exists():
        return None
    try:
        rec = json.loads(SECURITY_FILE.read_text(encoding="utf-8"))
        _check_record(rec)
        return rec
    except Exception:
        return None


def import_pin_file(path: Path | str = PIN_SOURCE_FILE) -> Dict[str, Any]:
    """Read the plain-text PIN, store only its salted hash, reset throttle."""
    pin = read_pin_file(path)
    rec = hash_pin(pin)
    save_security(rec)
    reset_throttle()
    return rec


def set_new_pin(new_pin: str, old_pin: Optional[str] = None) -> Tuple[bool, str]:
    """Change the PIN. If a PIN already exists, old_pin must verify first."""
    new_pin = normalize_pin(new_pin)
    if not validate_pin(new_pin):
        return False, "新 PIN 需为 4–12 位纯数字"
    rec = load_security()
    if rec is not None:
        if old_pin is None:
            return False, "需要验证当前 PIN"
        remaining = lock_remaining()
        if remaining > 0:
            return False, f"尝试次数过多，请 {int(remaining) + 1} 秒后再试"
        if not verify_record(old_pin, rec):
            register_failure()
            return False, "当前 PIN 不正确"
    save_security(hash_pin(new_pin))
    reset_throttle()
    return True, "PIN 已更新（仅保存加盐哈希）"


def pin_length() -> int:
    rec = load_security()
    try:
        n = int(rec.get("pin_len", 0)) if rec else 0
    except Exception:
        n = 0
    return n if 4 <= n <= 12 else 4


# --------------------------------------------------------------------------- #
# Persistent progressive throttle
# --------------------------------------------------------------------------- #
def _load_state() -> Dict[str, Any]:
    try:
        if LOCK_STATE_FILE.exists():
            d = json.loads(LOCK_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return {"failures": int(d.get("failures", 0)), "locked_until": float(d.get("locked_until", 0.0))}
    except Exception:
        pass
    return {"failures": 0, "locked_until": 0.0}


def _save_state(state: Dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = LOCK_STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(LOCK_STATE_FILE)


def lock_remaining(now: Optional[float] = None) -> float:
    state = _load_state()
    return max(0.0, state["locked_until"] - (time.time() if now is None else now))


def failure_count() -> int:
    return _load_state()["failures"]


def register_failure() -> Tuple[int, float]:
    """Increment the persistent failure counter; return (failures, wait_seconds)."""
    state = _load_state()
    state["failures"] += 1
    delay = THROTTLE_SECONDS.get(state["failures"], MAX_THROTTLE if state["failures"] >= 7 else 0)
    if delay > 0:
        state["locked_until"] = time.time() + delay
    _save_state(state)
    return state["failures"], float(delay)


def reset_throttle() -> None:
    _save_state({"failures": 0, "locked_until": 0.0})


def verify_pin(pin: str, now: Optional[float] = None) -> Dict[str, Any]:
    """Attempt to unlock.

    Returns dict: ok(bool), failures(int), wait(float remaining lockout seconds),
                  maxed(bool) – no more attempts allowed during lockout.
    """
    rec = load_security()
    if rec is None:
        return {"ok": False, "failures": 0, "wait": 0.0, "error": "未配置 PIN，请先运行 tools/set_pin.py import"}
    state = _load_state()
    wait = max(0.0, state["locked_until"] - (time.time() if now is None else now))
    if wait > 0:
        return {"ok": False, "failures": state["failures"], "wait": wait, "error": "throttled"}
    pin = normalize_pin(pin)
    if verify_record(pin, rec):
        reset_throttle()
        return {"ok": True, "failures": 0, "wait": 0.0}
    failures, delay = register_failure()
    return {"ok": False, "failures": failures, "wait": delay, "error": "wrong"}
