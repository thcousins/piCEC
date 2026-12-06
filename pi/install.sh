#!/bin/bash
# piCEC - install or update the Raspberry Pi side.
# Usually run via the one-line installer (see README). Re-run it to update.
set -euo pipefail
cd "$(dirname "$0")"
ask() {  # ask "prompt" -> prints the answer. Reads the keyboard (/dev/tty), not
         # stdin, because stdin is the pipe when run via `curl | bash`.
  local answer=""
  if { exec 3<>/dev/tty; } 2>/dev/null; then
    printf '%s' "$1" >&3
    read -r answer <&3 || true
    exec 3>&-
  fi
  printf '%s' "$answer"
}

if [ "$EUID" -ne 0 ]; then
  # Ask the questions now, as the normal user: once under sudo, the keyboard
  # often isn't readable when the installer is piped from curl.
  if [ ! -f /etc/picec.conf ] && [ -z "${PICEC_HDMI_PORT:-}" ]; then
    echo "First-time setup."
    if [ -e /dev/cec0 ]; then
      cec-ctl -d /dev/cec0 --playback >/dev/null 2>&1 || true
      pi_addr=$(cec-ctl -d /dev/cec0 2>/dev/null | awk -F': ' '/Physical Address/ {print $2; exit}' || true)
      [ -n "${pi_addr:-}" ] && echo "This Pi is on HDMI ${pi_addr%%.*} (CEC address $pi_addr)."
    fi
    PICEC_HDMI_PORT=$(ask "Which HDMI input is the computer plugged into? [1] ")
    PICEC_HDMI_PORT=${PICEC_HDMI_PORT:-1}
  fi
  if [ ! -f /etc/modules-load.d/picec-usb.conf ] && [ -z "${PICEC_USB:-}" ]; then
    model=$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo "unknown")
    case "$model" in *Zero*) default=y; hint="[Y/n]" ;; *) default=n; hint="[y/N]" ;; esac
    echo
    echo "This is a $model."
    echo "piCEC can also talk to the computer over a USB cable (and the computer"
    echo "can power the Pi through it). The network is still used as a backup."
    PICEC_USB=$(ask "Enable the USB connection? $hint ")
    PICEC_USB=${PICEC_USB:-$default}
  fi
  echo
  exec sudo PICEC_HDMI_PORT="${PICEC_HDMI_PORT:-}" PICEC_USB="${PICEC_USB:-}" bash "$PWD/install.sh" "$@"  # $PWD: we cd'd into this script's folder above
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
install -D -m 644 index.html /usr/local/share/picec/index.html
install -m 644 picec.service /etc/systemd/system/picec.service

if [ ! -f "$CONF" ]; then
  port=${PICEC_HDMI_PORT:-}
  [ -n "$port" ] || port=$(ask "Which HDMI input is the computer plugged into? [1] ")
  port=${port:-1}
  echo "Computer's HDMI input: $port"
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
# USB gadget serial port used when the Pi is plugged into the computer by USB.
# Leave empty to listen on the network only.
USB_SERIAL=/dev/ttyGS0
EOF
  echo "Saved $CONF"
fi

# The service runs as an unprivileged temporary user that systemd names after
# the service ("picec"), so that name must stay free. The "picec-conf" group
# lets it save settings changed on the web page.
if getent group picec >/dev/null && ! getent passwd picec >/dev/null; then
  groupdel picec   # clashed with systemd's user in piCEC 1.2
fi
getent group picec-conf >/dev/null || groupadd --system picec-conf
chgrp picec-conf "$CONF"
chmod 664 "$CONF"

# --- USB connection to the computer (USB gadget mode) ---
# The Pi appears to the computer as a USB serial device called "piCEC". The
# computer then uses USB first, and the network only if USB isn't available.
# Needs a Pi with a USB device ("OTG") port: Zero, Zero W, Zero 2 W, 4, 5.
NEED_REBOOT=0
CONFIG_TXT=/boot/firmware/config.txt
[ -f "$CONFIG_TXT" ] || CONFIG_TXT=/boot/config.txt

add_boot_line() {  # add_boot_line "line" "why" - add to config.txt under [all] if missing
  if ! grep -qxF "$1" "$CONFIG_TXT"; then
    printf '\n[all]\n# piCEC: %s\n%s\n' "$2" "$1" >> "$CONFIG_TXT"
    NEED_REBOOT=1
  fi
}

# Stop the Pi's firmware announcing itself over CEC at boot (which makes the TV
# switch to the Pi's input whenever the Pi restarts).
add_boot_line "hdmi_ignore_cec_init=1" "don't switch the TV to the Pi at boot"

if [ -f /etc/modules-load.d/picec-usb.conf ]; then
  usb=y   # already enabled - make sure it's complete (repairs older installs)
else
  model=$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo "unknown")
  case "$model" in *Zero*) default=y ;; *) default=n ;; esac
  usb=${PICEC_USB:-}
  [ -n "$usb" ] || usb=$(ask "Enable the USB connection to the computer? [${default}] ")
  usb=${usb:-$default}
fi
case "$usb" in
  [Yy]*)
    echo "==> USB gadget mode"
    # Match our exact line: Raspberry Pi OS ships "dtoverlay=dwc2,dr_mode=host"
    # for the CM5, which must not be mistaken for this.
    add_boot_line "dtoverlay=dwc2,dr_mode=peripheral" "USB gadget mode"
    if [ ! -f /etc/modules-load.d/picec-usb.conf ]; then
      printf 'dwc2\ng_serial\n' > /etc/modules-load.d/picec-usb.conf
      NEED_REBOOT=1
    fi
    echo 'options g_serial iProduct=piCEC iManufacturer=piCEC' > /etc/modprobe.d/picec-usb.conf ;;
  *) echo "USB connection not enabled (network only). Re-run the installer to change this." ;;
esac

echo "==> Starting service"
systemctl daemon-reload
systemctl enable picec >/dev/null 2>&1
systemctl restart picec
# A Pi Zero takes a few seconds to start Python - wait for the service
for _ in $(seq 1 30); do
  curl -s -o /dev/null --max-time 2 "http://localhost:$(. "$CONF"; echo "${PORT:-8080}")/" && break
  sleep 1
done

# shellcheck disable=SC1090
source "$CONF"
echo
echo "TV status:"
curl -sS --max-time 15 "http://localhost:${PORT:-8080}/status" || \
  echo "(no answer yet - check: picec log)"
echo
echo "Done. Try:  picec off   then   picec on"
echo "Web page (controls, status, settings):  http://$(hostname).local:${PORT:-8080}"
if [ "$NEED_REBOOT" = 1 ]; then
  echo
  echo "Boot settings changed - reboot to apply them:  sudo reboot"
  case "$usb" in [Yy]*)
    echo "Then connect the Pi's USB data port (on a Pi Zero: the one marked USB,"
    echo "not PWR) to the computer with a data-capable cable. It also powers the Pi." ;;
  esac
fi
