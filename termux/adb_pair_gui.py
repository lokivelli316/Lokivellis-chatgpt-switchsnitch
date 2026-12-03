#!/usr/bin/env python3
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
START_PORT = 8877
MAX_PORT = 8896
MAX_BODY = 16384

ROOT = Path(__file__).resolve().parent
STATIC = {
    "/": ("adb_pair_gui.html", "text/html; charset=utf-8"),
    "/adb_pair_gui.js": ("adb_pair_gui.js", "application/javascript; charset=utf-8"),
    "/adb_pair_gui.css": ("adb_pair_gui.css", "text/css; charset=utf-8"),
}

def valid_host(value):
    if value in ("127.0.0.1", "localhost"):
        return True
    return bool(re.fullmatch(r"[A-Za-z0-9.\-:]{1,253}", value or "")) and "/" not in value and "\\" not in value and " " not in value

def valid_port(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return False
    return 1 <= n <= 65535

def valid_code(value):
    return bool(re.fullmatch(r"\d{6}", value or ""))

def run(cmd, timeout=12):
    try:
        p = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, check=False)
        output = (p.stdout + ("\n" if p.stdout and p.stderr else "") + p.stderr).strip()
        return p.returncode == 0, output or f"exit={p.returncode}"
    except subprocess.TimeoutExpired:
        return False, "Command timed out."
    except FileNotFoundError:
        return False, f"Missing command: {cmd[0]}"

def open_wireless_settings():
    for cmd in (
        ["/system/bin/am", "start", "-a", "android.settings.WIRELESS_DEBUGGING_SETTINGS"],
        ["/system/bin/am", "start", "-a", "android.settings.APPLICATION_DEVELOPMENT_SETTINGS"],
    ):
        ok, out = run(cmd, timeout=5)
        if ok:
            return True, out
    return False, out

class Handler(BaseHTTPRequestHandler):
    def headers_out(self, code=200, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'")
        self.end_headers()

    def reply(self, obj, code=200):
        self.headers_out(code)
        self.wfile.write(json.dumps(obj).encode())

    def body(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Bad Content-Length")
        if n < 0 or n > MAX_BODY:
            raise ValueError("Request too large")
        obj = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(obj, dict):
            raise ValueError("JSON object required")
        return obj

    def do_GET(self):
        asset = STATIC.get(self.path)
        if not asset:
            return self.reply({"ok": False, "error": "not found"}, 404)
        name, ctype = asset
        path = ROOT / name
        if not path.is_file():
            return self.reply({"ok": False, "error": f"missing static asset: {name}"}, 500)
        self.headers_out(200, ctype)
        self.wfile.write(path.read_bytes())

    def do_POST(self):
        try:
            d = self.body()
        except Exception as e:
            return self.reply({"ok": False, "error": str(e)}, 400)

        if self.path == "/api/status":
            if not shutil.which("adb"):
                return self.reply({"ok": False, "error": "adb is not installed. Run: pkg install android-tools"})
            ok1, ver = run(["adb", "version"], timeout=5)
            ok2, devices = run(["adb", "devices", "-l"], timeout=5)
            return self.reply({"ok": ok1 and ok2, "output": f"{ver}\n\n{devices}"})

        if self.path == "/api/open-settings":
            ok, out = open_wireless_settings()
            return self.reply({"ok": ok, "output": out}, 200 if ok else 500)

        if self.path == "/api/pair":
            host, port, code = str(d.get("host", "")), str(d.get("port", "")), str(d.get("code", ""))
            if not valid_host(host) or not valid_port(port) or not valid_code(code):
                return self.reply({"ok": False, "error": "Enter a valid host, pairing port, and 6-digit code."}, 400)
            if not shutil.which("adb"):
                return self.reply({"ok": False, "error": "adb is not installed. Run: pkg install android-tools"}, 400)

            endpoint = f"{host}:{int(port)}"
            attempts = []
            ok = False
            out = ""
            for attempt in range(1, 4):
                ok, out = run(["adb", "pair", endpoint, code], timeout=15)
                safe = out.replace(code, "******")
                attempts.append(f"Attempt {attempt}: {safe}")
                if ok:
                    break
                low = out.lower()
                if "protocol fault" not in low and "couldn't read status message" not in low:
                    break
                run(["adb", "kill-server"], timeout=5)
                run(["adb", "start-server"], timeout=8)
            joined = "\n\n".join(attempts)
            if not ok and ("protocol fault" in out.lower() or "couldn't read status message" in out.lower()):
                joined += "\n\nPAIRING HOLD: Android/Termux ADB protocol fault persisted after automatic server resets. Reopen 'Pair device with pairing code' to get a fresh code + pairing port, then retry."
            return self.reply({"ok": ok, "output": joined}, 200 if ok else 409)

        if self.path == "/api/connect":
            host, port = str(d.get("host", "")), str(d.get("port", ""))
            if not valid_host(host) or not valid_port(port):
                return self.reply({"ok": False, "error": "Enter a valid host and debug connection port."}, 400)
            if not shutil.which("adb"):
                return self.reply({"ok": False, "error": "adb is not installed. Run: pkg install android-tools"}, 400)
            ok, out = run(["adb", "connect", f"{host}:{int(port)}"], timeout=12)
            return self.reply({"ok": ok, "output": out}, 200 if ok else 409)

        if self.path == "/api/disconnect":
            host, port = str(d.get("host", "")), str(d.get("port", ""))
            if not valid_host(host) or not valid_port(port):
                return self.reply({"ok": False, "error": "Enter the connected host and port."}, 400)
            ok, out = run(["adb", "disconnect", f"{host}:{int(port)}"], timeout=8)
            return self.reply({"ok": ok, "output": out}, 200 if ok else 409)

        if self.path == "/api/reset-adb":
            if not shutil.which("adb"):
                return self.reply({"ok": False, "error": "adb is not installed. Run: pkg install android-tools"}, 400)
            ok1, out1 = run(["adb", "kill-server"], timeout=5)
            ok2, out2 = run(["adb", "start-server"], timeout=8)
            out = "\n".join(x for x in (out1, out2) if x)
            return self.reply({"ok": ok2, "output": out or "ADB server restarted."}, 200 if ok2 else 500)

        return self.reply({"ok": False, "error": "not found"}, 404)

    def log_message(self, *_):
        pass

def bind():
    for port in range(START_PORT, MAX_PORT + 1):
        try:
            return ThreadingHTTPServer((HOST, port), Handler)
        except OSError:
            continue
    raise SystemExit(f"No free local port in {START_PORT}-{MAX_PORT}")

if __name__ == "__main__":
    server = bind()
    url = f"http://{HOST}:{server.server_port}/"
    print(f"ADB Pairing GUI listening on {url}", flush=True)
    opener = shutil.which("termux-open-url")
    if opener:
        threading.Timer(0.4, lambda: subprocess.run([opener, url], check=False)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
