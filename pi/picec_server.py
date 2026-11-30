#!/usr/bin/env python3
"""piCEC server: switches a TV over HDMI-CEC on request. Runs on the Raspberry Pi.

Listens two ways, both running the same commands:
  - HTTP on the network (port 8080 by default):
      /              web page: TV controls, connection status, settings
      GET /on, /off, /status, /source     plain-text API used by the computer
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

Settings come from /etc/picec.conf, and can be changed on the web page.
Uses cec-ctl (v4l-utils); no other dependencies beyond Python 3.
"""
import glob
import json
import logging
import os
import re
import shlex
import socket
import subprocess
import threading
import time
import tty
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "1.3.2"
CONF_FILE = Path("/etc/picec.conf")
WEB_PAGE = Path("/usr/local/share/picec/index.html")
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
    "WEB_UI": "1",                  # serve the web page at /
}
# Settings the web page may change (the rest need a restart or are plumbing)
EDITABLE = ("SOURCE_PHYS_ADDR", "SWITCH_DELAY", "RESTORE_SOURCE_ON_START", "OSD_NAME")


def parse_conf(text):
    conf = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        parts = shlex.split(value, comments=True)
        conf[key.strip()] = parts[0] if parts else ""
    return conf


def load_conf():
    conf = dict(DEFAULTS)
    if CONF_FILE.exists():
        conf.update(parse_conf(CONF_FILE.read_text()))
    return conf


CONF = load_conf()
DEV = CONF["CEC_DEVICE"]

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("picec")
lock = threading.Lock()  # one CEC conversation at a time
CEC_READY = threading.Event()  # set once the Pi is registered on the CEC bus
STARTED = time.time()
EVENTS = deque(maxlen=40)                 # recent commands, for the web page
LAST_SEEN = {"usb": None, "network": None}  # when the computer last called, per route
# The last on/off piCEC sent. Shown alongside the TV's own report, because some
# TVs (e.g. Hisense) keep reporting "on" over CEC in their quick-start standby.
LAST_POWER = {"command": None, "time": None, "via": None}
INFO = {"pi_phys_addr": None}


def source():
    return CONF["SOURCE_PHYS_ADDR"]


# --- CEC -------------------------------------------------------------------

def cec(*args, timeout=15):
    r = subprocess.run(["cec-ctl", "-d", DEV, "-s", *args],
                       capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def register():
    """Claim a logical address on the CEC bus as a playback device."""
    rc, out = cec("--playback", "--osd-name", CONF["OSD_NAME"])
    if rc == 0:
        # Without -s, cec-ctl prints adapter info including our physical address
        r = subprocess.run(["cec-ctl", "-d", DEV], capture_output=True, text=True, timeout=10)
        m = re.search(r"Physical Address\s*:\s*([0-9a-f.]+)", r.stdout)
        INFO["pi_phys_addr"] = m.group(1) if m else None
    return rc, out


def setup():
    while True:
        rc, out = register()
        if rc == 0:
            log.info("CEC ready on %s (computer input: %s, this Pi: %s)",
                     DEV, source() or "not set", INFO["pi_phys_addr"])
            CEC_READY.set()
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
    return send("--to", "15", "--active-source", f"phys-addr={source()}")


def tv_on():
    rc, out = send("--to", "0", "--image-view-on")
    if rc == 0 and source():
        time.sleep(float(CONF["SWITCH_DELAY"]))
        rc, out = announce_source()
    return rc, out


def tv_off():
    # Some TVs (e.g. Hisense) only obey Standby once an active source has been
    # announced. The TV is already showing the computer, so nothing visibly changes.
    if source():
        announce_source()
    return send("--to", "0", "--standby")


def tv_status():
    rc, out = send("--to", "0", "--give-device-power-status")
    for line in out.splitlines():
        if "pwr-state" in line:
            return rc, line.strip()
    return 1 if rc == 0 else rc, out[-300:] or "no answer from the TV"


def tv_source():
    if not source():
        return 1, "SOURCE_PHYS_ADDR is not set"
    return announce_source()


def tv_scan():
    return cec("-S", timeout=30)


ACTIONS = {"on": tv_on, "off": tv_off, "status": tv_status, "source": tv_source,
           "ping": lambda: (0, "piCEC")}


def run(name, via, quiet=False):
    """Run a command by name. Returns (ok, output).
    via: "usb", "network (ip)", "web (ip)" or "startup". quiet: don't record it."""
    action = ACTIONS.get(name)
    if not action:
        return False, f"unknown command '{name}' (use on, off, status, source)"
    if name != "ping" and not CEC_READY.wait(timeout=20):
        return False, ("CEC not ready yet - piCEC is still starting, or can't reach the "
                       "TV over HDMI (check the cable, and that CEC is on in the TV's settings)")
    with lock:
        try:
            rc, out = action()
        except Exception as e:  # e.g. cec-ctl timeout
            rc, out = 1, repr(e)
    ok = rc == 0
    route = via.split()[0]
    if route in LAST_SEEN:
        LAST_SEEN[route] = {"time": time.time(), "from": via}
    if ok and name in ("on", "off"):
        LAST_POWER.update(command=name, time=time.time(), via=route)
    if name != "ping" and not quiet:
        last = out.splitlines()[-1].strip() if out else ""
        log.info("%s via %s -> %s %s", name, via, "ok" if ok else f"error rc={rc}", last)
        EVENTS.appendleft({"time": time.time(), "command": name, "via": via,
                           "ok": ok, "detail": last})
    return ok, out


# --- Settings ----------------------------------------------------------------

def validate(key, value):
    value = str(value).strip()
    if key == "SOURCE_PHYS_ADDR":
        if value and not re.fullmatch(r"[0-9a-f]\.[0-9a-f]\.[0-9a-f]\.[0-9a-f]", value):
            raise ValueError("HDMI address must look like 1.0.0.0 (or be empty)")
    elif key == "SWITCH_DELAY":
        if not 0 <= float(value) <= 30:
            raise ValueError("switch delay must be between 0 and 30 seconds")
        value = f"{float(value):g}"
    elif key == "RESTORE_SOURCE_ON_START":
        value = "1" if value in ("1", "true", "True", "on") else "0"
    elif key == "OSD_NAME":
        if not re.fullmatch(r"[ -~]{1,14}", value):
            raise ValueError("name must be 1-14 plain characters")
    return value


def save_settings(changes):
    """Validate, write to /etc/picec.conf (keeping comments) and apply live."""
    clean = {k: validate(k, v) for k, v in changes.items() if k in EDITABLE}
    text = CONF_FILE.read_text() if CONF_FILE.exists() else ""
    lines, done = text.splitlines(), set()
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in clean and not line.lstrip().startswith("#"):
            lines[i] = f"{key}={shlex.quote(clean[key])}"
            done.add(key)
    lines += [f"{k}={shlex.quote(v)}" for k, v in clean.items() if k not in done]
    CONF_FILE.write_text("\n".join(lines) + "\n")  # in place: the file stays root-owned
    old_name = CONF["OSD_NAME"]
    CONF.update(clean)
    if CONF["OSD_NAME"] != old_name:
        with lock:
            register()
    log.info("settings changed via web: %s", clean)
    return clean


# --- Status for the web page ---------------------------------------------------

def usb_state():
    if not CONF["USB_SERIAL"]:
        return "disabled", "USB is turned off in the settings (network only)."
    states = glob.glob("/sys/class/udc/*/state")
    if not states and not os.path.exists(CONF["USB_SERIAL"]):
        return "off", "USB gadget mode isn't enabled. Re-run the installer, answer yes to USB, and reboot."
    try:
        state = Path(states[0]).read_text().strip() if states else "unknown"
    except OSError:
        state = "unknown"
    if state == "configured":
        return "connected", "The computer is connected by USB."
    if state == "not attached":
        return "unplugged", ("No USB data connection. Check the cable is in the Pi's USB port "
                             "(not PWR) and that it's a data cable.")
    return "waiting", f"USB is enabled but not ready (state: {state})."


def state():
    ok, out = run("status", "web", quiet=True)
    m = re.search(r"pwr-state:\s*(.+?)\s*\(", out)
    power = m.group(1) if ok and m else None
    usb, usb_note = usb_state()
    pi_addr = INFO["pi_phys_addr"]
    return {
        "version": VERSION,
        "hostname": socket.gethostname(),
        "uptime": time.time() - STARTED,
        "now": time.time(),
        "tv": {"power": power, "error": None if ok else out, "last_command": LAST_POWER},
        "usb": {"state": usb, "note": usb_note},
        "last_seen": LAST_SEEN,
        "hdmi": {"pi": pi_addr, "computer": source()},
        "settings": {k: CONF[k] for k in EDITABLE},
        "events": list(EVENTS),
    }


# --- HTTP (network) ----------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body, ctype="text/plain; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, code, data):
        self.reply(code, json.dumps(data), "application/json")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html") and CONF["WEB_UI"] == "1":
            try:
                self.reply(200, WEB_PAGE.read_bytes(), "text/html; charset=utf-8")
            except OSError:
                self.reply(500, "web page not installed - re-run the installer\n")
        elif path == "/api/state" and CONF["WEB_UI"] == "1":
            self.reply_json(200, state())
        elif path.strip("/") in ACTIONS and path.strip("/") != "ping":
            # Plain-text API used by the computer
            ok, out = run(path.strip("/"), f"network ({self.client_address[0]})")
            self.reply(200 if ok else 500, ("ok" if ok else "error") + "\n" + out + "\n")
        else:
            self.reply(404, "piCEC: use /on, /off, /status or /source\n")

    def do_POST(self):
        if CONF["WEB_UI"] != "1":
            return self.reply(404, "web page disabled\n")
        path = self.path.split("?")[0]
        who = f"web ({self.client_address[0]})"
        if path.startswith("/api/do/"):
            name = path.rsplit("/", 1)[1]
            if name not in ("on", "off", "source", "status"):
                return self.reply_json(400, {"ok": False, "detail": "unknown command"})
            ok, out = run(name, who)
            return self.reply_json(200, {"ok": ok, "detail": out.splitlines()[-1] if out else ""})
        if path == "/api/scan":
            with lock:
                rc, out = tv_scan()
            return self.reply_json(200, {"ok": rc == 0, "detail": out})
        if path == "/api/settings":
            try:
                length = int(self.headers.get("Content-Length", 0))
                changes = json.loads(self.rfile.read(length) or b"{}")
                saved = save_settings(changes)
            except (ValueError, json.JSONDecodeError) as e:
                return self.reply_json(400, {"ok": False, "detail": str(e)})
            except OSError as e:
                return self.reply_json(500, {"ok": False, "detail": f"couldn't save: {e}"})
            return self.reply_json(200, {"ok": True, "saved": saved})
        self.reply(404, "not found\n")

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
    ok, out = run("status", "startup", quiet=True)
    if ok and "pwr-state: on" in out:
        run("source", "startup")


def start_cec():
    """CEC setup can take a while (or wait for the TV), so it runs in the
    background: the web page and API are available straight away."""
    setup()  # retries until the Pi is registered on the CEC bus
    if source() and CONF["RESTORE_SOURCE_ON_START"] == "1":
        restore_source()


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", int(CONF["PORT"])), Handler)
    log.info("piCEC %s listening on port %s", VERSION, CONF["PORT"])
    threading.Thread(target=start_cec, daemon=True).start()
    if CONF["USB_SERIAL"]:
        threading.Thread(target=serial_loop, args=(CONF["USB_SERIAL"],), daemon=True).start()
    server.serve_forever()
