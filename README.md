# piCEC

Use a TV as a Mac monitor, and have it behave like one: the TV goes to standby when the Mac turns its display off, and comes back on, on the Mac's input, when the display wakes.

Macs don't speak HDMI-CEC, the standard TVs use to switch each other on and off. piCEC adds it with a Raspberry Pi plugged into a **spare HDMI port** on the TV. The Mac's own HDMI cable isn't touched, so picture quality is unaffected.

```
 Mac ──HDMI 1──────────────▶ TV
  │                          ▲
  │ "display off/on"         │ HDMI-CEC: Standby / Image View On / Active Source
  ▼                          │
 display watcher ──HTTP──▶ Raspberry Pi ──HDMI 2──┘
```

- **On the Mac**, a small service watches for the display turning off or on: idle timeout, hot corner, sleep and wake, or unlock tools such as BLEUnlock. It tells the Pi.
- **On the Pi**, a tiny web service turns that into CEC commands:
  - **off:** "Standby"
  - **on:** "Image View On", then "Active Source" for the Mac's HDMI port, so the TV always comes up on the Mac
- CEC has separate **on** and **off** commands, unlike an IR remote's power toggle, so it can never switch the TV the wrong way.

It works with most TVs that support HDMI-CEC, which manufacturers often brand: Samsung *Anynet+*, LG *SimpLink*, Sony *Bravia Sync*, Philips *EasyLink*, Panasonic *VIERA Link*, Hisense *CEC Control*. Tested with a Hisense 43A6BG. Computer monitors almost never support CEC; this is for TVs.

## What you need

- A Raspberry Pi with HDMI. A **Pi Zero W** is plenty; any Pi with Wi-Fi or Ethernet works.
- An HDMI cable to a **spare HDMI input** on the TV (mini-HDMI to HDMI for a Pi Zero).
- **Power for the Pi from anything except the TV.** A TV cuts power to its USB ports in standby, so the Pi couldn't switch it back on. A USB port on the Mac works well if the Mac stays on.
- The Pi and the Mac on the same network.
- On the TV: **CEC switched on**, plus any "auto power on" option for devices.

## Install: Raspberry Pi

1. Flash **Raspberry Pi OS Lite** with Raspberry Pi Imager. In its settings, set the hostname (e.g. `tvpi`), a user, **SSH** and your **Wi-Fi**.
2. Connect the Pi's HDMI to a spare input on the TV, power it up, and SSH in.
3. Install:
   ```bash
   sudo apt install -y git
   git clone https://github.com/thcousins/piCEC.git
   ./piCEC/pi/install.sh
   ```
   It asks which HDMI input the **Mac** is on, saves that to `/etc/picec.conf`, and starts the `picec` service.
4. Test it:
   ```bash
   picec off      # TV goes to standby
   picec on       # TV comes back on, on the Mac's input
   picec status
   ```

To update later: `cd piCEC && git pull && ./pi/install.sh`

## Install: Mac

```bash
git clone https://github.com/thcousins/piCEC.git
cd piCEC
./mac/install.sh
```

It asks for the Pi's address (default `tvpi.local`), saves it to `/usr/local/etc/picec.conf`, and installs:

| What | Where |
|---|---|
| `picec` command | `/usr/local/bin/picec` |
| Display watcher | `/usr/local/lib/picec/display_watch.py` |
| System service | `/Library/LaunchDaemons/com.picec.displaywatch.plist` |
| Log | `/Library/Logs/piCEC.log` |

Test it with a hot corner set to **Put Display to Sleep**: the TV should go to standby, and come back when you move the mouse. Then check:

```bash
tail -f /Library/Logs/piCEC.log
```

To update later: `git pull && ./mac/install.sh`

## Commands

**Mac:** `picec on | off | status | source`

**Pi:** `picec on | off | status | source | scan | log`

- `source` switches the TV to the Mac's input without powering anything.
- `scan` lists every device on the CEC bus with its address. Useful to find the right port, especially behind an AV receiver.
- `log` shows the Pi service's recent log.

## Settings

**Pi: `/etc/picec.conf`.** Restart after editing with `sudo systemctl restart picec`.

| Setting | Default | Meaning |
|---|---|---|
| `SOURCE_PHYS_ADDR` | `1.0.0.0` | The Mac's HDMI input as a CEC address: HDMI 1 = `1.0.0.0`, HDMI 2 = `2.0.0.0`… Behind an AV receiver it may be e.g. `1.1.0.0` (see `picec scan`). Empty means never switch inputs. |
| `SWITCH_DELAY` | `3` | Seconds between power-on and switching input. |
| `PORT` | `8080` | Web service port. |
| `CEC_DEVICE` | `/dev/cec0` | CEC device. |
| `OSD_NAME` | `piCEC` | Name the TV may show for the Pi. |

**Mac: `/usr/local/etc/picec.conf`.** Changes apply immediately.

| Setting | Meaning |
|---|---|
| `PI_URL` | The Pi's address, e.g. `http://tvpi.local:8080`. A fixed IP is more robust than `.local`. |
| `FALLBACK_ON` / `FALLBACK_OFF` | Optional commands to run if the Pi can't be reached. |

## Optional: Hisense VIDAA network fallback

Hisense VIDAA TVs can also be controlled over the network, using the protocol the Hisense phone app uses. `extras/hisense-vidaa` uses that as a backup if the Pi is unreachable. Run it after the Mac install, as yourself (not with sudo):

```bash
./extras/hisense-vidaa/install.sh
```

It installs [vidaa-control](https://github.com/tombabolewski/vidaa-control), asks for the TV's IP and MAC address (TV: Settings → Network → Network Information), and sets `FALLBACK_ON`/`FALLBACK_OFF`. Then, with the TV on, check the login style and pair:

```bash
PY="$HOME/Library/Application Support/pipx/venvs/vidaa-control/bin/python"
"$PY" /usr/local/lib/picec/vidaa/tv_probe.py   # set VIDAA_AUTH to the ACCEPTED style
"$PY" /usr/local/lib/picec/vidaa/tv_pair.py    # enter the PIN shown on the TV
```

Notes:
- The TV's power key is a toggle, so these scripts read the TV's state first and only press it when needed.
- vidaa-control guesses the login style from the firmware version, and got it wrong for the 43A6BG (protocol 3280 needs `MODERN`). That's why the scripts set it explicitly.
- The saved login renews itself on use. Re-pair if it expires after a long time unused.

## Troubleshooting

| Problem | Check |
|---|---|
| `picec on/off` on the Pi does nothing | CEC is enabled on the TV. `picec scan` should list the TV (`0.0.0.0`) and the Pi. If `/dev/cec0` is missing, check the HDMI cable. |
| TV ignores standby | Some TVs only obey standby once an "active source" has been announced. piCEC does this automatically when `SOURCE_PHYS_ADDR` is set. |
| TV comes on but on the Pi's input | Set `SOURCE_PHYS_ADDR` to the Mac's port. Try `picec source` to test. |
| Nothing happens when the display turns off | The log should show `WATCH display turned off`. If not, check the service: `sudo launchctl print system/com.picec.displaywatch \| grep state`. Test detection with `/usr/bin/python3 /usr/local/lib/picec/display_watch.py --test`. |
| `WATCH` lines, then "Pi unreachable" | Check `PI_URL`. `curl http://tvpi.local:8080/status` from Terminal should answer. |
| TV doesn't come on after a long time off | Give the Pi a fixed IP, and use it in `PI_URL`. |

### Why the Mac side works this way

- **It reads the power log (`pmset -g log`) instead of using sleep/wake hooks** such as sleepwatcher. Macs often only turn the display off without sleeping, and sleepwatcher's display hooks never fired on the Mac Studio this was developed on.
- **It runs as a root launch daemon.** macOS's *Local Network* privacy setting silently blocks per-user background processes from reaching devices on the network ("No route to host"), and never asks for permission. Root daemons are exempt.
- **It reacts within about 5–10 seconds**, mostly because macOS writes the display event to its log a few seconds late.

## Uninstall

```bash
./mac/uninstall.sh      # on the Mac
./pi/uninstall.sh       # on the Pi
```

Both keep their settings file, in case you reinstall.

## Licence

MIT
