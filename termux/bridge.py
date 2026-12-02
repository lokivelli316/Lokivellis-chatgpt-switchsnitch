#!/usr/bin/env python3
import hashlib, hmac, json, os, secrets, socket, struct, subprocess, threading, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT=Path.home()/".switchsnitch"; ROOT.mkdir(mode=0o700,exist_ok=True)
TOKEN=ROOT/"token"; RECEIPTS=ROOT/"receipts.jsonl"; PORT_FILE=ROOT/"port"; SOCK=ROOT/"decision.sock"
DECISION_TIMEOUT_S=5
# What the extension may report. Decision outcomes also need the matching operator decision.
EXTENSION_EVENT_TYPES={"EXTENSION_RECEIPT","RESTORE_ATTEMPTED","RESTORE_VERIFIED","RESTORE_FAILED","ACCEPTED"}
DECISION_FOR_OUTCOME={"ACCEPTED":"ACCEPT","RESTORE_ATTEMPTED":"RESTORE","RESTORE_VERIFIED":"RESTORE","RESTORE_FAILED":"RESTORE"}
SPEC_VERSION="1.0.0"; EXPECTED_SPEC_SHA256="e073e35744fe8c3bfe3d790e1ddecdeb79ea75c27ba2a9d817a8d165808b2498"; SPEC_FILE=Path(__file__).resolve().parents[1]/"SWITCHSNITCH_SECURITY_STATE_MACHINE_SPEC_v1.0.0.md"
SCHEMA_VERSION=1; DECISION_TTL=120; SUPPRESSION_TTL=900
SERVICE="Lokivelli-SwitchSnitch"
lock=threading.RLock(); pending={}; suppressions={}; issued={}; receipt_seq=0; surfaces={}; auth_rejections={}; TERMINAL={"RESTORE_VERIFIED","RESTORE_FAILED","ACCEPTED","EXPIRED","SUPERSEDED"}
health={"notification":"UNKNOWN","security_posture":"SO_PEERCRED_UNVERIFIED","conformance":"UNKNOWN"}

def now(): return time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())
def spec_hash(): return hashlib.sha256(SPEC_FILE.read_bytes()).hexdigest() if SPEC_FILE.exists() else "MISSING"
SPEC_SHA256=spec_hash(); SPEC_CONFORMANT=(SPEC_SHA256==EXPECTED_SPEC_SHA256)

def token_value():
    if not TOKEN.exists():
        TOKEN.write_text(secrets.token_urlsafe(32)); os.chmod(TOKEN,0o600)
    return TOKEN.read_text().strip()
def token_fp(): return hashlib.sha256(token_value().encode()).hexdigest()[:16]

def recover_sequence():
    global receipt_seq
    if not RECEIPTS.exists(): return
    raw=RECEIPTS.read_bytes()
    lines=raw.splitlines()
    good=0; truncated=False
    for line in lines:
        try: good=max(good,int(json.loads(line).get("receipt_sequence",0)))
        except Exception: truncated=True
    receipt_seq=good
    if truncated: receipt("RECEIPT_RECOVERED",{"reason":"TRUNCATED_OR_MALFORMED_TAIL"},fsync=True)

def receipt(event_type,data=None,fsync=False):
    global receipt_seq
    with lock:
        receipt_seq+=1
        # Caller data first, integrity fields last: nothing a caller sends can
        # overwrite the sequence, spec hash, timestamp or token fingerprint.
        r=dict(data or {})
        r.update({"schema_version":SCHEMA_VERSION,"spec_version":SPEC_VERSION,"spec_sha256":SPEC_SHA256,
           "receipt_sequence":receipt_seq,"event_type":event_type,"ts":now(),"token_fingerprint":token_fp()})
        with RECEIPTS.open("a") as f:
            f.write(json.dumps(r,separators=(",",":"))+"\n"); f.flush()
            if fsync: os.fsync(f.fileno())
        return r

def auth_ok(h):
    supplied=h.headers.get("X-SwitchSnitch-Token","")
    ok=secrets.compare_digest(supplied,token_value())
    if not ok:
        with lock:
            key=h.client_address[0]; t=time.monotonic(); last,count=auth_rejections.get(key,(0,0))
            if t-last>=10:
                receipt("AUTH_REJECTED",{"count":count+1}); auth_rejections[key]=(t,0)
            else: auth_rejections[key]=(last,count+1)
    return ok

def hotkey_signal(action,**extras):
    cmd=["/system/bin/am","broadcast","-a",f"com.lokivelli.hotkeyprompter.{action}","-p","com.lokivelli.hotkeyprompter"]
    for k,v in extras.items(): cmd += ["--es",k,str(v)]
    try:return subprocess.run(cmd,check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0
    except FileNotFoundError:return False

def notification_id(surface): return "switchsnitch-"+hashlib.sha256(surface.encode()).hexdigest()[:12]

def notify(e):
    mid=e["mismatch_id"]; surface=e["surface_id"]
    cmd=["termux-notification","--id",notification_id(surface),"--priority","max","--title","⚠ CHATGPT MODEL SWITCH",
         "--content",f"Expected {e['expected_at_event']} — detected {e['selected_at_event']}",
         "--button1","YES — SWITCH BACK","--button1-action",f"bash {Path(__file__).with_name('decision.sh')} RESTORE {mid}",
         "--button2","NO — ACCEPT","--button2-action",f"bash {Path(__file__).with_name('decision.sh')} ACCEPT {mid}"]
    try:
        p=subprocess.run(cmd,check=False,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        delivered=p.returncode==0
    except FileNotFoundError: delivered=False
    with lock:
        cur=pending.get(surface)
        if cur and cur["mismatch_id"]==mid:
            if delivered:
                cur["state"]="DECISION_PENDING"; cur["actionable"]=True
                health["notification"]="COMMAND_ACCEPTED_DEVICE_VISIBILITY_UNVERIFIED"; receipt("NOTIFICATION_DELIVERED",{"mismatch_id":mid,"surface_id":surface})
                hotkey_signal("SWITCHSNITCH_ALERT",mismatch_id=mid)
            else:
                cur["state"]="NOTIFICATION_FAILED"; cur["actionable"]=False
                health["notification"]="FAILED"; receipt("NOTIFICATION_FAILED",{"mismatch_id":mid,"surface_id":surface},fsync=True)
                hotkey_signal("SWITCHSNITCH_DEGRADED",reason="NOTIFICATION_FAILED")

def create_mismatch(d):
    surface=d["surface_id"]; chat=d["chat_id"]; selected=d["selected_at_event"]
    sk=(surface,chat,selected)
    if suppressions.get(sk,0)>time.time(): receipt("SUPPRESSED",{"surface_id":surface,"chat_id":chat}); return None
    old=pending.get(surface)
    if old and old["state"] not in TERMINAL and old["state"]!="NOTIFICATION_FAILED" and old["expires_epoch"]>time.time() and (old["chat_id"],old["expected_at_event"],old["selected_at_event"])==(chat,d["expected_at_event"],selected): return old
    predecessor=d.get("predecessor_id")
    if old and old["state"] not in ("RESTORE_VERIFIED","ACCEPTED","EXPIRED","SUPERSEDED","RESTORE_FAILED"):
        old["state"]="SUPERSEDED"; receipt("MISMATCH_SUPERSEDED",{"mismatch_id":old["mismatch_id"],"surface_id":surface})
    mid=str(uuid.uuid4())
    e={"mismatch_id":mid,"surface_id":surface,"chat_id":chat,"expected_at_event":d["expected_at_event"],
       "selected_at_event":selected,"observed_at_event":d.get("observed_at_event","UNVERIFIED"),
       "created_epoch":time.time(),"expires_epoch":time.time()+DECISION_TTL,"state":"DETECTED","actionable":False,
       "predecessor_id":predecessor}
    pending[surface]=e
    receipt("MISMATCH_DETECTED",{k:v for k,v in e.items() if k not in ("created_epoch","expires_epoch")})
    threading.Thread(target=notify,args=(e,),daemon=True).start()
    return e

def issue(surface,chat,current_expected):
    with lock:
        e=pending.get(surface)
        if not e:return {"action":"NOOP","reason":"NONE_PENDING"}
        if e["chat_id"]!=chat:return {"action":"NOOP","reason":"CHAT_CHANGED","mismatch_id":e["mismatch_id"]}
        if e["expected_at_event"]!=current_expected:return {"action":"NOOP","reason":"EXPECTED_CHANGED","mismatch_id":e["mismatch_id"]}
        if time.time()>e["expires_epoch"]:
            e["state"]="EXPIRED"; receipt("DECISION_EXPIRED",{"mismatch_id":e["mismatch_id"]},fsync=True); return {"action":"NOOP","reason":"EXPIRED"}
        if e["state"]=="DECISION_ISSUED":return {"action":"NOOP","reason":"ALREADY_ISSUED","mismatch_id":e["mismatch_id"]}
        if e["state"] in TERMINAL or not e.get("actionable"):return {"action":"NOOP","reason":e["state"]}
        dec=issued.get(e["mismatch_id"])
        if not dec:return {"action":"NOOP","reason":"AWAITING_OPERATOR","mismatch_id":e["mismatch_id"]}
        e["state"]="DECISION_ISSUED"; receipt("DECISION_ISSUED",{"mismatch_id":e["mismatch_id"],"action":dec})
        return {"action":dec,"mismatch_id":e["mismatch_id"],"target":e["expected_at_event"],"chat_id":e["chat_id"],"surface_id":surface}

def operator_decision(action,mid):
    with lock:
        e=next((x for x in pending.values() if x["mismatch_id"]==mid),None)
        if not e:return {"ok":False,"reason":"UNKNOWN_ID"}
        if time.time()>e["expires_epoch"]:
            e["state"]="EXPIRED"; receipt("DECISION_EXPIRED",{"mismatch_id":mid},fsync=True); return {"ok":False,"reason":"EXPIRED"}
        if action not in ("RESTORE","ACCEPT"):return {"ok":False,"reason":"BAD_ACTION"}
        if e["state"]!="DECISION_PENDING" or mid in issued or not e.get("actionable"):return {"ok":False,"reason":e["state"]}
        issued[mid]=action; receipt("DECISION_"+action,{"mismatch_id":mid},fsync=True); return {"ok":True}

def socket_loop():
    try: SOCK.unlink()
    except FileNotFoundError: pass
    s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    old=os.umask(0o177)          # socket is owner-only from the moment it exists
    try: s.bind(str(SOCK))
    finally: os.umask(old)
    os.chmod(SOCK,0o600); s.listen(4)
    last_posture=None
    while True:
        c,_=s.accept()
        with c:
            c.settimeout(DECISION_TIMEOUT_S)   # a silent client can't stall later decisions
            posture="FILESYSTEM_PERMISSIONS_ONLY_WEAKER"
            try:
                raw=c.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize("3i"))
                _,uid,_=struct.unpack("3i",raw)
                if uid==os.getuid(): posture="SO_PEERCRED_VERIFIED_RUNTIME"
                else:
                    receipt("DECISION_PEER_REJECTED",{"reason":"PEER_UID"},fsync=True)
                    try: c.sendall(b'{"ok":false,"reason":"PEER_UID"}\n')
                    except OSError: pass
                    continue
            except OSError:
                # Spec item 20 / GATE-4: without SO_PEERCRED the documented fallback is
                # filesystem-permissions-only, and it must be receipted as weaker.
                pass
            health["security_posture"]=posture
            if posture!=last_posture:
                receipt("DECISION_SOCKET_POSTURE",{"security_posture":posture},fsync=True); last_posture=posture
            try:
                d=json.loads(c.recv(4096)); out=operator_decision(d["action"],d["mismatch_id"])
            except socket.timeout: receipt("DECISION_CLIENT_TIMEOUT",{}); continue
            except Exception: out={"ok":False,"reason":"BAD_REQUEST"}
            try: c.sendall((json.dumps(out)+"\n").encode())
            except OSError: pass

def read_json(h):
    n=int(h.headers.get("content-length","0"))
    if n<0 or n>65536: raise ValueError("BODY_SIZE")
    d=json.loads(h.rfile.read(n) or b"{}")
    if not isinstance(d,dict): raise ValueError("BODY_TYPE")
    return d

class H(BaseHTTPRequestHandler):
    def headers_out(self,code=200):
        self.send_response(code); self.send_header("Content-Type","application/json")
        self.send_header("Access-Control-Allow-Origin","https://chatgpt.com")
        self.send_header("Access-Control-Allow-Headers","content-type,x-switchsnitch-token,x-switchsnitch-surface,x-switchsnitch-chat,x-switchsnitch-expected")
        self.end_headers()
    def reply(self,obj,code=200): self.headers_out(code); self.wfile.write(json.dumps(obj).encode())
    def do_OPTIONS(self):
        self.send_response(204); self.send_header("Access-Control-Allow-Origin","https://chatgpt.com")
        self.send_header("Access-Control-Allow-Headers","content-type,x-switchsnitch-token,x-switchsnitch-surface,x-switchsnitch-chat,x-switchsnitch-expected")
        self.send_header("Access-Control-Allow-Methods","GET,POST,OPTIONS"); self.end_headers()
    def do_GET(self):
        if self.path.startswith("/hello?nonce="):
            # Identity check that needs no token from the caller: the bridge proves it
            # holds the token by signing the caller's nonce. Extensions send the token
            # only to a port that passes this check.
            nonce=self.path.split("=",1)[1][:128]
            if not nonce or not all(ch.isalnum() or ch in "-_" for ch in nonce): return self.reply({"ok":False},400)
            proof=hmac.new(token_value().encode(),("switchsnitch-hello:"+nonce).encode(),hashlib.sha256).hexdigest()
            return self.reply({"ok":True,"service":SERVICE,"proof":proof})
        if self.path=="/health":
            authorized=auth_ok(self)
            base={"ok":True,"service":SERVICE,"port":self.server.server_port,"authenticated":authorized,
                  "spec_version":SPEC_VERSION,"spec_sha256":SPEC_SHA256}
            if authorized:
                with lock: base.update(health); base["surfaces"]={k:{**v,"age_s":round(time.monotonic()-v["seen"],1)} for k,v in surfaces.items()}
            return self.reply(base,200 if authorized else 401)
        if not auth_ok(self): return self.reply({"ok":False,"reason":"AUTH_REJECTED"},401)
        if self.path=="/decision":
            surface=self.headers.get("X-SwitchSnitch-Surface","")
            chat=self.headers.get("X-SwitchSnitch-Chat","")
            expected=self.headers.get("X-SwitchSnitch-Expected","")
            return self.reply(issue(surface,chat,expected))
        return self.reply({},404)
    def do_POST(self):
        if not auth_ok(self): return self.reply({"ok":False,"reason":"AUTH_REJECTED"},401)
        try: d=read_json(self)
        except (ValueError,TypeError): return self.reply({"ok":False,"reason":"BAD_REQUEST"},400)
        if self.path=="/surface":
            sid=self.headers.get("X-SwitchSnitch-Surface","")
            if not sid or len(sid)>128:return self.reply({"ok":False,"reason":"BAD_SURFACE"},400)
            with lock:
                if len(surfaces)>=256 and sid not in surfaces: surfaces.pop(min(surfaces,key=lambda x:surfaces[x]["seen"]))
                old=surfaces.get(sid,{}); state=str(d.get("state","UNKNOWN"))[:80]; surfaces[sid]={"state":state,"seen":time.monotonic()}
                if old.get("state")!=state:receipt("SURFACE_HEALTH",{"surface_id":sid,"state":state})
            return self.reply({"ok":True})
        if self.path=="/rotate-token":
            active=[e for e in pending.values() if e.get("actionable") and e.get("state") not in ("RESTORE_VERIFIED","RESTORE_FAILED","ACCEPTED","EXPIRED","SUPERSEDED")]
            if active: receipt("ROTATION_BLOCKED_PENDING_EVENT",{"count":len(active)}); return self.reply({"ok":False,"reason":"PENDING_EVENT"},409)
            new=secrets.token_urlsafe(32); TOKEN.write_text(new); os.chmod(TOKEN,0o600)
            receipt("TOKEN_ROTATED",{"new_token_fingerprint":hashlib.sha256(new.encode()).hexdigest()[:16]},fsync=True)
            return self.reply({"ok":True,"token":new})
        if self.path=="/expire-pending":
            surface=d.get("surface_id","")
            targets=[pending.get(surface)] if surface else list(pending.values())
            count=0
            for e in targets:
                if e and e.get("state") not in ("RESTORE_VERIFIED","RESTORE_FAILED","ACCEPTED","EXPIRED","SUPERSEDED"):
                    e["state"]="EXPIRED"; e["actionable"]=False; count+=1
                    receipt("DECISION_EXPIRED",{"mismatch_id":e["mismatch_id"],"reason":"OPERATOR_EXPIRE_PENDING"},fsync=True)
            return self.reply({"ok":True,"expired":count})
        if self.path=="/event":
            if not SPEC_CONFORMANT:
                receipt("CONFORMANCE_FAILED",{"reason":"ACTION_BLOCKED_SPEC_HASH"},fsync=True); return self.reply({"ok":False,"reason":"SPEC_HASH_MISMATCH"},409)
            if d.get("type")=="OBSERVED_MODEL_UNVERIFIED":
                receipt("OBSERVED_MODEL_UNVERIFIED",d); return self.reply({"ok":True,"actionable":False})
            if d.get("type")!="MODEL_MISMATCH" or any(not isinstance(d.get(k),str) or not d[k] or len(d[k])>512 for k in ("surface_id","chat_id","expected_at_event","selected_at_event")) or d["surface_id"]!=self.headers.get("X-SwitchSnitch-Surface") or d["chat_id"]!=self.headers.get("X-SwitchSnitch-Chat") or d["expected_at_event"]!=self.headers.get("X-SwitchSnitch-Expected") or d["selected_at_event"]=="UNVERIFIED":return self.reply({"ok":False,"reason":"INVALID_EVENT"},400)
            with lock: return self.reply({"ok":True,"event":create_mismatch(d)})
        if self.path=="/receipt":
            et=d.pop("event_type","EXTENSION_RECEIPT")
            if et not in EXTENSION_EVENT_TYPES:
                receipt("RECEIPT_REJECTED",{"reason":"EVENT_TYPE_NOT_ALLOWED","claimed_event_type":str(et)[:64]})
                return self.reply({"ok":False,"reason":"EVENT_TYPE_NOT_ALLOWED"},400)
            mid=d.get("mismatch_id")
            # Outcomes are only believed when they follow the operator's own decision
            # (issued through the decision socket), never on a token holder's say-so.
            need=DECISION_FOR_OUTCOME.get(et)
            if need and not (mid in issued and (issued[mid]==need or (et=="RESTORE_FAILED" and d.get("reason")=="SURFACE_OR_CHAT_CHANGED"))):
                receipt("RECEIPT_REJECTED",{"reason":"NO_MATCHING_OPERATOR_DECISION","claimed_event_type":et,"mismatch_id":str(mid)[:64]},fsync=True)
                return self.reply({"ok":False,"reason":"NO_MATCHING_OPERATOR_DECISION"},409)
            receipt(et,d,fsync=et in ("RESTORE_VERIFIED","RESTORE_FAILED","ACCEPTED"))
            e=next((x for x in pending.values() if x["mismatch_id"]==mid),None)
            if e and et=="ACCEPTED":
                e["state"]="ACCEPTED"; suppressions[(e["surface_id"],e["chat_id"],e["selected_at_event"])]=time.time()+SUPPRESSION_TTL
                hotkey_signal("SWITCHSNITCH_RESOLVED",mismatch_id=mid)
            elif e and et=="RESTORE_VERIFIED":
                e["state"]="RESTORE_VERIFIED"; hotkey_signal("SWITCHSNITCH_RESOLVED",mismatch_id=mid)
            elif e and et=="RESTORE_FAILED": e["state"]="RESTORE_FAILED"
            return self.reply({"ok":True})
        return self.reply({},404)
    def log_message(self,*args): pass

def existing_bridge():
    if not PORT_FILE.exists(): return None
    try:
        port=int(PORT_FILE.read_text())
        with socket.create_connection(("127.0.0.1",port),timeout=.25) as s:
            s.sendall(b"GET /health HTTP/1.0\r\n\r\n"); data=s.recv(512)
            return port if SERVICE.encode() in data else None
    except Exception:return None

def bind_auto(start=8765,attempts=100):
    for p in range(start,start+attempts):
        try:return ThreadingHTTPServer(("127.0.0.1",p),H)
        except OSError as e:
            if getattr(e,"errno",None) not in (98,48,10048):raise
    raise OSError("No free SwitchSnitch port")

if __name__=="__main__":
    token_value()
    live=existing_bridge()
    if live: print(f"SwitchSnitch already running on http://127.0.0.1:{live}",flush=True); raise SystemExit(0)
    recover_sequence()
    health["conformance"]="CONFORMANT" if SPEC_CONFORMANT else "SPEC_HASH_MISMATCH"
    receipt("RUNTIME_STARTED",{"security_posture":health["security_posture"],"conformance":health["conformance"]},fsync=True)
    if not SPEC_CONFORMANT:
        receipt("CONFORMANCE_FAILED",{"expected_spec_sha256":EXPECTED_SPEC_SHA256,"actual_spec_sha256":SPEC_SHA256},fsync=True)
    threading.Thread(target=socket_loop,daemon=True).start()
    server=bind_auto(); PORT_FILE.write_text(str(server.server_port))
    print(f"SwitchSnitch listening on http://127.0.0.1:{server.server_port}",flush=True)
    print("Provision extension token with: snitch-token",flush=True)
    try:server.serve_forever()
    finally:
        try:
            if PORT_FILE.exists() and PORT_FILE.read_text().strip()==str(server.server_port):PORT_FILE.unlink()
            SOCK.unlink(missing_ok=True)
        except Exception:pass
