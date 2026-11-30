#!/bin/bash
# piCEC - optional network fallback for Hisense VIDAA TVs (Mac side).
# If the Pi can't be reached, `picec on/off` controls the TV over the network
# instead. Run AFTER mac/install.sh, as yourself (not with sudo).
set -euo pipefail
cd "$(dirname "$0")"
if [ "$EUID" -eq 0 ]; then
  echo "Run this without sudo - it asks for your password when it needs it." >&2
  exit 1
fi

CONF=/usr/local/etc/picec.conf
LIB=/usr/local/lib/picec/vidaa
PY="$HOME/Library/Application Support/pipx/venvs/vidaa-control/bin/python"

[ -f "$CONF" ] || { echo "Run mac/install.sh first." >&2; exit 1; }

echo "==> Installing vidaa-control"
command -v pipx >/dev/null || brew install pipx
pipx list 2>/dev/null | grep -q "package vidaa-control" || pipx install vidaa-control

echo "==> Installing scripts"
sudo mkdir -p "$LIB"
sudo install -m 644 tv_common.py tv_on.py tv_off.py tv_pair.py tv_probe.py "$LIB/"

set_conf() {  # set_conf KEY VALUE  (VALUE written verbatim, so quote it yourself)
  sudo sh -c "grep -v '^$1=' '$CONF' > '$CONF.tmp' && mv '$CONF.tmp' '$CONF'"
  printf '%s=%s\n' "$1" "$2" | sudo tee -a "$CONF" >/dev/null
  sudo chmod 644 "$CONF"
}

if ! grep -q '^VIDAA_TV_IP=.' "$CONF"; then
  echo
  echo "Find these on the TV: Settings > Network > Network Information."
  ip=""; mac=""
  { read -rp "TV's IP address: " ip < /dev/tty; } 2>/dev/null || true
  { read -rp "TV's MAC address: " mac < /dev/tty; } 2>/dev/null || true
  if [ -z "$ip" ] || [ -z "$mac" ]; then
    echo "TV IP and MAC are needed - re-run in a terminal." >&2; exit 1
  fi
  set_conf VIDAA_TV_IP "\"$ip\""
  set_conf VIDAA_TV_MAC "\"$mac\""
  set_conf VIDAA_AUTH "\"MODERN\""
fi

set_conf FALLBACK_ON  "'\"$PY\" $LIB/tv_on.py'"
set_conf FALLBACK_OFF "'\"$PY\" $LIB/tv_off.py'"

echo
echo "Hisense fallback installed. Next, with the TV ON:"
echo "  1. Check the login style:  \"$PY\" $LIB/tv_probe.py"
echo "     (if the ACCEPTED one isn't MODERN, change VIDAA_AUTH in $CONF)"
echo "  2. Pair:                   \"$PY\" $LIB/tv_pair.py"
