#!/usr/bin/env python3
import json
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
START_PORT = 8877
MAX_PORT = 8896
MAX_BODY = 16384

HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>ADB Pairing Console</title>
<style>
:root{color-scheme:dark;--bg:#05090c;--panel:#0b1218;--line:#183242;--cyan:#00d9ff;--green:#39ff14;--orange:#ff9d00;--text:#f3f7fa;--muted:#9db0bc;--bad:#ff5b45}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;font-size:20px}
main{max-width:760px;margin:auto;padding:18px}h1{font-size:30px;margin:0 0 8px;color:var(--cyan)}.sub{color:var(--muted);margin-bottom:18px;line-height:1.35}
.card{background:var(--panel);border:1px solid var(--line);border-radius:18px;padding:18px;margin:14px 0}label{display:block;font-weight:800;margin:14px 0 8px}
input{width:100%;min-height:58px;border-radius:12px;border:2px solid #244a60;background:#020609;color:white;padding:10px 14px;font-size:23px}
.row{display:grid;grid-template-columns:1fr 1fr;gap:12px}button{width:100%;min-height:60px;border:0;border-radius:13px;font-size:21px;font-weight:900;margin-top:12px;padding:10px}
.primary{background:var(--green);color:#061006}.secondary{background:var(--cyan);color:#001317}.warn{background:var(--orange);color:#1a0d00}.ghost{background:#13232e;color:white;border:1px solid #29516a}
pre{white-space:pre-wrap;word-break:break-word;background:#020609;border:1px solid #193447;border-radius:12px;padding:14px;min-height:96px;font-size:17px;line-height:1.45}
.ok{color:var(--green)}.bad{color:var(--bad)}.small{font-size:16px;color:var(--muted)}
@media(max-width:520px){body{font-size:19px}.row{grid-template-columns:1fr}h1{font-size:27px}}
</style>
</head>
<body><main>
<h1>ADB Pairing Console</h1>
<div class="sub">Large-control local console for Android Wireless Debugging. Nothing leaves <b>127.0.0.1</b>.</div>

<div class="card">
<button id="openSettingsBtn" type="button" class="secondary">OPEN WIRELESS DEBUGGING SETTINGS</button>
<div class="small">Use “Pair device with pairing code” for the temporary pairing port. The main Wireless debugging page uses a different connection port.</div>
</div>

<div class="card">
<h2>1. Pair</h2>
<label>Host</label><input id="pairHost" value="127.0.0.1" autocomplete="off" inputmode="decimal">
<div class="row">
<div><label>Pairing port</label><input id="pairPort" placeholder="e.g. 37431" inputmode="numeric"></div>
<div><label>6-digit code</label><input id="pairCode" placeholder="123456" inputmode="numeric" maxlength="6"></div>
</div>
<button id="pairBtn" type="button" class="primary">PAIR DEVICE</button>
</div>

<div class="card">
<h2>2. Connect</h2>
<label>Host</label><input id="connectHost" value="127.0.0.1" autocomplete="off" inputmode="decimal">
<label>Debug connection port</label><input id="connectPort" placeholder="different port from main Wireless debugging page" inputmode="numeric">
<button id="connectBtn" type="button" class="primary">CONNECT</button>
<div class="row"><button id="refreshBtn" type="button" class="ghost">REFRESH DEVICES</button><button id="disconnectBtn" type="button" class="warn">DISCONNECT</button></div>
<button id="resetBtn" type="button" class="ghost">RESET ADB SERVER</button>
</div>

<div class="card"><h2>Last action</h2><pre id="actionOut">Ready.</pre></div>
<div class="card"><h2>Device status</h2><pre id="deviceOut">Checking ADB…</pre></div>
<script>
const $=id=>document.getElementById(id);
const actionOut=$('actionOut');
const deviceOut=$('deviceOut');
let busy=false;

function render(el,msg,ok=true){el.textContent=msg;el.className=ok?'ok':'bad'}
function setBusyButton(id,busyText,busyState){
  const b=$(id); if(!b) return;
  if(busyState){b.dataset.label=b.textContent;b.textContent=busyText;b.disabled=true;b.style.opacity='0.65'}
  else{b.textContent=b.dataset.label||b.textContent;b.disabled=false;b.style.opacity='1'}
}

async function request(path,data,target=actionOut){
  if(busy && path!='/api/status') return null;
  if(path!='/api/status') busy=true;
  render(target,'Working…',true);
  try{
    const r=await fetch(path,{
      method:'POST',
      headers:{'content-type':'application/json'},
      cache:'no-store',
      body:JSON.stringify(data||{})
    });
    const j=await r.json();
    render(target,(j.ok?'OK\n':'HOLD\n')+(j.output||j.error||''),!!j.ok);
    return j;
  }catch(e){
    render(target,'ERROR\n'+String(e),false);
    return null;
  }finally{
    if(path!='/api/status') busy=false;
  }
}

async function pair(){
  setBusyButton('pairBtn','PAIRING…',true);
  try{
    const j=await request('/api/pair',{
      host:$('pairHost').value.trim(),
      port:$('pairPort').value.trim(),
      code:$('pairCode').value.trim()
    });
    $('pairCode').value='';
    if(j?.ok) await refreshDevices();
  }finally{setBusyButton('pairBtn','PAIRING…',false)}
}
async function connectAdb(){
  const j=await request('/api/connect',{
    host:$('connectHost').value.trim(),
    port:$('connectPort').value.trim()
  });
  if(j?.ok) await refreshDevices();
}
async function disconnectAdb(){
  const j=await request('/api/disconnect',{
    host:$('connectHost').value.trim(),
    port:$('connectPort').value.trim()
  });
  if(j?.ok) await refreshDevices();
}
async function resetAdb(){
  const j=await request('/api/reset-adb',{});
  if(j?.ok) await refreshDevices();
}
function refreshDevices(){return request('/api/status',{},deviceOut)}

$('openSettingsBtn').addEventListener('click',()=>request('/api/open-settings',{}));
$('pairBtn').addEventListener('click',pair);
$('connectBtn').addEventListener('click',connectAdb);
$('refreshBtn').addEventListener('click',refreshDevices);
$('disconnectBtn').addEventListener('click',disconnectAdb);
$('resetBtn').addEventListener('click',resetAdb);
refreshDevices();
</script>
</main></body></html>"""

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
        self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; connect-src 'self'")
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
        if self.path == "/":
            self.headers_out(200, "text/html; charset=utf-8")
            self.wfile.write(HTML.encode())
        else:
            self.reply({"ok": False, "error": "not found"}, 404)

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
