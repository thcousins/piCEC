"""piCEC watcher (Mac): keep the TV in step with the Mac's display.

  - It keeps the USB connection to the Pi open. The Pi tells it whenever the
    TV goes on or to standby ("event tv on" / "event tv standby"), whatever
    did it: piCEC, the TV's remote, or the TV's own timer.
  - When the display goes to sleep (idle timeout, hot corner, sleep), macOS's
    WindowServer logs "Broadcast: Did Sleep". The watcher waits on that with
    `log stream`, and tells the Pi "off". Nothing runs in between.
  - While the TV is in standby, it checks twice a second for a key press or
    mouse move (HIDIdleTime), and on any input tells the Pi "on".
  - `picec` commands from Terminal reach the Pi through it, over the local
    socket /tmp/picec.sock: only one program can use the USB connection.

Just after a wake, macOS can turn the display off again because the TV isn't
up yet. A display sleep within WAKE_GRACE seconds of "on" is only acted on if
the display is still asleep once the grace period is over.

Runs as a root launch daemon (see mac/install.sh).

  --test   print what it sees, without switching the TV
"""
import os
import queue
import re
import select
import socketserver
import subprocess
import sys
import termios
import threading
import time
import tty
from datetime import datetime

WAKE_GRACE = 30     # seconds after "on" before a display sleep counts
INPUT_POLL = 0.5    # seconds between input checks while the TV is in standby
REPLY_TIMEOUT = 20  # seconds to wait for the Pi to answer a command
SOCKET = os.environ.get("PICEC_SOCKET", "/tmp/picec.sock")
PRODUCT = "piCEC"   # the Pi's USB device name
IDLE = re.compile(r'"HIDIdleTime" = (\d+)')
DISPLAY_EVENTS = ["/usr/bin/log", "stream", "--style", "compact", "--predicate",
                  'process == "WindowServer" AND eventMessage CONTAINS "Broadcast: Did"']


def say(msg):
    # stdout goes to the log file (see the launch daemon plist)
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} WATCH {msg}", flush=True)


def idle_seconds():
    """Seconds since the last key press or mouse move, or None."""
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-d", "4", "-k", "HIDIdleTime"],
                             capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return None
    m = IDLE.search(out)
    return int(m.group(1)) / 1e9 if m else None


def find_port():
    """The /dev/cu.* serial port of the USB device named "piCEC", or None.

    In the `ioreg` USB tree a serial port is listed after the USB device it
    belongs to, so the nearest device line above it is its owner. Only that
    port is ever opened (opening, say, an Arduino's port resets it).
    """
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-r", "-c", "IOUSBHostDevice", "-l", "-w0"],
                             capture_output=True, text=True, timeout=10).stdout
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


class Watcher:
    """The on/off decisions. `send(command)` returns the Pi's reply line;
    `later(seconds, fn)` runs fn later. Both are passed in so it can be tested."""

    def __init__(self, send, later, clock=time.monotonic):
        self.send = send
        self.later = later
        self.clock = clock
        self.tv = None              # "on" / "standby", as the Pi reports it
        self.display = "wake"       # "wake" / "sleep", from WindowServer
        self.woke_at = float("-inf")
        self.recheck_pending = False
        self.standby = threading.Event()  # set while the TV is in standby
        self.command_lock = threading.Lock()

    def tv_is(self, state):
        if state == self.tv:
            return
        self.tv = state
        say(f"TV is {state}")
        if state == "standby":
            self.standby.set()
        else:
            self.standby.clear()

    def display_is(self, state):
        self.display = state
        if state == "sleep":
            self.display_slept()

    def display_slept(self):
        left = self.woke_at + WAKE_GRACE - self.clock()
        if left > 0:
            if not self.recheck_pending:
                self.recheck_pending = True
                self.later(left, self.grace_over)
            return
        if self.tv == "standby":
            return
        say("display asleep - turning TV off")
        self.command("off")

    def grace_over(self):
        self.recheck_pending = False
        if self.display == "sleep":
            self.display_slept()

    def input_seen(self, idle_before):
        if self.tv != "standby":
            return
        say(f"input after {idle_before:.0f}s idle - turning TV on")
        self.command("on")

    def command(self, name):
        """Send on/off (or anything else) to the Pi; returns its reply line."""
        with self.command_lock:
            if name == "on":
                self.woke_at = self.clock()
            reply = self.send(name)
        ok = reply.startswith("ok")
        if name in ("on", "off"):
            say(f"piCEC {name}: {'ok (USB)' if ok else reply}")
            if ok:
                self.tv_is("on" if name == "on" else "standby")
        return reply


class PiLink:
    """The USB serial connection to the Pi: one command at a time, one reply
    line each, plus "event ..." lines the Pi sends by itself."""

    def __init__(self, on_event, on_connect):
        self.on_event = on_event
        self.on_connect = on_connect
        self.fd = None
        self.replies = queue.Queue()
        self.send_lock = threading.Lock()

    def request(self, command):
        with self.send_lock:
            fd = self.fd
            if fd is None:
                return "error piCEC USB not connected"
            while not self.replies.empty():
                self.replies.get_nowait()
            try:
                os.write(fd, (command + "\n").encode())
            except BlockingIOError:
                return "error the Pi isn't reading USB"
            except OSError as e:
                return f"error USB: {e}"
            try:
                return self.replies.get(timeout=REPLY_TIMEOUT) or "error USB disconnected"
            except queue.Empty:
                return "error no answer over USB"

    def run(self):
        announced = False
        while True:
            port = find_port()
            if not port:
                if not announced:
                    say("waiting for the Pi on USB")
                    announced = True
                time.sleep(5)
                continue
            try:
                fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
                termios.tcflush(fd, termios.TCIOFLUSH)  # anything stale
                tty.setraw(fd, termios.TCSANOW)
            except (OSError, termios.error) as e:
                say(f"couldn't open {port}: {e}")
                time.sleep(5)
                continue
            announced = False
            self.fd = fd
            say(f"USB connected ({port})")
            threading.Thread(target=self.on_connect, daemon=True).start()
            try:
                self.read_lines(fd, port)
            except OSError as e:
                say(f"USB disconnected ({e})")
            finally:
                self.fd = None
                self.replies.put(None)  # wake anyone waiting for a reply
                try:
                    # Unsent data would otherwise make close() wait for ever
                    termios.tcflush(fd, termios.TCIOFLUSH)
                except termios.error:
                    pass
                os.close(fd)
            time.sleep(5)

    def read_lines(self, fd, port):
        buf = b""
        while True:
            ready, _, _ = select.select([fd], [], [], 60)
            if not ready:
                if not os.path.exists(port):
                    raise OSError("unplugged")
                continue
            try:
                chunk = os.read(fd, 1024)
            except BlockingIOError:
                continue
            if not chunk:
                raise OSError("closed")
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode(errors="replace").strip()
                if line.startswith("event "):
                    self.on_event(line[6:])
                elif line:
                    self.replies.put(line)


def display_loop(watcher):
    """Follow WindowServer's display sleep/wake announcements."""
    while True:
        p = subprocess.Popen(DISPLAY_EVENTS, stdout=subprocess.PIPE, text=True)
        for line in p.stdout:
            if "Broadcast: Did Sleep" in line:
                watcher.display_is("sleep")
            elif "Broadcast: Did Wake" in line:
                watcher.display_is("wake")
        say(f"display log stopped (exit {p.wait()}) - restarting")
        time.sleep(5)


def input_loop(watcher):
    """While the TV is in standby, wake it on any key press or mouse move."""
    while True:
        watcher.standby.wait()
        before = idle_seconds()  # input before this moment doesn't count
        while watcher.tv == "standby":
            time.sleep(INPUT_POLL)
            idle = idle_seconds()
            if idle is None:
                continue
            # Idle time only grows until there's input, which resets it.
            if before is not None and idle < before:
                watcher.input_seen(before)
            before = idle


class CommandHandler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(5)
        try:
            name = self.rfile.readline().decode(errors="replace").strip().lower()
        except OSError:
            return
        if name:
            reply = self.server.watcher.command(name)
            self.wfile.write((reply + "\n").encode())


def serve_commands(watcher):
    try:
        os.unlink(SOCKET)
    except FileNotFoundError:
        pass
    server = socketserver.ThreadingUnixStreamServer(SOCKET, CommandHandler)
    server.daemon_threads = True
    server.watcher = watcher
    os.chmod(SOCKET, 0o666)  # so `picec` works without sudo
    server.serve_forever()


def main():
    test = "--test" in sys.argv
    holder = {}

    def send(command):
        if test and command in ("on", "off"):
            return "ok (test: not sent)"
        return holder["pi"].request(command)

    def later(seconds, fn):
        t = threading.Timer(seconds, fn)
        t.daemon = True
        t.start()

    watcher = Watcher(send, later)

    def on_event(event):
        if event.startswith("tv "):
            watcher.tv_is(event[3:])

    def on_connect():
        reply = holder["pi"].request("tvstate")
        if reply.startswith("ok tv: "):
            watcher.tv_is(reply[7:])
        else:
            say(f"couldn't ask the Pi about the TV ({reply}) - update the Pi")

    holder["pi"] = PiLink(on_event, on_connect)
    say("started" + (" (test mode: the TV won't be switched)" if test else ""))
    threading.Thread(target=holder["pi"].run, daemon=True).start()
    threading.Thread(target=display_loop, args=(watcher,), daemon=True).start()
    threading.Thread(target=input_loop, args=(watcher,), daemon=True).start()
    if test:
        while True:
            time.sleep(3600)
    serve_commands(watcher)


if __name__ == "__main__":
    main()
