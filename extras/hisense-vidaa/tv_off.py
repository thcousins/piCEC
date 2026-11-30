"""Turn a Hisense VIDAA TV off over the network, never on.

Asks the TV for its state and only presses POWER if it reports it's on -
the TV's power key is a toggle.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tv_common import STANDBY, connect, get_statetype, setup_log  # noqa: E402

log = setup_log("tv_off")

tv = connect(log, max_wait=15)
if not tv:
    log.error("Sleep: could not connect to the TV.")
    sys.exit(1)

statetype = get_statetype(tv, timeout=3)
if statetype and statetype != STANDBY:
    log.info("Sleep: TV is on (%s) - sending POWER.", statetype)
    tv.send_key("KEY_POWER")
elif statetype:
    log.info("Sleep: TV already in standby - nothing to do.")
else:
    log.warning("Sleep: couldn't read TV state - doing nothing to be safe.")

tv.disconnect()
