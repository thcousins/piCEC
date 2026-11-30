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
import signal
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


class Timeout(Exception):
    pass


def _alarm(signum, frame):
    raise Timeout()


def talk(port, cmd, timeout):
    """Send one command and return the reply line, or None if there's no answer."""
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        # Discard anything stale first, then switch to raw mode without waiting
        # for output to drain (TCSANOW) - waiting can block forever if the Pi
        # isn't reading.
        termios.tcflush(fd, termios.TCIOFLUSH)
        tty.setraw(fd, termios.TCSANOW)
        try:
            os.write(fd, (cmd + "\n").encode())
        except BlockingIOError:
            return None  # the Pi isn't accepting data
        buf = b""
        end = time.time() + timeout
        while b"\n" not in buf and time.time() < end:
            ready, _, _ = select.select([fd], [], [], 0.5)
            if ready:
                try:
                    buf += os.read(fd, 1024)
                except BlockingIOError:
                    pass
        if b"\n" not in buf:
            return None
        return buf.split(b"\n", 1)[0].decode(errors="replace").strip()
    finally:
        # Drop any unsent data before closing: on macOS, close() otherwise waits
        # (indefinitely) for it to be read.
        try:
            termios.tcflush(fd, termios.TCIOFLUSH)
        except termios.error:
            pass
        os.close(fd)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]
    timeout = float(sys.argv[2]) if len(sys.argv) > 2 else 12
    port = find_port()
    if not port:
        print("no piCEC USB device")
        return 3
    # Hard limit on the whole exchange, so a stuck port can never hang the caller
    signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(int(timeout) + 5)
    try:
        line = talk(port, cmd, timeout)
    except Timeout:
        print(f"USB timed out ({port})")
        return 3
    except OSError as e:
        print(f"USB error on {port}: {e}")
        return 3
    finally:
        signal.alarm(0)
    if line is None:
        print(f"no answer over USB ({port})")
        return 3
    print(line)
    return 0 if line.startswith("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
