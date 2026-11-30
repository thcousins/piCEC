#!/bin/bash
# piCEC one-line installer - works on both the Raspberry Pi and the Mac.
#
#   curl -fsSL https://raw.githubusercontent.com/thcousins/piCEC/main/install.sh | bash
#
# Options (add after "bash -s --"):
#   --uninstall   remove piCEC (settings files are kept)
#
# Re-run the same command at any time to update to the latest version.
# Non-interactive installs can preset answers with environment variables:
#   PICEC_HDMI_PORT=1 (Pi: the computer's HDMI input)
#   PICEC_PI_HOST=tvpi.local (Mac: the Pi's hostname or IP)
set -euo pipefail

REPO="thcousins/piCEC"
BRANCH="${PICEC_BRANCH:-main}"
UNINSTALL=0
for arg in "$@"; do
  case "$arg" in
    --uninstall) UNINSTALL=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

case "$(uname -s)" in
  Darwin) SIDE=mac ;;
  Linux)  SIDE=pi ;;
  *) echo "piCEC runs on macOS (the computer) or Linux (the Pi)." >&2; exit 1 ;;
esac

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

echo "==> Downloading piCEC ($BRANCH)"
curl -fsSL "https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz" \
  | tar -xz -C "$tmp" --strip-components=1

if [ "$UNINSTALL" = 1 ]; then
  bash "$tmp/$SIDE/uninstall.sh"
  exit 0
fi

bash "$tmp/$SIDE/install.sh"
