"""piCEC display watcher (Mac): switch the TV to match the Mac's display.

It has two modes, and only ever does one cheap check at a time:

  TV on   Every few seconds, ask macOS whether the display is on (powerd holds
          a "Prevent sleep while display is on" assertion exactly while it is).
          When the display has gone to sleep - idle timeout, hot corner, sleep -
          run `picec off`. Also read the idle time once a second: when you come
          back after a pause, ask the Pi once whether the TV is still on (it may
          have been turned off with its remote) and wake it if not.
  TV off  Twice a second, read how long since the last key press or mouse move
          (HIDIdleTime). As soon as there's any input, run `picec on`.

Waking on input rather than on macOS's own "display on" matters: while the TV
is in standby macOS often turns the display on and straight back off again (it
can't find a screen), so "display on" alone is not a reliable signal.

After `picec on`, a grace period gives the TV time to come up before the
display state counts again. If the display is still asleep after that, the TV
goes back to standby and the next input tries again.

Runs as a root launch daemon (see mac/install.sh): macOS's Local Network
privacy blocks per-user background processes from reaching the Pi, but not root.

Sync at start: when the watcher starts (after a reboot, or an update), it
waits for the Pi to be reachable - the Pi may be booting too, e.g. when it's
powered by the Mac's USB - then makes the TV match the display. Set
SYNC_AT_START=0 in /usr/local/etc/picec.conf to turn this off.

  --test   print what it sees and would do, without switching the TV
"""
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ON_TICK = 1        # seconds between idle checks while the TV is on
ON_POLL = 3        # seconds between display checks while the TV is on
RETURN_IDLE = 5    # a pause this long, then input, counts as coming back
OFF_POLL = 0.5     # seconds between input checks while the TV is off
OFF_CHECKS = 2     # display must read asleep this many checks in a row
WAKE_GRACE = 60    # seconds after `picec on` before the display state counts
SYNC_WAIT_SECONDS = 300  # how long to wait for the Pi at start
COMMAND_LIMIT = 120      # seconds; a command should never take this long
PICEC = "/usr/local/bin/picec"
CONF_FILE = Path("/usr/local/etc/picec.conf")
DISPLAY_ON_ASSERTION = "Prevent sleep while display is on"
IDLE = re.compile(r'"HIDIdleTime" = (\d+)')
TV_STATE = re.compile(r"tv: (\w+)")


def say(msg):
    # stdout goes to the log file (see the launch daemon plist)
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} WATCH {msg}", flush=True)


def display_on():
    """True if the display is on, False if asleep, None if we couldn't tell."""
    try:
        out = subprocess.run(["/usr/bin/pmset", "-g", "assertions"],
                             capture_output=True, text=True, timeout=10).stdout
    except Exception as e:
        say(f"couldn't read power assertions: {e}")
        return None
    return DISPLAY_ON_ASSERTION in out


def idle_seconds():
    """Seconds since the last key press or mouse move, or None."""
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-d", "4", "-k", "HIDIdleTime"],
                             capture_output=True, text=True, timeout=10).stdout
    except Exception as e:
        say(f"couldn't read idle time: {e}")
        return None
    m = IDLE.search(out)
    return int(m.group(1)) / 1e9 if m else None


def tv_state():
    """What the Pi knows about the TV: "on", "standby", or None."""
    try:
        out = subprocess.run([PICEC, "tvstate"], capture_output=True, text=True,
                             timeout=30, start_new_session=True).stdout
    except Exception as e:
        say(f"couldn't ask the Pi about the TV: {e}")
        return None
    m = TV_STATE.search(out)
    return m.group(1) if m else None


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


def picec(state):
    """Run `picec on|off`, but never let it stall the watcher."""
    p = subprocess.Popen([PICEC, state], start_new_session=True)
    try:
        p.wait(timeout=COMMAND_LIMIT)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        say(f"picec {state} took over {COMMAND_LIMIT}s - stopped it")


class Watcher:
    """The on/off logic, with the checks passed in so it can be tested."""

    def __init__(self, display_on, idle_seconds, send, tv_state=lambda: None,
                 clock=time.monotonic):
        self.display_on = display_on
        self.idle_seconds = idle_seconds
        self.send = send
        self.tv_state = tv_state
        self.next_display_check = 0.0
        self.clock = clock
        self.tv = None          # what we last told the TV: "on" / "off"
        self.grace_until = 0.0
        self.asleep_checks = 0
        self.last_idle = None

    def set_tv(self, state, why):
        say(f"{why} - turning TV {state}")
        self.send(state)
        self.tv = state
        self.asleep_checks = 0
        if state == "on":
            self.grace_until = self.clock() + WAKE_GRACE
        else:
            # Input before this moment (e.g. moving into a hot corner) mustn't
            # count as a wake.
            self.last_idle = self.idle_seconds()

    def step(self):
        """One check. Returns how long to wait before the next one."""
        if self.tv == "on":
            now = self.clock()
            idle, before = self.idle_seconds(), self.last_idle
            if idle is not None:
                self.last_idle = idle
            if now < self.grace_until:
                return ON_TICK
            came_back = (idle is not None and before is not None
                         and idle < before and before >= RETURN_IDLE)
            if came_back and self.tv_state() == "standby":
                self.set_tv("on", f"input after {before:.0f}s idle, TV was in standby")
                return ON_TICK
            if now < self.next_display_check:
                return ON_TICK
            self.next_display_check = now + ON_POLL
            on = self.display_on()
            if on is None or on:
                self.asleep_checks = 0
                return ON_TICK
            self.asleep_checks += 1
            if self.asleep_checks >= OFF_CHECKS:
                self.set_tv("off", "display asleep")
                return OFF_POLL
            return ON_TICK

        # TV off: wake on any input. Idle time only ever grows until there's
        # input, which resets it to zero.
        idle = self.idle_seconds()
        if idle is None:
            return OFF_POLL
        if self.last_idle is not None and idle < self.last_idle:
            self.set_tv("on", f"input after {self.last_idle:.0f}s idle")
            return ON_TICK
        self.last_idle = idle
        return OFF_POLL


def wait_for_pi():
    """Wait for the Pi to answer. True if it did."""
    quiet = dict(os.environ, PICEC_QUIET="1")  # don't log each failed attempt
    deadline = time.time() + SYNC_WAIT_SECONDS
    while True:
        r = subprocess.run([PICEC, "status"], env=quiet,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r.returncode == 0:
            return True
        if time.time() > deadline:
            return False
        time.sleep(5)


def main():
    test = "--test" in sys.argv

    def send(state):
        if not test:
            picec(state)

    w = Watcher(display_on, idle_seconds, send, tv_state)
    on, idle = display_on(), idle_seconds()
    say(f"started; display {'on' if on else 'asleep'}, idle {idle}s")
    if on is False and idle is not None and idle < 10:
        say(f"warning: display reads as asleep while in use - is the "
            f"'{DISPLAY_ON_ASSERTION}' assertion missing on this macOS?")

    state = "on" if on is not False else "off"
    if test:
        w.tv = state
        w.last_idle = idle
    elif conf_value("SYNC_AT_START", "1") == "1":
        if wait_for_pi():
            w.set_tv(state, f"sync at start: display is {state}")
        else:
            say(f"sync at start: Pi not reachable after {SYNC_WAIT_SECONDS}s - skipped")
            w.tv, w.last_idle = state, idle
    else:
        w.tv, w.last_idle = state, idle

    while True:
        time.sleep(w.step())


if __name__ == "__main__":
    main()
