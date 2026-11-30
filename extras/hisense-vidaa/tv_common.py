"""Shared code for the Hisense VIDAA network fallback (tv_on.py / tv_off.py).

Talks to the TV's own control service (MQTT on port 36669, the protocol the
Hisense phone app uses) via the vidaa-control library. Settings are read from
/usr/local/etc/picec.conf: VIDAA_TV_IP, VIDAA_TV_MAC and optionally VIDAA_AUTH
(MODERN, MIDDLE or LEGACY - find the right one with tv_probe.py).
"""
import logging
import shlex
import socket
import sys
import time
from pathlib import Path

from vidaa import VidaaTV
from vidaa.config import TokenStorage
from vidaa.protocol import AuthMethod

CONF_FILE = Path("/usr/local/etc/picec.conf")


def load_conf():
    conf = {}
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
TV_IP = CONF.get("VIDAA_TV_IP", "")
TV_MAC = CONF.get("VIDAA_TV_MAC", "").upper()
AUTH = getattr(AuthMethod, CONF.get("VIDAA_AUTH", "MODERN").upper(), AuthMethod.MODERN)
TV_PORT = 36669
TOKENS = Path.home() / ".config" / "vidaa" / "tokens.json"
LOG = Path(CONF.get("LOG", "/Library/Logs/piCEC.log"))
STANDBY = "fake_sleep_0"

if not TV_IP or not TV_MAC:
    sys.exit(f"Set VIDAA_TV_IP and VIDAA_TV_MAC in {CONF_FILE} "
             "(or run extras/hisense-vidaa/install.sh).")


def setup_log(name):
    handlers = []
    try:
        handlers.append(logging.FileHandler(LOG))
    except OSError:
        pass
    if sys.stderr.isatty():  # also show it when run from Terminal
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s vidaa %(message)s",
                        handlers=handlers or [logging.StreamHandler()])
    return logging.getLogger(name)


def make_tv(storage=None, auth=None, mac=None):
    return VidaaTV(
        host=TV_IP,
        mac_address=mac or TV_MAC,
        use_dynamic_auth=True,
        auth_method=auth or AUTH,
        auto_detect_protocol=False,  # the library's guess was wrong for at least one Hisense firmware
        storage=storage or TokenStorage(TOKENS),
    )


def wait_for_tv(log, max_wait):
    """Wait until the TV's control port accepts a TCP connection, logging the
    real network error (e.g. 'No route to host') if it doesn't."""
    start = time.time()
    last_err = None
    while True:
        s = socket.socket()
        s.settimeout(3)
        try:
            s.connect((TV_IP, TV_PORT))
            if time.time() - start > 1:
                log.info("TV reachable after %.0fs.", time.time() - start)
            return True
        except OSError as e:
            err = f"{type(e).__name__}: {e}"
            if err != last_err:
                log.info("TV not reachable yet (%s)", err)
                last_err = err
        finally:
            s.close()
        if time.time() - start > max_wait:
            log.error("TV still not reachable after %ds (%s).", max_wait, last_err)
            return False
        time.sleep(2)


def connect(log, max_wait=90, attempts=3):
    """Return a connected VidaaTV, or None."""
    if not wait_for_tv(log, max_wait):
        return None
    for attempt in range(attempts):
        tv = make_tv()
        if tv.connect(timeout=8, try_fallback=False):
            return tv
        log.info("Login attempt %d failed.", attempt + 1)
        time.sleep(2)
    log.error("TV is reachable but refused the login. Try re-pairing: tv_pair.py")
    return None


def get_statetype(tv, timeout=5):
    state = tv.get_state(timeout=timeout)
    return state.get("statetype") if state else None
