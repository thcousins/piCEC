# piCEC

Use a TV as a Mac monitor, and have it behave like one: the TV goes to standby when the Mac turns its display off, and comes back on, on the Mac's input, when the display wakes.

Macs don't speak HDMI-CEC, the standard TVs use to switch each other on and off. piCEC adds it with a Raspberry Pi plugged into a **spare HDMI port** on the TV. The Mac's own HDMI cable isn't touched, so picture quality is unaffected.

```
 Mac ──HDMI 1─────────────────────────▶ TV
  │                                     ▲
  │ "display off/on"                    │ HDMI-CEC: Standby / Image View On / Active Source
  ▼                                     │
 display watcher ──USB (or network)──▶ Raspberry Pi ──HDMI 2──┘
```

- **On the Mac**, a small service keeps a USB connection open to the Pi. When the display goes to sleep (idle timeout, hot corner, sleep), it tells the Pi to turn the TV off. While the TV is in standby, it wakes it as soon as you press a key or move the mouse.
- **The Pi tells the Mac** whenever the TV goes on or to standby, including from the TV's own remote, so the Mac always knows.
- **On the Pi**, a small service turns that into CEC commands:
  - **off:** "Standby"
  - **on:** "Image View On", then "Active Source" for the Mac's HDMI port, so the TV always comes up on the Mac
- CEC has separate **on** and **off** commands, unlike an IR remote's power toggle, so it can never switch the TV the wrong way.

It works with most TVs that support HDMI-CEC, which manufacturers often brand: Samsung *Anynet+*, LG *SimpLink*, Sony *Bravia Sync*, Philips *EasyLink*, Panasonic *VIERA Link*, Hisense *CEC Control*. Tested with a Hisense 43A6BG. Computer monitors almost never support CEC; this is for TVs.

## What you need

- A Raspberry Pi with HDMI. A **Pi Zero W** is plenty; any Pi with Wi-Fi or Ethernet works.
- An HDMI cable to a **spare HDMI input** on the TV (mini-HDMI to HDMI for a Pi Zero).
- **Power for the Pi from anything except the TV.** A TV cuts power to its USB ports in standby, so the Pi couldn't switch it back on.
- **A USB cable from the Pi to the Mac.** The automatic switching uses it; the network is only a backup for the `picec` command. On a Pi Zero, use the port marked **USB**, not PWR, and a cable that carries data, not a charge-only one. This one cable powers the Pi and gives a direct connection that doesn't depend on Wi-Fi. It's best when the Mac stays on, because the Pi restarts whenever the Mac does. Any USB port works: tested on a Mac Studio's rear Thunderbolt ports, and through a dock. USB needs a Pi with a USB device ("OTG") port: Zero, Zero W, Zero 2 W, 4 or 5.
- The Pi and the Mac on the same network. It's used for setup, and as the backup route if USB isn't connected.
- On the TV: **CEC switched on**, plus any "auto power on" option for devices.
- A Mac running macOS 12 (Monterey) or later.

## Quick install

Install the Pi first, then the Mac. Both use the same command: it works out which machine it's on.

```bash
curl -fsSL https://raw.githubusercontent.com/thcousins/piCEC/main/install.sh | bash
```

**To update** either machine, run the same command again. Your settings are kept. On a Mac with piCEC 1.5 or earlier, it replaces the old Python watcher and its system service by itself.

Both sides install as services that **start automatically**: a systemd service on the Pi, and a launch agent on the Mac that starts when you log in. The Mac connects to the Pi as soon as it's plugged in, and asks it whether the TV is on.

### 1. Raspberry Pi

1. In **Raspberry Pi Imager**, flash **Raspberry Pi OS Lite**. In its settings:
   - set a hostname, e.g. `tvpi`
   - create a user
   - turn on **SSH**
   - add your **Wi-Fi**
2. Plug the Pi's HDMI into a **spare input** on the TV, and power the Pi (not from the TV's USB port). Wait a minute for it to boot.
3. On the TV, make sure **CEC** is switched on. It's often under Settings → System, or Inputs / HDMI & CEC.
4. From your Mac's Terminal, log in to the Pi:
   ```bash
   ssh <your-user>@tvpi.local
   ```
5. Run the installer:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/thcousins/piCEC/main/install.sh | bash
   ```
   It shows which HDMI input the Pi is on, then asks which input the **Mac** uses. Your answer is saved to `/etc/picec.conf` and the service starts.

   It also asks whether to **enable the USB connection**. The default is yes on a Pi Zero. If you say yes, it tells you to reboot (`sudo reboot`) at the end. After that, connect the Pi's **USB** data port to the Mac. `picec usb` on the Pi shows whether USB is enabled.
6. Test it:
   ```bash
   picec off      # TV goes to standby
   picec on       # TV comes back on, showing the Mac
   ```
   Then type `exit` to log out of the Pi.

### 2. Mac

1. Open **Terminal** on the Mac and run:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/thcousins/piCEC/main/install.sh | bash
   ```
2. When asked, enter your **Mac password**. That's the only question.
3. It finishes by asking the Pi for the TV's status. If that works, you're done.
4. **Try it:** turn the display off, for example with a hot corner set to **Put Display to Sleep**. The TV goes to standby straight away. Move the mouse or press a key and it comes back on straight away.

What gets installed:

| What | Where |
|---|---|
| `picec` command | `/usr/local/bin/picec` |
| Display watcher | `/usr/local/lib/picec/picec-watch` |
| Launch agent | `~/Library/LaunchAgents/com.picec.displaywatch.plist` |
| Settings | `/usr/local/etc/picec.conf` |
| Log | `/Library/Logs/piCEC.log` |

To watch it working: `tail -f /Library/Logs/piCEC.log`

> **Why not a .pkg installer?** A macOS installer package that opens without security warnings needs a paid Apple Developer ID to sign it. Files downloaded with `curl` in Terminal aren't flagged by Gatekeeper, so the one-line command installs cleanly with no warnings.

## Web page

The Pi serves a page at **`http://tvpi.local:8080`** (use your Pi's hostname). Open it from any device on your network.

- **TV:** whether it's on or in standby, which input it's showing, and what last changed it. There are buttons to turn it on, off, or switch it to the computer, and **Ask the TV** for the TV's own answer.

  The Pi doesn't poll the TV for this. It keeps track from its own commands, and from messages the TV sends by itself: it announces when it goes to standby, when it's turned on with its remote, and when its input changes. (This is also why the status is reliable on TVs like Hisense, which still answer "on" when asked during quick-start standby.) The page only reads what the Pi already knows, and only refreshes while it's visible.
- **Connection to the computer:** whether the USB cable is connected, and when the computer last sent a command over USB or the network.
- **HDMI:** which inputs the computer and the Pi are on, and a scan of every device on the HDMI-CEC bus.
- **Settings:** the computer's HDMI input, the delay before switching input, the name shown on the TV, and whether to switch back to the computer when the Pi restarts. Changes apply immediately and are saved to `/etc/picec.conf`.
- **Recent activity:** the latest commands and whether they worked.

The page has no login: anyone on your network can use it. To turn it off, set `WEB_UI=0` in `/etc/picec.conf` and restart the service. The computer's plain-text API keeps working either way.

## Commands

**Mac:** `picec on | off | status | source | tvstate`

**Pi:** `picec on | off | status | source | scan | usb | log`

- `status` on the Mac also shows the route it used: "(via USB)" or "(via network)".
- `source` switches the TV to the Mac's input without powering anything.
- `tvstate` shows what the Pi knows about the TV (on or standby), without contacting the TV.
- `scan` lists every device on the CEC bus with its address. Useful to find the right port, especially behind an AV receiver.
- `log` shows the Pi service's recent log.

## Settings

**Pi: `/etc/picec.conf`.** Most of these can be changed on the web page. If you edit the file directly, restart afterwards with `sudo systemctl restart picec`.

| Setting | Default | Meaning |
|---|---|---|
| `SOURCE_PHYS_ADDR` | `1.0.0.0` | The Mac's HDMI input as a CEC address: HDMI 1 = `1.0.0.0`, HDMI 2 = `2.0.0.0`… Behind an AV receiver it may be e.g. `1.1.0.0` (see `picec scan`). Empty means never switch inputs. |
| `SWITCH_DELAY` | `3` | Seconds between power-on and switching input. |
| `PORT` | `8080` | Web service port. |
| `CEC_DEVICE` | `/dev/cec0` | CEC device. |
| `OSD_NAME` | `piCEC` | Name the TV may show for the Pi. |
| `USB_SERIAL` | `/dev/ttyGS0` | The USB connection to the computer. Empty means network only. |
| `WEB_UI` | `1` | Serve the web page. `0` to turn it off. |
| `RESTORE_SOURCE_ON_START` | `1` | When the Pi (re)starts and the TV is on, switch the TV back to the computer, in case it jumped to the Pi's input. `0` to disable. |

**Mac: `/usr/local/etc/picec.conf`.** Changes apply immediately.

| Setting | Meaning |
|---|---|
| `USB` | `auto` (default): use USB if the Pi is plugged into this Mac. `off`: network only, for the `picec` command. |
| `PI_URL` | The Pi's network address, used by the `picec` command only if USB isn't available. Defaults to `http://tvpi.local:8080`: change it if your Pi has another hostname. Set `PI_URL=""` to never use the network. |

## Troubleshooting

| Problem | Check |
|---|---|
| `picec on/off` on the Pi does nothing | CEC is enabled on the TV. `picec scan` should list the TV (`0.0.0.0`) and the Pi. If `/dev/cec0` is missing, check the HDMI cable. |
| TV ignores standby | Some TVs only obey standby once an "active source" has been announced. piCEC does this automatically when `SOURCE_PHYS_ADDR` is set. |
| TV comes on but on the Pi's input | Set `SOURCE_PHYS_ADDR` to the Mac's port. Try `picec source` to test. |
| Nothing happens when the display turns off | The log should show `WATCH display asleep - turning TV off`. If not, check the watcher is running: `launchctl print gui/$(id -u)/com.picec.displaywatch \| grep state`. Test detection with `/usr/local/lib/picec/picec-watch --test` (stop the agent first with `launchctl bootout gui/$(id -u)/com.picec.displaywatch`, and re-run the installer afterwards). |
| `WATCH` lines, then `error piCEC USB not connected` | The watcher only uses USB. Check the log for `USB connected`, and see the "via network" row below. |
| Nothing in the log after updating the Mac | The watcher may not have started. Start it yourself (no `sudo`): `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.picec.displaywatch.plist`. It also starts by itself when you next log in. |
| The TV wakes on a key press or click, but not a mouse move | The log says which input woke the TV, e.g. `input (mouse move)`. If moves never show up, macOS isn't receiving them while the display is asleep. This happens with some Bluetooth mice, and no software can see them. |
| `picec status` says "via network" though the Pi is plugged in by USB | On the Pi, `picec usb` should say it's on. If not, re-run the installer, answer yes to USB, and reboot. Check the cable is in the Pi's **USB** port (not PWR) and carries data: charge-only cables are common. On the Mac, `ioreg -p IOUSB -w0 | grep piCEC` should list the device, and `ls /dev/cu.usbmodem*` its serial port. |
| USB commands time out (or even `echo hi > /dev/cu.usbmodem…` hangs), though the web page says "USB connected" | macOS's serial port for that USB socket is jammed. This happened with piCEC 1.2: the Pi's service wasn't running, so nothing read the Mac's commands, and macOS waited indefinitely to send them. It can affect one socket but not others, and it can persist after the Pi is replugged. **Fix:** plug the Pi into a different USB port, or leave it unplugged for a while, or restart the Mac. Current versions discard unsent data and time out, so this shouldn't recur. Meanwhile the Mac uses the network automatically. |
| The web page says "Not listening to the TV" | The service couldn't start `cec-ctl --monitor`, which needs the `CAP_NET_ADMIN` permission given in `picec.service`. Re-run the installer to update the service file. Until then, the status only updates from piCEC's own commands. |
| The Pi log says `g_serial: couldn't find an available UDC` | The boot setting for USB device mode is missing. Re-run the installer (it adds `dtoverlay=dwc2,dr_mode=peripheral` under `[all]` in `/boot/firmware/config.txt`) and reboot. `ls /sys/class/udc` should then list a device. |
| The TV switches to the Pi's input when the Pi restarts | The installer adds `hdmi_ignore_cec_init=1` to the boot config to stop the Pi announcing itself at boot (reboot to apply), and the service switches the TV back to the computer when it starts. |
| The Pi was already in USB gadget mode for something else | piCEC adds `dtoverlay=dwc2` and loads `g_serial`. If another gadget (e.g. `g_ether` in `cmdline.txt`) is configured, remove it first, or answer no to USB. |

### Why the Mac side works this way

- **It waits to be told, instead of checking.** macOS announces display sleep to every app in your login session (NSWorkspace's "screens did sleep"). This is the same notification [Hammerspoon](https://github.com/Hammerspoon/hammerspoon)'s `hs.caffeinate.watcher` uses. The Pi sends "event tv on" / "event tv standby" over USB whenever the TV changes. Nothing runs in between.
- **Only while the TV is in standby does it check anything:** the time since the last key press or mouse move (`HIDIdleTime`), twice a second, read in-process. Each check takes microseconds.
- **It wakes the TV on input, not on macOS's "screens did wake".** While the TV is in standby, macOS often has no screen to wake, or turns the display on and straight back off a second later. So for 30 seconds after waking the TV, a display sleep only counts if the display is still asleep at the end.
- **It owns the USB connection.** Only one program can use it at a time, so `picec` commands from Terminal go through the watcher (via `/tmp/picec.sock`). It finds the Pi's serial port with IOKit plug-in notifications, so plugging the Pi in is noticed at once.
- **It runs as a launch agent, as you.** macOS only sends display notifications to programs in a login session, so it starts when you log in, not at boot. It's a small compiled program with no dependencies, built from `mac/picec_watch.swift`. GitHub builds it for every change (for Apple Silicon and Intel) and publishes it as a release named after the exact source, `watch-<hash>`. The installer downloads the one matching the copy it's installing. If there isn't one, it builds it on your Mac instead, which needs Apple's Command Line Tools (`xcode-select --install`).
- **It can only react to input macOS receives.** It watches two counters: the time since any key press or mouse event (`HIDIdleTime`), and the window server's time since the mouse last moved, because the first one can miss mouse moves while the display is asleep. The log says which one woke the TV. If a mouse doesn't wake the Mac's display, it won't wake the TV either.

## Uninstall

On each machine:

```bash
curl -fsSL https://raw.githubusercontent.com/thcousins/piCEC/main/install.sh | bash -s -- --uninstall
```

Both keep their settings file, in case you reinstall.

## Credits

The Mac's display watcher listens for display sleep the way [Hammerspoon](https://github.com/Hammerspoon/hammerspoon)'s `hs.caffeinate.watcher` does (MIT licence). It's written from scratch for piCEC, but Hammerspoon showed the approach.

## Licence

MIT
