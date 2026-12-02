"""Live bridge tests: the real bridge.py in a throwaway HOME, attacked over HTTP
and the decision socket (Duet review 2026-12-02).  Run: python3 tests/test_bridge_live.py
"""
import hashlib, hmac, http.client, json, os, socket, stat, subprocess, sys, tempfile, time, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class Bridge:
    def __enter__(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        fakebin = home / "bin"; fakebin.mkdir()
        # Stand-in for termux-notification so mismatches become DECISION_PENDING.
        (fakebin / "termux-notification").write_text("#!/bin/sh\nexit 0\n"); (fakebin / "termux-notification").chmod(0o755)
        self.env = {**os.environ, "HOME": str(home), "PATH": f"{fakebin}:{os.environ['PATH']}"}
        self.root = home / ".switchsnitch"
        self.p = subprocess.Popen([sys.executable, str(REPO / "termux/bridge.py")], env=self.env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            if (self.root / "port").exists() and (self.root / "decision.sock").exists():
                break
            time.sleep(0.05)
        time.sleep(0.2)
        self.port = int((self.root / "port").read_text())
        self.token = (self.root / "token").read_text().strip()
        return self

    def __exit__(self, *exc):
        self.p.terminate(); self.p.wait(); self.tmp.cleanup()

    def http(self, method, path, body=None, headers=None, auth=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"X-SwitchSnitch-Token": self.token} if auth else {}
        h.update(headers or {})
        c.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
        r = c.getresponse(); data = r.read(); c.close()
        return r.status, json.loads(data or b"null")

    def mismatch(self, surface="s1", chat="c1"):
        hdr = {"X-SwitchSnitch-Surface": surface, "X-SwitchSnitch-Chat": chat, "X-SwitchSnitch-Expected": "GPT-5.6 Sol"}
        st, out = self.http("POST", "/event", {"type": "MODEL_MISMATCH", "surface_id": surface, "chat_id": chat,
                                               "expected_at_event": "GPT-5.6 Sol", "selected_at_event": "GPT-4o"}, hdr)
        assert st == 200, out
        time.sleep(0.3)   # notification thread flips it to DECISION_PENDING
        return out["event"]["mismatch_id"]

    def decide(self, action, mid, timeout=10):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(timeout)
        s.connect(str(self.root / "decision.sock"))
        s.sendall(json.dumps({"action": action, "mismatch_id": mid}).encode())
        out = json.loads(s.recv(4096)); s.close(); return out

    def receipts(self):
        return [json.loads(l) for l in (self.root / "receipts.jsonl").read_text().splitlines() if l.strip()]


class LiveBridge(unittest.TestCase):
    def test_token_holder_cannot_fake_an_operator_accept(self):
        with Bridge() as b:
            mid = b.mismatch()
            st, out = b.http("POST", "/receipt", {"event_type": "ACCEPTED", "mismatch_id": mid})
            self.assertEqual(st, 409)
            self.assertFalse(any(r["event_type"] == "ACCEPTED" for r in b.receipts()))
            self.assertTrue(b.decide("ACCEPT", mid)["ok"])          # the real operator path
            st, _ = b.http("POST", "/receipt", {"event_type": "ACCEPTED", "mismatch_id": mid})
            self.assertEqual(st, 200)
            self.assertTrue(any(r["event_type"] == "ACCEPTED" for r in b.receipts()))

    def test_restore_outcome_needs_a_restore_decision(self):
        with Bridge() as b:
            mid = b.mismatch()
            self.assertTrue(b.decide("ACCEPT", mid)["ok"])
            st, _ = b.http("POST", "/receipt", {"event_type": "RESTORE_VERIFIED", "mismatch_id": mid})
            self.assertEqual(st, 409, "an ACCEPT decision cannot be reported as a restore")

    def test_unknown_event_types_refused(self):
        with Bridge() as b:
            for et in ("RUNTIME_STARTED", "TOKEN_ROTATED", "DECISION_ACCEPT"):
                self.assertEqual(b.http("POST", "/receipt", {"event_type": et})[0], 400, et)

    def test_caller_cannot_overwrite_integrity_fields(self):
        with Bridge() as b:
            b.http("POST", "/receipt", {"event_type": "EXTENSION_RECEIPT", "receipt_sequence": 999999,
                                        "spec_sha256": "forged", "token_fingerprint": "forged", "ts": "1999"})
            r = [x for x in b.receipts() if x["event_type"] == "EXTENSION_RECEIPT"][-1]
            self.assertNotEqual(r["receipt_sequence"], 999999)
            self.assertNotIn("forged", (r["spec_sha256"], r["token_fingerprint"]))
            self.assertNotEqual(r["ts"], "1999")

    def test_silent_socket_client_cannot_stall_decisions(self):
        with Bridge() as b:
            mid = b.mismatch()
            hog = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            hog.connect(str(b.root / "decision.sock"))   # connects, never speaks
            t = time.monotonic()
            out = b.decide("RESTORE", mid, timeout=15)
            self.assertTrue(out["ok"], out)
            self.assertLess(time.monotonic() - t, 10)
            hog.close()

    def test_decision_socket_owner_only_and_posture_receipted(self):
        with Bridge() as b:
            mode = stat.S_IMODE(os.stat(b.root / "decision.sock").st_mode)
            self.assertEqual(mode & 0o077, 0, oct(mode))
            mid = b.mismatch()
            b.decide("ACCEPT", mid)
            self.assertTrue(any(r["event_type"] == "DECISION_SOCKET_POSTURE" for r in b.receipts()))

    def test_hello_proves_token_without_the_caller_sending_it(self):
        with Bridge() as b:
            nonce = "abcdef0123456789abcdef"
            st, out = b.http("GET", f"/hello?nonce={nonce}", auth=False)
            self.assertEqual(st, 200)
            want = hmac.new(b.token.encode(), ("switchsnitch-hello:" + nonce).encode(), hashlib.sha256).hexdigest()
            self.assertEqual(out["proof"], want)
            self.assertNotIn(b.token, json.dumps(out))
            self.assertEqual(b.http("GET", "/health", auth=False)[0], 401)


class DecisionScript(unittest.TestCase):
    def test_clear_error_when_bridge_is_down(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home}
            p = subprocess.run(["bash", str(REPO / "termux/decision.sh"), "ACCEPT", "x"], env=env, capture_output=True, text=True)
            self.assertEqual(p.returncode, 3)
            self.assertIn("not running", p.stderr)
            self.assertNotIn("Traceback", p.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
