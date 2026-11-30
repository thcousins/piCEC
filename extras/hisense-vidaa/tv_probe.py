"""Try every login style vidaa-control knows and report which the TV accepts.

Run with the TV ON. Doesn't change anything on the TV or save anything.
Set VIDAA_AUTH in /usr/local/etc/picec.conf to the style that's ACCEPTED.
"""
import logging
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tv_common import TV_MAC, make_tv  # noqa: E402
from vidaa.config import TokenStorage  # noqa: E402
from vidaa.protocol import AuthMethod  # noqa: E402

logging.basicConfig(level=logging.CRITICAL)  # keep output to our summary
tmp = TokenStorage(Path(tempfile.mkdtemp()) / "probe.json")  # throwaway

for method in (AuthMethod.MODERN, AuthMethod.MIDDLE, AuthMethod.LEGACY):
    for mac in (TV_MAC.upper(), TV_MAC.lower()):
        tv = make_tv(storage=tmp, auth=method, mac=mac)
        ok = tv.connect(timeout=5, try_fallback=False)
        if ok:
            tv.disconnect()
        print(f"{'ACCEPTED' if ok else 'rejected'}  {method.name:7} mac={mac}", flush=True)
