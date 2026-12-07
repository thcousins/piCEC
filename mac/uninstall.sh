#!/bin/bash
# piCEC - remove the Mac side.
set -euo pipefail
[ "$EUID" -eq 0 ] || exec sudo bash "$(cd "$(dirname "$0")" && pwd)/$(basename "$0")" "$@"
USER_NAME=${SUDO_USER:-$(stat -f %Su /dev/console)}
USER_HOME=$(dscl . -read "/Users/$USER_NAME" NFSHomeDirectory | awk '{print $2}')
launchctl bootout "gui/$(id -u "$USER_NAME")/com.picec.displaywatch" 2>/dev/null || true
launchctl bootout system/com.picec.displaywatch 2>/dev/null || true   # before 1.6
rm -f "$USER_HOME/Library/LaunchAgents/com.picec.displaywatch.plist"
rm -f /Library/LaunchDaemons/com.picec.displaywatch.plist /usr/local/bin/picec /tmp/picec.sock
rm -rf /usr/local/lib/picec
echo "Removed piCEC. Settings kept in /usr/local/etc/picec.conf, log in /Library/Logs/piCEC.log."
