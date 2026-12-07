# Changelog

The Pi's version is shown at the top of its web page, and logged at start-up (`picec log | grep listening`).

## 1.6
Update **the Mac** only.

- **Mac: the display watcher is now a small compiled Swift program**, `picec-watch`, instead of a Python script. It hears about display sleep straight from macOS (NSWorkspace's "screens did sleep", the approach Hammerspoon's `hs.caffeinate.watcher` uses), instead of reading WindowServer's log through `log stream`. The TV goes to standby the moment the display sleeps.
- **Mac: lighter while the TV is in standby.** The key-press and mouse check reads the idle time in-process, instead of running `ioreg` twice a second.
- **Mac: the Pi is noticed as soon as it's plugged in**, via IOKit plug-in notifications, instead of a check every 5 seconds. Also checked again when the Mac wakes from sleep.
- **Mac: moving the mouse wakes the TV**, not just clicking. While the display is asleep, macOS's idle counter often ignores mouse moves (notably from Bluetooth mice), so the watcher also reads the window server's mouse-move counter.
- **Mac: the TV goes to standby when the Mac goes to sleep**, even if the display didn't sleep first.
- **Mac: runs as a launch agent in your login session**, not a root launch daemon, because macOS only sends display notifications to programs in a login session. The installer removes the old daemon and its Python script. Python is no longer needed on the Mac.
- **Mac: nothing to install first.** GitHub builds the watcher (Apple Silicon and Intel) and the installer downloads it. Only if there's no ready-built one does it compile it, which needs the Command Line Tools.
- **Mac installer: no questions** apart from your password. It no longer asks for the Pi's address: the watcher finds the Pi over USB, and the network address (`PI_URL`, default `tvpi.local`) is only a backup for the `picec` command. Set `PICEC_PI_HOST` before installing, or edit `/usr/local/etc/picec.conf`, if your Pi has another hostname.

## 1.5
Update **both the Pi and the Mac**.

- **The Pi tells the Mac when the TV changes.** It sends `event tv on` / `event tv standby` over USB whenever the TV's power changes: from piCEC, the TV's remote, or its own timer. New `tvstate` command answers from what the Pi already knows, without contacting the TV.
- **Mac: a new watcher that waits to be told instead of checking.** It keeps the USB connection open, waits for macOS's "display did sleep" announcement (via `log stream`), and then turns the TV off. While the TV is in standby, it wakes it as soon as you press a key or move the mouse. Nothing runs while the TV is on.
- **Fixed:** the TV sometimes didn't wake. While the TV was in standby, macOS often turned the display on and straight back off a second later. The old watcher acted on the last event, so it sent "off".
- **Fixed:** after the TV was turned off with its remote, nothing woke it again.
- **Fixed:** the old watcher read the whole power log every 3 seconds, about 6 seconds of CPU each time on a Mac with a long log.
- **Mac:** the automatic switching now needs the USB connection. `picec` commands from Terminal go through the watcher, and only use the network (`PI_URL`) if USB isn't available. `SYNC_AT_START` and `usb.py` are gone.
- **Installers:** fixed running them as `bash mac/install.sh` (they re-ran themselves under sudo by a path that no longer existed).

## 1.4
- **Pi:** tracks the TV's state by listening, instead of asking. It follows piCEC's own commands plus messages the TV sends by itself: `STANDBY` when it goes off, the remote's power-on, and `SET_STREAM_PATH` / `ROUTING_CHANGE` when its input changes. A TV answering "on" never overrides a known standby.
- **Pi web page:** no longer contacts the TV. It reads the Pi's state, and only refreshes while visible. Shows the TV's current input and what last changed it. TV events appear in Recent activity. New **Ask the TV** button for the TV's own answer.
- **Pi service:** gets `CAP_NET_ADMIN`, so it can run `cec-ctl --monitor`.

## 1.3.2
- **Pi web page:** the TV card shows the last on/off piCEC sent, as well as the TV's own CEC power report. Some TVs (e.g. Hisense) keep reporting "on" during quick-start standby, so after an "off" the page shows "Off", and notes what the TV reports.

## 1.3.1
- **Pi:** fixed the service failing to start (`status=217/USER`). 1.2 created a group named `picec`, which clashed with the user systemd creates for the service. The group is now `picec-conf`, and the installer removes the old one.
- **Mac:** a stuck USB serial port can no longer stall the display watcher. Unsent data is discarded before closing, USB has a hard time limit, and the watcher stops any command that runs over 2 minutes.

## 1.3
- **Pi:** the web page and API start immediately. CEC setup happens in the background, and commands wait for it, or explain why it isn't ready.
- **Pi installer:** waits for the service to answer, instead of a fixed 3 seconds.

## 1.2
- **Pi:** web page at `http://<pi>:8080` with TV controls, connection status, HDMI scan, settings and recent activity.

## 1.1
- **USB connection.** The Pi runs as a USB serial gadget named `piCEC`. The Mac tries USB first, then the network.
- **Mac:** sync at start. After a reboot, the Mac waits for the Pi, then sets the TV to match the display.
- **Pi:** `hdmi_ignore_cec_init=1`, so the TV doesn't jump to the Pi's input when the Pi boots. The service also switches the TV back to the computer when it starts.
- **Installers:** one-line install for both machines. Questions are asked before `sudo`, so they work with `curl | bash`.
- Fixed USB gadget setup on current Raspberry Pi OS. The installer had mistaken the CM5's `dtoverlay=dwc2,dr_mode=host` line for its own.
- Removed the Hisense VIDAA network add-on. piCEC only ever talks to the Pi, and the Pi talks to the TV over HDMI-CEC.

## 1.0
- First version. The Mac's display watcher (a root launch daemon) tells the Pi to switch the TV over HDMI-CEC, via HTTP.
