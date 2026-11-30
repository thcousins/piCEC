#!/usr/bin/env python3
"""piCEC server: a tiny HTTP-to-HDMI-CEC bridge. Runs on the Raspberry Pi.

  GET /on      -> CEC "Image View On" to the TV (discrete power on),
                  then switch the TV to the computer's HDMI input
  GET /off     -> CEC "Standby" to the TV (discrete power off)
  GET /status  -> asks the TV for its power status
  GET /source  -> switch the TV to the computer's HDMI input

Settings come from /etc/picec.conf. Uses cec-ctl (v4l-utils); no other
dependencies beyond Python 3.
"""
import logging
import shlex
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONF_FILE = Path("/etc/picec.conf")
DEFAULTS = {
    "PORT": "8080",
    "CEC_DEVICE": "/dev/cec0",
    "OSD_NAME": "piCEC",
    "SOURCE_PHYS_ADDR": "1.0.0.0",  # the computer's HDMI port; empty to disable
    "SWITCH_DELAY": "3",            # seconds between power-on and input switch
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


ROUTES = {"/on": tv_on, "/off": tv_off, "/status": tv_status, "/source": tv_source}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        action = ROUTES.get(self.path.rstrip("/") or "/")
        if not action:
            body = b"piCEC: use /on, /off, /status or /source\n"
            self.send_response(404)
        else:
            with lock:
                try:
                    rc, out = action()
                except Exception as e:  # e.g. cec-ctl timeout
                    rc, out = 1, repr(e)
            last = out.splitlines()[-1] if out else ""
            log.info("%s from %s -> %s %s", self.path, self.client_address[0],
                     "ok" if rc == 0 else f"error rc={rc}", last)
            body = (("ok" if rc == 0 else "error") + "\n" + out + "\n").encode()
            self.send_response(200 if rc == 0 else 500)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # we log ourselves
        pass


if __name__ == "__main__":
    setup()
    ThreadingHTTPServer(("0.0.0.0", int(CONF["PORT"])), Handler).serve_forever()
