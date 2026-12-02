#!/data/data/com.termux/files/usr/bin/bash
set -eu
ACTION="${1:?RESTORE or ACCEPT}"
MISMATCH_ID="${2:?opaque mismatch id}"
case "$ACTION" in RESTORE|ACCEPT) ;; *) echo "invalid action" >&2; exit 2;; esac
python - "$ACTION" "$MISMATCH_ID" <<'PY'
import json,socket,sys
from pathlib import Path
sock=Path.home()/".switchsnitch"/"decision.sock"
s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM); s.settimeout(10)
try:
    s.connect(str(sock))
except (FileNotFoundError, ConnectionRefusedError):
    print("SwitchSnitch bridge is not running, so the decision was NOT recorded. Start it with: snitch", file=sys.stderr); sys.exit(3)
except OSError as e:
    print(f"Could not reach the SwitchSnitch bridge ({e.strerror}); decision NOT recorded.", file=sys.stderr); sys.exit(3)
try:
    s.sendall(json.dumps({"action":sys.argv[1],"mismatch_id":sys.argv[2]},separators=(",",":")).encode())
    reply=s.recv(4096).decode().strip()
except OSError as e:
    print(f"Bridge stopped answering ({e}); decision NOT confirmed.", file=sys.stderr); sys.exit(4)
print(reply)
try: ok=json.loads(reply).get("ok") is True
except ValueError: ok=False
sys.exit(0 if ok else 1)
PY
