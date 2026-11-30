#!/bin/bash
# piCEC - remove the Raspberry Pi side.
set -euo pipefail
[ "$EUID" -eq 0 ] || exec sudo bash "$0" "$@"
systemctl disable --now picec 2>/dev/null || true
rm -f /etc/systemd/system/picec.service /usr/local/bin/picec_server.py /usr/local/bin/picec
rm -f /etc/modules-load.d/picec-usb.conf /etc/modprobe.d/picec-usb.conf  # USB gadget (after reboot)
systemctl daemon-reload
echo "Removed piCEC. Settings kept in /etc/picec.conf (delete it by hand if you want)."
