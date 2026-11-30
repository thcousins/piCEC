"""piCEC display watcher (Mac): switch the TV to match the Mac's display.

macOS records every display power change in its power log as
"Display is turned off" / "Display is turned on". This polls that log every
few seconds and, on a change, runs `picec off` or `picec on`. Only the newest
event counts, and commands never run in parallel.

This covers every way the display turns off or on: idle timeout, hot corner,
full sleep and wake, and unlock tools such as BLEUnlock.

Runs as a root launch daemon (see mac/install.sh): macOS's Local Network
privacy blocks per-user background processes from reaching the Pi, but not root.

Sync at start: when the watcher starts (after a reboot, or an update), it
waits for the Pi to be reachable - the Pi may be booting too, e.g. when it's
powered by the Mac's USB - then makes the TV match the display. Set
SYNC_AT_START=0 in /usr/local/etc/picec.conf to turn this off.

  --test   print the events it sees, without switching the TV
"""
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

POLL_SECONDS = 3
SYNC_WAIT_SECONDS = 300  # how long to wait for the Pi at start
PICEC = "/usr/local/bin/picec"
CONF_FILE = Path("/usr/local/etc/picec.conf")
EVENT = re.compile(r"^(\S+ \S+ \S+)\s+Notification\s+Display is turned (on|off)", re.M)
TEST = "--test" in sys.argv


def say(msg):
    # stdout goes to the log file (see the launch daemon plist)
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} WATCH {msg}", flush=True)


def last_display_event():
    """Return (timestamp, 'on'|'off') of the newest display event, or None."""
    try:
        out = subprocess.run(["/usr/bin/pmset", "-g", "log"],
                             capture_output=True, text=True, timeout=30).stdout
    except Exception as e:
        say(f"couldn't read pmset log: {e}")
        return None
    events = EVENT.findall(out)
    return events[-1] if events else None


def conf_value(key, default):
    try:
        for line in CONF_FILE.read_text().splitlines():
            line = line.strip()
            if line.startswith(key + "="):
                parts = shlex.split(line.partition("=")[2], comments=True)
                return parts[0] if parts else ""
    except OSError:
        pass
    return default


lock = threading.Lock()  # one picec command at a time
seen = None              # newest display event, shared with the sync thread


COMMAND_LIMIT = 120  # seconds; a command should never take this long


def picec(state):
    """Run `picec on|off`, but never let it stall the watcher."""
    with lock:
        p = subprocess.Popen([PICEC, state], start_new_session=True)
        try:
            p.wait(timeout=COMMAND_LIMIT)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            say(f"picec {state} took over {COMMAND_LIMIT}s - stopped it")


def sync_at_start():
    """Wait for the Pi, then make the TV match the display's current state."""
    quiet = dict(os.environ, PICEC_QUIET="1")  # don't log each failed attempt
    deadline = time.time() + SYNC_WAIT_SECONDS
    while True:
        r = subprocess.run([PICEC, "status"], env=quiet,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0:
            break
        if time.time() > deadline:
            say(f"sync at start: Pi not reachable after {SYNC_WAIT_SECONDS}s - skipped")
            return
        time.sleep(5)
    state = seen[1] if seen else "on"  # no record of the display: assume it's on
    say(f"sync at start: Pi reachable, display is {state} - turning TV {state}")
    picec(state)


# Start from whatever the latest event is now, so we don't act on old history.
seen = last_display_event()
say(f"started; latest display event: {seen}")
if not TEST and conf_value("SYNC_AT_START", "1") == "1":
    threading.Thread(target=sync_at_start, daemon=True).start()

while True:
    time.sleep(POLL_SECONDS)
    event = last_display_event()
    if not event or event == seen:
        continue
    seen = event
    stamp, state = event
    say(f"display turned {state} at {stamp}")
    if not TEST:
        picec(state)  # waits for it to finish before checking again
