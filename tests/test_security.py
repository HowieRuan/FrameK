# -*- coding: utf-8 -*-
"""Unit tests for PIN hashing, throttling and PIN-file import (isolated temp config)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from framek import security

PIN = "7391"


class TestSecurity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="framek_sec_")
        base = Path(self.tmp.name)
        self._orig = (security.CONFIG_DIR, security.SECURITY_FILE, security.LOCK_STATE_FILE)
        security.CONFIG_DIR = base
        security.SECURITY_FILE = base / "security.json"
        security.LOCK_STATE_FILE = base / "lock_state.json"

    def tearDown(self):
        security.CONFIG_DIR, security.SECURITY_FILE, security.LOCK_STATE_FILE = self._orig
        self.tmp.cleanup()

    def test_hash_roundtrip_and_no_plaintext(self):
        rec = security.import_pin_file(self._write_pin(PIN))
        raw = security.SECURITY_FILE.read_text(encoding="utf-8")
        self.assertNotIn(PIN, raw)
        self.assertNotIn("7391", json.dumps(rec))
        self.assertEqual(rec["pin_len"], 4)
        self.assertEqual(rec["kdf"], "scrypt")
        self.assertTrue(security.verify_record(PIN, rec))
        self.assertFalse(security.verify_record("7392", rec))
        self.assertFalse(security.verify_record("", rec))
        self.assertFalse(security.verify_record(PIN + "0", rec))
        # different salts -> different hashes for the same PIN
        other = security.hash_pin(PIN)
        self.assertNotEqual(other["hash"], rec["hash"])
        self.assertNotEqual(other["salt"], rec["salt"])

    def test_pin_file_formats_and_validation(self):
        rec = security.import_pin_file(self._write_pin(PIN + "\r\n", name="crlf.txt"))
        self.assertTrue(security.verify_record(PIN, rec))

        bom = self._write_pin("\ufeff" + PIN, name="bom.txt")
        self.assertEqual(security.read_pin_file(bom), PIN)

        for bad, name in (("12ab", "alpha.txt"), ("123", "short.txt"), ("1" * 13, "long.txt"),
                          ("", "empty.txt"), ("12 34", "space.txt")):
            with self.assertRaises(security.PinConfigError, msg=name):
                security.read_pin_file(self._write_pin(bad, name=name))
        with self.assertRaises(security.PinConfigError):
            security.read_pin_file(Path(self.tmp.name) / "missing.txt")

    def test_throttle_persists_and_resets_on_success(self):
        self.assertIsNone(security.load_security())
        security.import_pin_file(self._write_pin(PIN))
        r1 = security.verify_pin("0000")
        self.assertFalse(r1["ok"])
        self.assertEqual(r1["failures"], 1)
        self.assertEqual(r1["wait"], 0.0)       # first miss is free
        r2 = security.verify_pin("0000")
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["failures"], 2)
        self.assertGreaterEqual(r2["wait"], 4.0)
        # throttled: not even the correct PIN is checked while cooling down
        r3 = security.verify_pin(PIN)
        self.assertFalse(r3["ok"])
        self.assertEqual(r3["error"], "throttled")
        self.assertGreater(security.lock_remaining(), 0.0)
        # state persisted across "restart" (re-read from disk)
        state = json.loads(security.LOCK_STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(state["failures"], 2)
        # after the wait expires the right PIN succeeds and clears the counter
        ok = security.verify_pin(PIN, now=__import__("time").time() + 10.0)
        self.assertTrue(ok["ok"])
        self.assertEqual(security.failure_count(), 0)
        self.assertEqual(security.lock_remaining(), 0.0)

    def test_set_new_pin_requires_old(self):
        security.save_security(security.hash_pin(PIN))
        ok, msg = security.set_new_pin("2468", None)
        self.assertFalse(ok)
        ok, msg = security.set_new_pin("2468", "0000")
        self.assertFalse(ok)
        self.assertIn("不正确", msg)
        self.assertTrue(security.verify_record(PIN, security.load_security()))
        security.reset_throttle()
        ok, msg = security.set_new_pin("2468", PIN)
        self.assertTrue(ok, msg)
        rec = security.load_security()
        self.assertTrue(security.verify_record("2468", rec))
        self.assertFalse(security.verify_record(PIN, rec))
        self.assertEqual(rec["pin_len"], 4)
        # invalid new PINs are rejected before any write
        self.assertFalse(security.set_new_pin("12", "2468")[0])
        self.assertFalse(security.set_new_pin("abcd", "2468")[0])

    def test_tampered_security_file_is_rejected(self):
        security.save_security(security.hash_pin(PIN))
        rec = json.loads(security.SECURITY_FILE.read_text(encoding="utf-8"))
        rec["n"] = 2 ** 30
        security.SECURITY_FILE.write_text(json.dumps(rec), encoding="utf-8")
        self.assertIsNone(security.load_security())

    def _write_pin(self, text: str, name: str = "PIN.txt") -> Path:
        p = Path(self.tmp.name) / name
        p.write_bytes(text.encode("utf-8"))
        return p


if __name__ == "__main__":
    unittest.main(verbosity=2)
