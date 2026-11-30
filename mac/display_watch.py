"""piCEC display watcher (Mac): switch the TV to match the Mac's display.

macOS records every display power change in its power log as
"Display is turned off" / "Display is turned on". This polls that log every
few seconds and, on a change, runs `picec off` or `picec on`. Only the newest
event counts, and commands never run in parallel.

This covers every way the display turns off or on: idle timeout, hot corner,
full sleep and wake, and unlock tools such as BLEUnlock.

Runs as a root launch daemon (see mac/install.sh): macOS's Local Network
privacy blocks per-user background processes from reaching the Pi, but not root.

  --test   print the events it sees, without switching the TV
"""
import re
import subprocess
import sys
import time
from datetime import datetime

POLL_SECONDS = 3
PICEC = "/usr/local/bin/picec"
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


# Start from whatever the latest event is now, so we don't act on old history.
seen = last_display_event()
say(f"started; latest display event: {seen}")

while True:
    time.sleep(POLL_SECONDS)
    event = last_display_event()
    if not event or event == seen:
        continue
    seen = event
    stamp, state = event
    say(f"display turned {state} at {stamp}")
    if not TEST:
        subprocess.run([PICEC, state])  # waits for it to finish before checking again
