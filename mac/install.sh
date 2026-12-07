#!/bin/bash
# piCEC - install or update the Mac side.
# Usually run via the one-line installer (see README). Re-run it to update.
#
# The display watcher is downloaded ready-built from this repo's releases
# (see .github/workflows/mac-watcher.yml): only a program built from exactly
# this copy of mac/picec_watch.swift is used. If there isn't one, it's compiled
# here, which needs Apple's Command Line Tools.
#
# Optional: PICEC_PI_HOST=<hostname or IP> sets the Pi's network address on a
# first install (default tvpi.local). It's only a backup route for the picec
# command: the watcher finds the Pi over USB by itself.
set -euo pipefail
cd "$(dirname "$0")"
[ "$EUID" -eq 0 ] || {
  echo "==> Administrator password needed to install piCEC"
  exec sudo PICEC_PI_HOST="${PICEC_PI_HOST:-}" PICEC_REPO="${PICEC_REPO:-}" bash "$PWD/install.sh" "$@"  # $PWD: we cd'd into this script's folder above
}

REPO=${PICEC_REPO:-thcousins/piCEC}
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

build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
tag="watch-$(shasum -a 256 picec_watch.swift | cut -c1-12)"

echo "==> Getting the display watcher ($tag)"
if curl -fsSL --max-time 120 -o "$build/picec-watch" \
        "https://github.com/$REPO/releases/download/$tag/picec-watch" 2>/dev/null \
   && lipo -archs "$build/picec-watch" 2>/dev/null | grep -qw "$(uname -m)"; then
  echo "Downloaded the ready-built watcher"
elif xcrun --find swiftc >/dev/null 2>&1; then
  echo "No ready-built watcher for this version - building it"
  xcrun swiftc -O -module-cache-path "$build/cache" -o "$build/picec-watch" picec_watch.swift
else
  echo "!! Couldn't download the display watcher, and the Swift compiler isn't" >&2
  echo "   installed to build it. Install the command line tools, then run this again:" >&2
  echo "   xcode-select --install" >&2
  exit 1
fi

# Before 1.6 the watcher was a Python script run by a root launch daemon
for old in local.tv.displaywatch "$LABEL"; do
  if [ -f "/Library/LaunchDaemons/$old.plist" ]; then
    echo "==> Removing the old $old system service"
    launchctl bootout "system/$old" 2>/dev/null || true
    rm -f "/Library/LaunchDaemons/$old.plist"
  fi
done
rm -f "$LIB/display_watch.py" "$LIB/usb.py"
# The old daemon's socket belongs to root, so the watcher (running as you)
# couldn't replace it. It recreates it when it starts.
rm -f /tmp/picec.sock

echo "==> Installing files"
mkdir -p "$LIB" /usr/local/bin /usr/local/etc
install -m 755 -o root -g wheel "$build/picec-watch" "$LIB/picec-watch"
install -m 755 -o root -g wheel picec /usr/local/bin/picec
touch "$LOG"
chmod 666 "$LOG"   # the watcher runs as you, and `picec` run from Terminal logs too

if [ ! -f "$CONF" ]; then
  host=${PICEC_PI_HOST:-tvpi.local}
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
# Stop the running watcher, and wait until it has gone: starting the new one
# while launchd is still unloading the old one fails ("Input/output error").
launchctl bootout "gui/$USER_ID/$LABEL" 2>/dev/null || true
for _ in $(seq 20); do
  launchctl print "gui/$USER_ID/$LABEL" >/dev/null 2>&1 || break
  sleep 0.5
done
started=0
for _ in 1 2 3; do
  if err=$(launchctl bootstrap "gui/$USER_ID" "$PLIST" 2>&1); then started=1; break; fi
  sleep 2
done
if [ "$started" = 0 ]; then
  echo "!! Couldn't start the display watcher: $err" >&2
  echo "   Try, as $USER_NAME (no sudo):  launchctl bootstrap gui/$USER_ID $PLIST" >&2
  echo "   It also starts by itself the next time $USER_NAME logs in." >&2
fi

echo
echo "TV status via the Pi:"
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -S /tmp/picec.sock ] && break; sleep 1; done
sleep 1   # time to connect to the Pi over USB
/usr/local/bin/picec status || echo "(couldn't reach the Pi - is it plugged in by USB?)"
echo
echo "Done. Turn the display off (e.g. a hot corner) and the TV should follow."
echo "Watch it happen:  tail -f $LOG"
