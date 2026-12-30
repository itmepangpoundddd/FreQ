#!/usr/bin/env python3
"""Run the network studio screen against demo data, for a look in a browser.

    python _preview_studio_web_1121.py            # http://127.0.0.1:5099/studio

Starts the real LiveLAN server with a stand-in app, so the page can be opened
and checked without touching the operator's queue, audio or second Tk loop.
Ctrl+C stops it.
"""

import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from livelan import LiveLAN  # noqa: E402

HOST, PORT = "127.0.0.1", 5099


def _demo_asrun():
    """A few as-run rows so the report page has something to draw."""
    import asrun as asrun_mod

    log = asrun_mod.AsRunLog()
    log.configure(enabled=True, folder=tempfile.mkdtemp(prefix="freq_demo_asrun_"))
    for kind, title, artist, seconds, why in (
            ("music", "Midnight Drive", "Nova Kline", 254.0, "natural"),
            ("jingle", "Station ID", "", 8.0, "natural"),
            ("music", "Sunset Boulevard", "The Coastline", 221.0, "natural"),
            ("mic", "Morning link", "", 64.0, "natural"),
            ("music", "Midnight Drive", "Nova Kline", 254.0, "skipped")):
        item = log.begin(kind, title=title, artist=artist, duration=seconds)
        log.end(item, why, actual_duration=seconds)
    return log


class DemoApp:
    """What the page sees: one song airing, one queued, a live meter."""

    def __init__(self):
        self.asrun = _demo_asrun()

    def _studio_state(self):
        return {
            "title": "Midnight Drive (Extended Mix)",
            "artist": "Nova Kline  ·  Synthwave",
            "position": 96.0, "duration": 254.0,
            "on_air": True, "status": "ON AIR", "live": False,
            "next_title": "Sunset Boulevard",
            "next_sub": "The Coastline  ·  03:41",
            "levels": (0.62, 0.55),
        }


if __name__ == "__main__":
    lan = LiveLAN(app_instance=DemoApp(), host=HOST, port=PORT)
    print(f"studio screen: http://{HOST}:{PORT}/studio")
    print(f"api          : http://{HOST}:{PORT}/api/studio")
    print(f"report       : http://{HOST}:{PORT}/report")
    lan.flask_app.run(host=HOST, port=PORT, debug=False, use_reloader=False)
