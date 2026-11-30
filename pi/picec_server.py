#!/usr/bin/env python3
"""piCEC server: switches a TV over HDMI-CEC on request. Runs on the Raspberry Pi.

Listens two ways, both running the same commands:
  - HTTP on the network:   GET /on, /off, /status, /source
  - USB serial (when the Pi is plugged into the computer as a USB gadget):
    one command per line ("on", "off", "status", "source", "ping"),
    answered with one line starting "ok" or "error".

Commands:
  on      CEC "Image View On" (discrete power on), then switch the TV to the
          computer's HDMI input
  off     CEC "Standby" (discrete power off)
  status  ask the TV for its power status
  source  switch the TV to the computer's HDMI input
  ping    check piCEC is there (USB only)

Settings come from /etc/picec.conf. Uses cec-ctl (v4l-utils); no other
dependencies beyond Python 3.
"""
import logging
import os
import shlex
import subprocess
import threading
import time
import tty
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONF_FILE = Path("/etc/picec.conf")
DEFAULTS = {
    "PORT": "8080",
    "CEC_DEVICE": "/dev/cec0",
    "OSD_NAME": "piCEC",
    "SOURCE_PHYS_ADDR": "1.0.0.0",  # the computer's HDMI port; empty to disable
    "SWITCH_DELAY": "3",            # seconds between power-on and input switch
    "USB_SERIAL": "/dev/ttyGS0",    # USB gadget serial port; empty to disable
    "RESTORE_SOURCE_ON_START": "1", # if the TV is on when piCEC starts, switch it
                                    # back to the computer (the TV may have jumped
                                    # to the Pi's input while it booted)
}


def load_conf():
    conf = dict(DEFAULTS)
    if CONF_FILE.exists():
        for line in CONF_FILE.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            parts = shlex.split(value, comments=True)
            conf[key.strip()] = parts[0] if parts else ""
    return conf


CONF = load_conf()
DEV = CONF["CEC_DEVICE"]
SOURCE = CONF["SOURCE_PHYS_ADDR"]

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("picec")
lock = threading.Lock()  # one CEC conversation at a time


# --- CEC -------------------------------------------------------------------

def cec(*args, timeout=10):
    r = subprocess.run(["cec-ctl", "-d", DEV, "-s", *args],
                       capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def register():
    """Claim a logical address on the CEC bus as a playback device."""
    return cec("--playback", "--osd-name", CONF["OSD_NAME"])


def setup():
    while True:
        rc, out = register()
        if rc == 0:
            log.info("CEC ready on %s (computer input: %s)", DEV, SOURCE or "not set")
            return
        log.warning("CEC setup failed, retrying in 5s: %s", out[-200:])
        time.sleep(5)


def send(*args):
    """Send a CEC command; if it fails, re-register on the bus and retry once.
    (The Pi can lose its logical address after an HDMI hot-plug.)"""
    rc, out = cec(*args)
    if rc != 0:
        log.warning("CEC command failed, re-registering and retrying: %s", out[-200:])
        register()
        rc, out = cec(*args)
    return rc, out


def announce_source():
    """Tell the TV the computer's input is the active source (switches to it)."""
    return send("--to", "15", "--active-source", f"phys-addr={SOURCE}")


def tv_on():
    rc, out = send("--to", "0", "--image-view-on")
    if rc == 0 and SOURCE:
        time.sleep(float(CONF["SWITCH_DELAY"]))
        rc, out = announce_source()
    return rc, out


def tv_off():
    # Some TVs (e.g. Hisense) only obey Standby once an active source has been
    # announced. The TV is already showing the computer, so nothing visibly changes.
    if SOURCE:
        announce_source()
    return send("--to", "0", "--standby")


def tv_status():
    rc, out = send("--to", "0", "--give-device-power-status")
    for line in out.splitlines():
        if "pwr-state" in line:
            return rc, line.strip()
    return rc, out[-300:]


def tv_source():
    if not SOURCE:
        return 1, "SOURCE_PHYS_ADDR is not set in /etc/picec.conf"
    return announce_source()


ACTIONS = {"on": tv_on, "off": tv_off, "status": tv_status, "source": tv_source,
           "ping": lambda: (0, "piCEC")}


def run(name, via):
    """Run a command by name. Returns (ok, output)."""
    action = ACTIONS.get(name)
    if not action:
        return False, f"unknown command '{name}' (use on, off, status, source)"
    with lock:
        try:
            rc, out = action()
        except Exception as e:  # e.g. cec-ctl timeout
            rc, out = 1, repr(e)
    if name != "ping":
        last = out.splitlines()[-1] if out else ""
        log.info("%s via %s -> %s %s", name, via, "ok" if rc == 0 else f"error rc={rc}", last)
    return rc == 0, out


# --- HTTP (network) ----------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        name = self.path.strip("/")
        if name not in ACTIONS or name == "ping":
            body = b"piCEC: use /on, /off, /status or /source\n"
            self.send_response(404)
        else:
            ok, out = run(name, f"network ({self.client_address[0]})")
            body = (("ok" if ok else "error") + "\n" + out + "\n").encode()
            self.send_response(200 if ok else 500)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # we log ourselves
        pass


# --- USB serial (gadget mode) -------------------------------------------------

def serial_loop(dev):
    """Answer one-line commands on the USB gadget serial port."""
    announced_missing = False
    while True:
        if not os.path.exists(dev):
            if not announced_missing:
                log.info("USB serial %s not present (USB gadget mode off?) - "
                         "network only for now", dev)
                announced_missing = True
            time.sleep(10)
            continue
        announced_missing = False
        fd = None
        try:
            fd = os.open(dev, os.O_RDWR | os.O_NOCTTY)
            tty.setraw(fd)  # no echo, no line editing
            log.info("USB serial listening on %s", dev)
            buf = b""
            while True:
                chunk = os.read(fd, 256)
                if not chunk:  # computer not connected yet
                    time.sleep(0.5)
                    continue
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    name = line.decode(errors="replace").strip().lower()
                    if not name:
                        continue
                    ok, out = run(name, "usb")
                    last = out.splitlines()[-1].strip() if out else ""
                    os.write(fd, f"{'ok' if ok else 'error'} {last}\n".encode())
        except OSError as e:
            log.warning("USB serial error (%s) - retrying in 5s", e)
            time.sleep(5)
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


def restore_source():
    """After a Pi restart, put the TV back on the computer's input if it's on."""
    time.sleep(5)
    ok, out = run("status", "startup")
    if ok and "pwr-state: on" in out:
        run("source", "startup")


if __name__ == "__main__":
    setup()
    if SOURCE and CONF["RESTORE_SOURCE_ON_START"] == "1":
        threading.Thread(target=restore_source, daemon=True).start()
    if CONF["USB_SERIAL"]:
        threading.Thread(target=serial_loop, args=(CONF["USB_SERIAL"],), daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(CONF["PORT"])), Handler).serve_forever()
