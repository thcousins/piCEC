"""One-off pairing with a Hisense VIDAA TV. Run with the TV ON.

Shows a PIN on the TV, and saves the login to ~/.config/vidaa/tokens.json.
The login renews itself on use; re-run this if it ever expires.
"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tv_common import TOKENS, TV_IP, make_tv  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
TOKENS.parent.mkdir(parents=True, exist_ok=True)

tv = make_tv()
print(f"Connecting to {TV_IP}...")
if not tv.connect(timeout=10):
    sys.exit("Could not connect to the TV. Check VIDAA_TV_IP, and try tv_probe.py "
             "to check the login style (VIDAA_AUTH).")

tv.start_pairing()
pin = input("A PIN should be on the TV now. Enter it (or q to cancel): ").strip()
if pin.lower() == "q":
    tv.disconnect()
    sys.exit("Cancelled.")

if tv.authenticate(pin):
    print(f"Paired. Login saved to {TOKENS}")
    state = tv.get_state(timeout=5)
    print("TV state:", state.get("statetype") if state else "unknown")
    tv.disconnect()
else:
    tv.disconnect()
    sys.exit("Pairing failed. Check the PIN and try again.")
