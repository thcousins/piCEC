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
  echo "==> Administrator password needed to install piCEC"
  exec sudo PICEC_PI_HOST="${PICEC_PI_HOST:-}" bash "$PWD/install.sh" "$@"  # $PWD: we cd'd into this script's folder above
fi

USER_NAME=${SUDO_USER:-$(stat -f %Su /dev/console)}
USER_ID=$(id -u "$USER_NAME")
USER_HOME=$(dscl . -read "/Users/$USER_NAME" NFSHomeDirectory | awk '{print $2}')
LIB=/usr/local/lib/picec
CONF=/usr/local/etc/picec.conf
LOG=/Library/Logs/piCEC.log
LABEL=com.picec.displaywatch
# A launch agent, not a daemon: macOS only tells programs running in the
# user's login session that the display went to sleep.
AGENTS="$USER_HOME/Library/LaunchAgents"
PLIST="$AGENTS/$LABEL.plist"

if ! xcrun --find swiftc >/dev/null 2>&1; then
  echo "!! The Swift compiler is missing. Install the command line tools first:" >&2
  echo "   xcode-select --install" >&2
  exit 1
fi

echo "==> Building the display watcher"
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
xcrun swiftc -O -module-cache-path "$build/cache" -o "$build/picec-watch" picec_watch.swift

# Before 1.6 the watcher was a Python script run by a root launch daemon
for old in local.tv.displaywatch "$LABEL"; do
  if [ -f "/Library/LaunchDaemons/$old.plist" ]; then
    echo "==> Removing the old $old system service"
    launchctl bootout "system/$old" 2>/dev/null || true
    rm -f "/Library/LaunchDaemons/$old.plist"
  fi
done
rm -f "$LIB/display_watch.py" "$LIB/usb.py"

echo "==> Installing files"
mkdir -p "$LIB" /usr/local/bin /usr/local/etc
install -m 755 -o root -g wheel "$build/picec-watch" "$LIB/picec-watch"
install -m 755 -o root -g wheel picec /usr/local/bin/picec
touch "$LOG"
chmod 666 "$LOG"   # the watcher runs as you, and `picec` run from Terminal logs too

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

echo "==> Installing the display watcher for $USER_NAME"
mkdir -p "$AGENTS"
chown "$USER_NAME" "$AGENTS"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key><string>$LABEL</string>
	<key>ProgramArguments</key>
	<array>
		<string>$LIB/picec-watch</string>
	</array>
	<key>LimitLoadToSessionType</key><string>Aqua</string>
	<key>RunAtLoad</key><true/>
	<key>KeepAlive</key><true/>
	<key>ProcessType</key><string>Background</string>
	<key>StandardOutPath</key><string>$LOG</string>
	<key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
EOF
chown "$USER_NAME" "$PLIST"
chmod 644 "$PLIST"
launchctl bootout "gui/$USER_ID/$LABEL" 2>/dev/null || true
if ! launchctl bootstrap "gui/$USER_ID" "$PLIST" 2>/dev/null; then
  echo "(The watcher starts when $USER_NAME next logs in to the desktop.)"
fi

echo
echo "TV status via the Pi:"
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -S /tmp/picec.sock ] && break; sleep 1; done
sleep 1   # time to connect to the Pi over USB
/usr/local/bin/picec status || echo "(couldn't reach the Pi - is it plugged in by USB?)"
echo
echo "Done. Turn the display off (e.g. a hot corner) and the TV should follow."
echo "Watch it happen:  tail -f $LOG"
