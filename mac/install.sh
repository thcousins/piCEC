#!/bin/bash
# piCEC - install or update the Mac side.
# Run from the repo:  ./mac/install.sh   (re-run after `git pull` to update)
set -euo pipefail
cd "$(dirname "$0")"
[ "$EUID" -eq 0 ] || exec sudo "$0" "$@"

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
install -m 755 -o root -g wheel picec /usr/local/bin/picec
touch "$LOG"
chmod 666 "$LOG"   # so `picec` run from Terminal can log too

if [ ! -f "$CONF" ]; then
  echo
  read -rp "Pi's address (hostname or IP) [tvpi.local]: " host
  host=${host:-tvpi.local}
  cat > "$CONF" <<EOF
# piCEC settings (Mac side). Changes take effect immediately.
PI_URL="http://${host}:8080"
LOG="$LOG"
# Optional commands to run if the Pi can't be reached (leave empty to disable).
# extras/hisense-vidaa/install.sh fills these in for Hisense VIDAA TVs.
FALLBACK_ON=""
FALLBACK_OFF=""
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
/usr/local/bin/picec status || echo "(couldn't reach the Pi - check PI_URL in $CONF)"
echo
echo "Done. Turn the display off (e.g. a hot corner) and the TV should follow."
echo "Watch it happen:  tail -f $LOG"
