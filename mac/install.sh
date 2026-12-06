#!/bin/bash
# piCEC - install or update the Mac side.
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
  # Ask first, as the normal user - the keyboard may not be readable under sudo.
  if [ ! -f /usr/local/etc/picec.conf ] && [ -z "${PICEC_PI_HOST:-}" ]; then
    PICEC_PI_HOST=$(ask "Pi's address (hostname or IP) [tvpi.local]: ")
    PICEC_PI_HOST=${PICEC_PI_HOST:-tvpi.local}
  fi
  echo "==> Administrator password needed to install the system service"
  exec sudo PICEC_PI_HOST="${PICEC_PI_HOST:-}" bash "$PWD/install.sh" "$@"  # $PWD: we cd'd into this script's folder above
fi

USER_NAME=${SUDO_USER:-$(stat -f %Su /dev/console)}
USER_HOME=$(dscl . -read "/Users/$USER_NAME" NFSHomeDirectory | awk '{print $2}')
LIB=/usr/local/lib/picec
CONF=/usr/local/etc/picec.conf
LOG=/Library/Logs/piCEC.log
LABEL=com.picec.displaywatch
PLIST=/Library/LaunchDaemons/$LABEL.plist

if ! /usr/bin/python3 -c 'import sys' >/dev/null 2>&1; then
  echo "!! /usr/bin/python3 is missing. Install the command line tools first:" >&2
  echo "   xcode-select --install" >&2
  exit 1
fi

# Remove the pre-repo display watcher, if present
if [ -f /Library/LaunchDaemons/local.tv.displaywatch.plist ]; then
  echo "==> Removing old local.tv.displaywatch service"
  launchctl bootout system/local.tv.displaywatch 2>/dev/null || true
  rm -f /Library/LaunchDaemons/local.tv.displaywatch.plist
fi

echo "==> Installing files"
mkdir -p "$LIB" /usr/local/bin /usr/local/etc
install -m 755 -o root -g wheel display_watch.py "$LIB/display_watch.py"
rm -f "$LIB/usb.py"   # before 1.5: the watcher now owns the USB connection
install -m 755 -o root -g wheel picec /usr/local/bin/picec
touch "$LOG"
chmod 666 "$LOG"   # so `picec` run from Terminal can log too

if [ ! -f "$CONF" ]; then
  echo
  host=${PICEC_PI_HOST:-}
  [ -n "$host" ] || host=$(ask "Pi's address (hostname or IP) [tvpi.local]: ")
  host=${host:-tvpi.local}
  cat > "$CONF" <<EOF
# piCEC settings (Mac side). Changes take effect immediately.
# USB is used if the Pi is plugged into this Mac (USB=off to disable). The
# network (PI_URL) is only a backup for the picec command; PI_URL="" for none.
USB=auto
PI_URL="http://${host}:8080"
LOG="$LOG"
EOF
  echo "Saved $CONF"
fi
chmod 644 "$CONF"

echo "==> Installing the display watcher service"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key><string>$LABEL</string>
	<key>ProgramArguments</key>
	<array>
		<string>/usr/bin/python3</string>
		<string>$LIB/display_watch.py</string>
	</array>
	<key>EnvironmentVariables</key>
	<dict>
		<key>HOME</key><string>$USER_HOME</string>
		<key>PATH</key><string>/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
	</dict>
	<key>RunAtLoad</key><true/>
	<key>KeepAlive</key><true/>
	<key>StandardOutPath</key><string>$LOG</string>
	<key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF
chown root:wheel "$PLIST"
chmod 644 "$PLIST"
launchctl bootout "system/$LABEL" 2>/dev/null || true
launchctl bootstrap system "$PLIST"

echo
echo "TV status via the Pi:"
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -S /tmp/picec.sock ] && break; sleep 1; done
sleep 1   # time to connect to the Pi over USB
/usr/local/bin/picec status || echo "(couldn't reach the Pi - is it plugged in by USB?)"
echo
echo "Done. Turn the display off (e.g. a hot corner) and the TV should follow."
echo "Watch it happen:  tail -f $LOG"
