#!/bin/bash
# piCEC - remove the Raspberry Pi side.
set -euo pipefail
[ "$EUID" -eq 0 ] || exec sudo bash "$0" "$@"
systemctl disable --now picec 2>/dev/null || true
rm -f /etc/systemd/system/picec.service /usr/local/bin/picec_server.py /usr/local/bin/picec
rm -rf /usr/local/share/picec
getent group picec-conf >/dev/null && groupdel picec-conf || true
rm -f /etc/modules-load.d/picec-usb.conf /etc/modprobe.d/picec-usb.conf  # USB gadget (after reboot)
# Remove piCEC's boot settings (each is a "# piCEC: ..." comment plus one line)
for f in /boot/firmware/config.txt /boot/config.txt; do
  [ -f "$f" ] && sed -i '/^# piCEC: /,+1d' "$f"
done
systemctl daemon-reload
echo "Removed piCEC. Reboot to finish removing its boot settings."
echo "Settings kept in /etc/picec.conf (delete it by hand if you want)."
