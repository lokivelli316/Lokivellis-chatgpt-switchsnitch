#!/data/data/com.termux/files/usr/bin/bash
set -eu
pkg install -y python termux-api android-tools
mkdir -p "$HOME/.switchsnitch" "$PREFIX/bin"
chmod 700 "$HOME/.switchsnitch"
chmod +x termux/decision.sh termux/token.sh termux/install.sh termux/bridge.py termux/gates.py termux/adb-pair-gui.sh termux/adb_pair_gui.py
cat > "$PREFIX/bin/snitch" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
set -eu
cd "$HOME/Lokivellis-chatgpt-switchsnitch"
exec python termux/bridge.py
EOF
cat > "$PREFIX/bin/snitch-token" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
set -eu
cd "$HOME/Lokivellis-chatgpt-switchsnitch"
exec bash termux/token.sh
EOF
cat > "$PREFIX/bin/snitch-gates" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
set -eu
cd "$HOME/Lokivellis-chatgpt-switchsnitch"
exec python termux/gates.py
EOF
cat > "$PREFIX/bin/adb-pair-gui" <<EOF
#!/data/data/com.termux/files/usr/bin/bash
set -eu
cd "$HOME/Lokivellis-chatgpt-switchsnitch"
exec bash termux/adb-pair-gui.sh
EOF
chmod +x "$PREFIX/bin/snitch" "$PREFIX/bin/snitch-token" "$PREFIX/bin/snitch-gates" "$PREFIX/bin/adb-pair-gui"
echo "SwitchSnitch installed. Start: snitch"
echo "Manual extension provisioning: snitch-token"
echo "Gate evidence probe: snitch-gates"
echo "ADB pairing GUI: adb-pair-gui"
