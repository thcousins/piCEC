#!/bin/bash
# piCEC - remove the Mac side.
set -euo pipefail
[ "$EUID" -eq 0 ] || exec sudo bash "$(cd "$(dirname "$0")" && pwd)/$(basename "$0")" "$@"
launchctl bootout system/com.picec.displaywatch 2>/dev/null || true
rm -f /Library/LaunchDaemons/com.picec.displaywatch.plist /usr/local/bin/picec /tmp/picec.sock
rm -rf /usr/local/lib/picec
echo "Removed piCEC. Settings kept in /usr/local/etc/picec.conf, log in /Library/Logs/piCEC.log."
