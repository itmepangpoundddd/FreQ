#!/usr/bin/env python3
"""Smoke: the Studio Display on the network — Build 2026.1121.1.

The control-room screen is no longer only a desktop window: any browser in
the building can open it. Driven through the real LiveLAN Flask app (the
same instance the 📱 button starts), with a stand-in for the operator's
window so no audio device or second Tk loop is needed:

  1. /studio answers with the big-screen page (and tells browsers not to cache)
  2. /api/studio carries the same snapshot the desktop window shows — the
     station's own name, the song on air, the next song, ON AIR and levels
  3. the clock is the server's, in HH:MM:SS
  4. levels come out as two numbers (or null), never a broken shape
  5. the screen is READ-ONLY: GET only, no playback route, player untouched
  6. a snapshot that raises, a missing app or an off-air station still serve
     a sane page instead of a 500
  7. the view follows the station: change the snapshot, refetch, see it
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(tempfile.mkdtemp(prefix="freq_studio_web_smoke_"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + (f" — {detail}" if detail else ""))


import livelan as livelan_mod      # noqa: E402
import studio_display as studio_mod  # noqa: E402
from livelan import LiveLAN        # noqa: E402

# Keep the operator's real studio_prefs.json out of this run.
PREFS = Path("studio_prefs_test.json")
studio_mod.studio_prefs_path = lambda: PREFS
studio_mod.save_studio_prefs({"station": "SocieticsTV Radio"})


class FakePlayer:
    """Stands in for the audio engine: any call at all is a red flag."""

    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def _recorded(*args, **kwargs):
            self.calls.append(name)
            return None
        return _recorded


class FakeApp:
    def __init__(self, state=None):
        self.audio_player = FakePlayer()
        self._state = dict(state or {})
        self.raise_in_state = False

    def _studio_state(self):
        if self.raise_in_state:
            raise RuntimeError("boom")
        return dict(self._state)


BASE_STATE = {
    "title": "Midnight Drive", "artist": "Nova Kline", "position": 96.0,
    "duration": 254.0, "on_air": True, "status": "ON AIR",
    "next_title": "Sunset Boulevard", "next_sub": "The Coastline  ·  03:41",
    "levels": (0.5, 0.25), "live": False,
}

app = FakeApp(BASE_STATE)
lan = LiveLAN(app_instance=app, host="127.0.0.1", port=0)
client = lan.flask_app.test_client()

# ── 1. the page ─────────────────────────────────────────────────────
page = client.get("/studio")
html = page.get_data(as_text=True)
check("/studio serves a page", page.status_code == 200, str(page.status_code))
check("it is HTML", "text/html" in page.headers.get("Content-Type", ""),
      page.headers.get("Content-Type", ""))
check("the page is the studio screen",
      "ON AIR" in html and "/api/studio" in html and "NEXT UP" not in html,
      "big-screen markup present")
check("the page is never cached (it is live)",
      page.headers.get("Cache-Control") == "no-store",
      str(page.headers.get("Cache-Control")))

# ── 2. the snapshot ─────────────────────────────────────────────────
resp = client.get("/api/studio")
data = json.loads(resp.get_data(as_text=True))
check("/api/studio answers with JSON",
      resp.status_code == 200 and isinstance(data, dict), str(resp.status_code))
check("it carries the station's own name",
      data.get("station") == "SocieticsTV Radio", str(data.get("station")))
check("it carries what is on air",
      data.get("title") == "Midnight Drive" and data.get("artist") == "Nova Kline"
      and data.get("on_air") is True, f"{data.get('title')!r} / {data.get('on_air')}")
check("it carries the next song",
      data.get("next_title") == "Sunset Boulevard"
      and "03:41" in str(data.get("next_sub")), str(data.get("next_title")))
check("it reports the status line the window shows",
      data.get("status") == "ON AIR", str(data.get("status")))
check("the API is not cached either",
      resp.headers.get("Cache-Control") == "no-store",
      str(resp.headers.get("Cache-Control")))

# ── 3. clock ────────────────────────────────────────────────────────
clock = str(data.get("clock") or "")
check("the clock is the server's, in HH:MM:SS",
      len(clock) == 8 and clock.count(":") == 2, clock)

# ── 4. levels ───────────────────────────────────────────────────────
check("levels arrive as two numbers",
      data.get("levels") == [0.5, 0.25], str(data.get("levels")))
app._state["levels"] = None
check("no measurement → null, not a broken shape",
      json.loads(client.get("/api/studio").get_data(as_text=True)).get("levels") is None)
app._state["levels"] = "nonsense"
check("garbage levels do not break the screen",
      json.loads(client.get("/api/studio").get_data(as_text=True)).get("levels") is None)
app._state["levels"] = (0.5, 0.25)

# ── 5. read-only ────────────────────────────────────────────────────
for _ in range(3):
    client.get("/studio")
    client.get("/api/studio")
check("the screen never touches the player", not app.audio_player.calls,
      str(app.audio_player.calls[:3]))
post = client.post("/api/studio")
check("there is no way to control the station from the studio URL",
      post.status_code == 405, str(post.status_code))

# ── 6. failures still serve a screen ────────────────────────────────
app.raise_in_state = True
resp = client.get("/api/studio")
broken = json.loads(resp.get_data(as_text=True))
check("a broken snapshot still answers 200 with defaults",
      resp.status_code == 200 and broken.get("title") == ""
      and broken.get("on_air") is False, str(resp.status_code))
app.raise_in_state = False

lonely = LiveLAN(app_instance=None, host="127.0.0.1", port=0).flask_app.test_client()
none_data = json.loads(lonely.get("/api/studio").get_data(as_text=True))
check("a server with no app still serves the page",
      lonely.get("/studio").status_code == 200
      and none_data.get("on_air") is False
      and none_data.get("station") == "SocieticsTV Radio",
      str(none_data.get("station")))

app._state = {"on_air": False, "status": "STANDBY", "title": "", "next_title": "—"}
off = json.loads(client.get("/api/studio").get_data(as_text=True))
check("an off-air station reports itself off air",
      off.get("on_air") is False and off.get("status") == "STANDBY",
      str(off.get("status")))

# ── 7. it follows the station ───────────────────────────────────────
app._state = {"title": "Track Two", "artist": "Second Artist",
              "duration": 120.0, "position": 60.0, "on_air": True,
              "status": "ON AIR", "next_title": "Track Three",
              "next_sub": "Third Artist", "levels": (0.9, 0.8)}
followed = json.loads(client.get("/api/studio").get_data(as_text=True))
check("a changed snapshot shows on the next fetch",
      followed.get("title") == "Track Two"
      and followed.get("next_title") == "Track Three"
      and followed.get("levels") == [0.9, 0.8], str(followed.get("title")))

# ── 8. the station logo on the page ─────────────────────────────────
check("no logo → the API says so",
      json.loads(client.get("/api/studio").get_data(as_text=True))
      .get("logo") is False, "logo=false")
check("and there is no picture to fetch",
      client.get("/studio/logo").status_code == 404,
      str(client.get("/studio/logo").status_code))

from PIL import Image as _Image    # noqa: E402

_Image.new("RGBA", (300, 120), (90, 160, 240, 255)).save("studio_logo.png")
studio_mod.save_studio_prefs({"station": "SocieticsTV Radio",
                              "logo": "studio_logo.png"})
check("with a logo the API says so",
      json.loads(client.get("/api/studio").get_data(as_text=True))
      .get("logo") is True, "logo=true")
logo_resp = client.get("/studio/logo")
check("the logo is served from the prefs folder",
      logo_resp.status_code == 200
      and "image" in logo_resp.headers.get("Content-Type", ""),
      f"{logo_resp.status_code} {logo_resp.headers.get('Content-Type')}")
# Windows keeps the file open until the response is closed.
logo_resp.close()
Path("studio_logo.png").unlink()
check("a logo copy that was deleted is a 404, not a crash",
      client.get("/studio/logo").status_code == 404)

# ── 9. the daily report ─────────────────────────────────────────────
empty_report = json.loads(client.get("/api/report").get_data(as_text=True))
check("with no as-run log the report is zeros, not an error",
      empty_report.get("items") == 0, str(empty_report.get("items")))
page = client.get("/report")
check("/report renders as a page",
      page.status_code == 200
      and "text/html" in page.headers.get("Content-Type", ""),
      str(page.status_code))

import asrun as asrun_mod     # noqa: E402

log = asrun_mod.AsRunLog()
log.configure(enabled=True, folder="asrun_web")
item = log.begin("music", title="Track One", artist="Nova", duration=180.0)
log.end(item, "natural", actual_duration=180.0)
app.asrun = log

data = json.loads(client.get("/api/report").get_data(as_text=True))
check("the report counts what aired",
      data.get("items") == 1 and data.get("music_items") == 1
      and data.get("unique_artists") == 1, str(data.get("items")))
page = client.get("/report").get_data(as_text=True)
check("the page names the song and the artist",
      "Track One" in page and "Nova" in page, "row rendered")
# Jinja resolves `report.items` to the dict method — the totals must be a number.
check("the totals show a count, not a Python method",
      "built-in method" not in page and ">1 items<" in page.replace("\n", ""),
      "totals card")
csv_resp = client.get("/report.csv")
check("the CSV downloads with a spreadsheet type and a header",
      "text/csv" in csv_resp.headers.get("Content-Type", "")
      and "attachment" in csv_resp.headers.get("Content-Disposition", "")
      and csv_resp.get_data(as_text=True).startswith("seq,start,end,kind"),
      csv_resp.headers.get("Content-Type", ""))
check("reading the report never touches the player",
      not app.audio_player.calls, str(app.audio_player.calls[:2]))

# ── Summary ─────────────────────────────────────────────────────────
passed = sum(1 for _n, ok, _d in RESULTS if ok)
total = len(RESULTS)
print(f"\n{passed}/{total} checks passed")
if passed != total:
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  FAILED: {name} — {detail}")
raise SystemExit(0 if passed == total else 1)
