#!/usr/bin/python3
"""Send one piCEC command to the Pi over USB.

  usb.py <command> [timeout_seconds]

The Pi appears to the Mac as a USB serial device whose product name is
"piCEC". It's found by that name in the macOS hardware registry, so no other
serial port is ever opened (opening an Arduino's port, for example, resets it).

Exit codes: 0 ok, 1 the Pi answered with an error, 3 no piCEC USB device or no
answer (try the network instead).
"""
import os
import re
import select
import subprocess
import sys
import termios
import time
import tty

PRODUCT = "piCEC"


def find_port():
    """Return the /dev/cu.* path of the piCEC USB device, or None.

    Walks the USB device tree from `ioreg` and returns the serial port
    (IOCalloutDevice) that sits under the USB device named "piCEC". In the
    tree, a serial port is listed after the USB device it belongs to, so the
    nearest USB device line above it is its owner.
    """
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-r", "-c", "IOUSBHostDevice", "-l", "-w0"],
                             capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return None
    device = None
    for line in out.splitlines():
        m = re.search(r"-o (.+?)@[0-9A-Fa-f]+\s+<class IOUSB(?:Host)?Device\b", line)
        if m:
            device = m.group(1).strip()
            continue
        m = re.search(r'"IOCalloutDevice" = "([^"]+)"', line)
        if m and device == PRODUCT:
            return m.group(1)
    return None


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]
    timeout = float(sys.argv[2]) if len(sys.argv) > 2 else 20
    port = find_port()
    if not port:
        print("no piCEC USB device")
        return 3
    try:
        fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError as e:
        print(f"can't open {port}: {e}")
        return 3
    try:
        tty.setraw(fd)
        termios.tcflush(fd, termios.TCIOFLUSH)  # drop anything left over
        os.write(fd, (cmd + "\n").encode())
        buf = b""
        end = time.time() + timeout
        while b"\n" not in buf and time.time() < end:
            ready, _, _ = select.select([fd], [], [], 0.5)
            if ready:
                try:
                    buf += os.read(fd, 1024)
                except BlockingIOError:
                    pass
    finally:
        os.close(fd)
    if b"\n" not in buf:
        print(f"no answer over USB ({port})")
        return 3
    line = buf.split(b"\n", 1)[0].decode(errors="replace").strip()
    print(line)
    return 0 if line.startswith("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
