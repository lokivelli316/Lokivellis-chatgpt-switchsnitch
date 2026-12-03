#!/data/data/com.termux/files/usr/bin/bash
set -eu
repo="$(cd "$(dirname "$0")/.." && pwd)"
command -v python >/dev/null || pkg install -y python
command -v adb >/dev/null || pkg install -y android-tools
exec python "$repo/termux/adb_pair_gui.py"
