#!/usr/bin/env python3
"""piCEC server: switches a TV over HDMI-CEC on request. Runs on the Raspberry Pi.

Listens two ways, both running the same commands:
  - HTTP on the network (port 8080 by default):
      /              web page: TV controls, connection status, settings
      GET /on, /off, /status, /source     plain-text API used by the computer
  - USB serial (when the Pi is plugged into the computer as a USB gadget):
    one command per line ("on", "off", "status", "source", "tvstate", "ping"),
    answered with one line starting "ok" or "error". The Pi also sends
    "event tv on" / "event tv standby" whenever the TV's power changes.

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
import select
import shlex
import socket
import subprocess
import threading
import time
import tty
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "1.5"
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
INFO = {"pi_phys_addr": None, "monitor": "starting"}
# What piCEC knows about the TV, kept up to date from piCEC's own commands and
# from messages the TV sends by itself (see monitor_loop) - so nothing needs to
# poll the TV. "reported" is the TV's own answer the last time it was asked;
# some TVs (e.g. Hisense) answer "on" during quick-start standby, so a reported
# "on" never overrides a known standby.
TV = {"power": None, "input": None, "since": None, "how": None, "changed": None,
      "reported": None, "reported_at": None}


def hdmi_label(addr):
    if not addr:
        return "?"
    m = re.fullmatch(r"([1-9a-f])\.0\.0\.0", addr)
    name = f"HDMI {int(m.group(1), 16)}" if m else addr
    if addr == source():
        name += " (computer)"
    elif addr == INFO["pi_phys_addr"]:
        name += " (this Pi)"
    return name


def tv_event(power=None, input=None, how="", record=True):
    """Update what we know about the TV; optionally add it to Recent activity."""
    power_changed = bool(power and power != TV["power"])
    input_changed = bool(input and input != TV["input"])
    if power_changed:
        TV["power"], TV["since"] = power, time.time()
        usb_notify(f"event tv {power}")
    if input_changed:
        TV["input"] = input
    if power_changed or input_changed:
        TV["how"], TV["changed"] = how, time.time()
        if record:
            detail = how + (f", now showing {hdmi_label(input)}" if input_changed else "")
            log.info("TV %s", detail)
            EVENTS.appendleft({"time": time.time(), "command": "TV", "via": "tv",
                               "ok": True, "detail": detail})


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
           "ping": lambda: (0, "piCEC"),
           # What the Pi knows about the TV, from listening - no CEC traffic.
           # The Mac asks this when you come back to it, in case the TV was
           # turned off with its remote.
           "tvstate": lambda: (0, f"tv: {TV['power'] or 'unknown'}")}
QUIET = ("ping", "tvstate")  # answered instantly, not shown in Recent activity


def run(name, via, quiet=False):
    """Run a command by name. Returns (ok, output).
    via: "usb", "network (ip)", "web (ip)" or "startup". quiet: don't record it."""
    action = ACTIONS.get(name)
    if not action:
        return False, f"unknown command '{name}' (use on, off, status, source)"
    if name not in QUIET and not CEC_READY.wait(timeout=20):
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
    if ok and name == "on":
        tv_event(power="on", input=source() or None, how=f"Turned on by piCEC ({route})", record=False)
    elif ok and name == "off":
        tv_event(power="standby", how=f"Turned off by piCEC ({route})", record=False)
    elif ok and name == "source":
        tv_event(input=source(), how=f"Switched to the computer by piCEC ({route})", record=False)
    elif ok and name == "status":
        m = re.search(r"pwr-state:\s*(.+?)\s*\(", out)
        if m:
            TV["reported"], TV["reported_at"] = m.group(1), time.time()
            if m.group(1) == "standby" or TV["power"] is None:
                tv_event(power="on" if m.group(1) == "on" else "standby",
                         how="Reported by the TV", record=False)
    if name not in QUIET and not quiet:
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
    """Everything the web page shows. Doesn't contact the TV."""
    usb, usb_note = usb_state()
    tv = dict(TV)
    tv["input_label"] = hdmi_label(TV["input"]) if TV["input"] else None
    return {
        "version": VERSION,
        "hostname": socket.gethostname(),
        "uptime": time.time() - STARTED,
        "now": time.time(),
        "tv": tv,
        "monitor": INFO["monitor"],
        "usb": {"state": usb, "note": usb_note},
        "last_seen": LAST_SEEN,
        "hdmi": {"pi": INFO["pi_phys_addr"], "computer": source()},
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
#
# The computer sends one command per line and gets one reply line ("ok ..." or
# "error ..."). The Pi also sends "event tv on" / "event tv standby" by itself
# whenever the TV's power changes - from piCEC, the TV's remote or its timer -
# so the computer always knows, without asking.

USB = {"fd": None}
usb_write_lock = threading.Lock()


def usb_write(line):
    """Send one line to the computer, unless it isn't reading (never block)."""
    with usb_write_lock:
        fd = USB["fd"]
        if fd is None:
            return
        try:
            _, writable, _ = select.select([], [fd], [], 0)
            if writable:
                os.write(fd, (line + "\n").encode())
        except OSError:
            pass


def usb_notify(line):
    log.info("USB: %s", line)
    usb_write(line)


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
            USB["fd"] = fd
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
                    usb_write(f"{'ok' if ok else 'error'} {last}")
        except OSError as e:
            log.warning("USB serial error (%s) - retrying in 5s", e)
            time.sleep(5)
        finally:
            USB["fd"] = None
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


# --- Listening to the TV -------------------------------------------------------

HEADER = re.compile(r"^(Received|Transmitted) (?:from|by) (.+?) to (.+?) \((\d+) to (\d+)\): (\w+)")
PARAM = re.compile(r"^\s+([\w-]+): (\S+)")


def handle_tv_message(msg, params):
    """React to a message the TV sent by itself."""
    if msg == "STANDBY":
        tv_event(power="standby", how="Went to standby (TV remote or its own timer)")
    elif msg == "USER_CONTROL_PRESSED" and params.get("ui-cmd") in ("power-on-function", "power"):
        tv_event(power="on", how="Turned on with the TV's remote")
    elif msg == "SET_STREAM_PATH" and "phys-addr" in params:
        tv_event(power="on", input=params["phys-addr"], how="Input changed on the TV")
    elif msg == "ROUTING_CHANGE" and "new-phys-addr" in params:
        tv_event(power="on", input=params["new-phys-addr"], how="Input changed on the TV")
    elif msg == "REPORT_POWER_STATUS" and params.get("pwr-state") == "standby":
        tv_event(power="standby", how="Reported by the TV")


def monitor_loop():
    """Follow CEC traffic (like `cec-ctl --monitor`) and track the TV's state.
    Needs CAP_NET_ADMIN (granted in picec.service)."""
    while True:
        cmd = ["stdbuf", "-oL", "cec-ctl", "-d", DEV, "-s", "--monitor"]
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        except OSError as e:
            INFO["monitor"] = f"unavailable ({e})"
            log.warning("Can't listen to the TV: %s", e)
            return
        INFO["monitor"] = "listening"
        log.info("Listening for messages from the TV")
        current, params = None, {}
        for line in p.stdout:
            h = HEADER.match(line)
            if h:
                direction, src = h.group(1), int(h.group(4))
                current, params = None, {}
                if direction == "Received" and src == 0:  # from the TV
                    current = h.group(6)
                    if not line.rstrip().endswith(":"):  # no parameters follow
                        handle_tv_message(current, {})
                        current = None
                continue
            m = PARAM.match(line)
            if m and current:
                params[m.group(1)] = m.group(2)
                handle_tv_message(current, params)
        rc = p.wait()
        INFO["monitor"] = f"stopped (exit {rc})"
        log.warning("Listening to the TV stopped (exit %s) - restarting in 10s", rc)
        time.sleep(10)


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
    threading.Thread(target=monitor_loop, daemon=True).start()
    if source() and CONF["RESTORE_SOURCE_ON_START"] == "1":
        restore_source()
    else:
        run("status", "startup", quiet=True)  # learn the TV's state once


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", int(CONF["PORT"])), Handler)
    log.info("piCEC %s listening on port %s", VERSION, CONF["PORT"])
    threading.Thread(target=start_cec, daemon=True).start()
    if CONF["USB_SERIAL"]:
        threading.Thread(target=serial_loop, args=(CONF["USB_SERIAL"],), daemon=True).start()
    server.serve_forever()
