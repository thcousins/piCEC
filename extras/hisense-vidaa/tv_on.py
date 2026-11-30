"""Turn a Hisense VIDAA TV on over the network, never off.

Waits (up to 90s) for the TV to be reachable, asks it for its state, and only
presses POWER if it reports standby - the TV's power key is a toggle.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tv_common import STANDBY, connect, get_statetype, setup_log  # noqa: E402

log = setup_log("tv_on")

tv = connect(log, max_wait=90)
if not tv:
    log.error("Wake: could not connect to the TV.")
    sys.exit(1)

statetype = get_statetype(tv)
if statetype == STANDBY:
    log.info("Wake: TV is in standby - sending POWER.")
    tv.send_key("KEY_POWER")
elif statetype:
    log.info("Wake: TV already on (%s) - nothing to do.", statetype)
else:
    log.warning("Wake: couldn't read TV state - doing nothing to be safe.")

tv.disconnect()
