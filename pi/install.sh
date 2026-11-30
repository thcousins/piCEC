#!/bin/bash
# piCEC - install or update the Raspberry Pi side.
# Usually run via the one-line installer (see README). Re-run it to update.
set -euo pipefail
cd "$(dirname "$0")"
if [ "$EUID" -ne 0 ]; then
  exec sudo PICEC_HDMI_PORT="${PICEC_HDMI_PORT:-}" bash "$0" "$@"
fi

CONF=/etc/picec.conf

echo "==> Installing packages (cec-ctl, curl)"
apt-get install -y -qq v4l-utils curl python3 >/dev/null 2>&1 || {
  apt-get update -qq && apt-get install -y -qq v4l-utils curl python3 >/dev/null; }

if [ ! -e /dev/cec0 ]; then
  echo "!! /dev/cec0 not found. Is the Pi's HDMI connected to the TV?" >&2
  echo "   (The service will keep retrying, so you can carry on and plug it in later.)" >&2
fi

# Remove the pre-repo test service if it was installed by hand
if [ -f /etc/systemd/system/tv-cec.service ]; then
  echo "==> Removing old tv-cec service"
  systemctl disable --now tv-cec 2>/dev/null || true
  rm -f /etc/systemd/system/tv-cec.service /usr/local/bin/tv_cec_server.py
fi

echo "==> Installing files"
install -m 755 picec_server.py /usr/local/bin/picec_server.py
install -m 755 picec /usr/local/bin/picec
install -m 644 picec.service /etc/systemd/system/picec.service

if [ ! -f "$CONF" ]; then
  echo
  echo "First-time setup."
  # Show which port the Pi itself is on, to help avoid choosing it
  if [ -e /dev/cec0 ]; then
    cec-ctl -d /dev/cec0 --playback >/dev/null 2>&1 || true
    pi_addr=$(cec-ctl -d /dev/cec0 2>/dev/null | awk -F': ' '/Physical Address/ {print $2; exit}')
    [ -n "${pi_addr:-}" ] && echo "This Pi is on HDMI ${pi_addr%%.*} (CEC address $pi_addr)."
  fi
  port=${PICEC_HDMI_PORT:-}
  if [ -z "$port" ]; then
    # read from the keyboard, not stdin (stdin is the pipe when run via curl | bash)
    { read -rp "Which HDMI input is the computer plugged into? [1] " port < /dev/tty; } 2>/dev/null || true
  fi
  port=${port:-1}
  cat > "$CONF" <<EOF
# piCEC settings (Pi side). Restart after editing: sudo systemctl restart picec
PORT=8080
CEC_DEVICE=/dev/cec0
OSD_NAME=piCEC
# The computer's HDMI input as a CEC physical address (HDMI 1 = 1.0.0.0).
# Behind an AV receiver it may look like 1.1.0.0 - check with: picec scan
# Leave empty to never switch inputs.
SOURCE_PHYS_ADDR=${port}.0.0.0
# Seconds to wait after power-on before switching input
SWITCH_DELAY=3
EOF
  echo "Saved $CONF"
fi

echo "==> Starting service"
systemctl daemon-reload
systemctl enable picec >/dev/null 2>&1
systemctl restart picec
sleep 3

# shellcheck disable=SC1090
source "$CONF"
echo
echo "TV status:"
curl -sS --max-time 15 "http://localhost:${PORT:-8080}/status" || \
  echo "(no answer yet - check: picec log)"
echo
echo "Done. Try:  picec off   then   picec on"
echo "The Mac can now reach this Pi at:  http://$(hostname).local:${PORT:-8080}"
