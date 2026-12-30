#!/usr/bin/env python3
"""Smoke: the daily report from the as-run log — Build 2026.1121.1.

Built on a real AsRunLog in a temp folder: every item is written through
``begin``/``end`` exactly as the app writes it, then read back through the
report. Nothing in this suite touches the player or the operator's log:

  1. a day's items, airtime and per-kind counts are right
  2. music and talk (mic) are separated
  3. unique artists/titles, top artists by play count, and repeats
  4. skipped items are counted as skipped, not as "cut short"
  5. the CSV has a header and one row per item
  6. a day with nothing in it, a missing log and an empty folder all report
     zeros instead of raising
"""

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(tempfile.mkdtemp(prefix="freq_daily_report_smoke_"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + (f" — {detail}" if detail else ""))


import asrun as asrun_mod        # noqa: E402
import daily_report              # noqa: E402

LOG_DIR = Path("asrun")
log = asrun_mod.AsRunLog()
log.configure(enabled=True, folder=str(LOG_DIR))


def air(kind, title, artist="", seconds=180.0, why="natural", skip_end=False):
    item_id = log.begin(kind, title=title, artist=artist, duration=seconds)
    if not skip_end:
        log.end(item_id, why, actual_duration=seconds)
    return item_id


# ── the day ─────────────────────────────────────────────────────────
air("music", "Track One", "Nova", 200.0)
air("music", "Track Two", "Nova", 150.0)
air("music", "Track One", "Nova", 200.0)          # the repeat
air("jingle", "Station ID", "", 8.0)
air("mic", "Morning talk", "", 95.0)
air("music", "Other Song", "Kline", 120.0, why="skipped")

report = daily_report.build_report(log)
check("the report belongs to today's day",
      bool(report["date"]) and report["exists"], str(report["date"]))
check("it counts every item",
      report["items"] == 6, str(report["items"]))
check("airtime is the sum of what played",
      abs(report["aired_seconds"] - (200 + 150 + 200 + 8 + 95 + 120)) < 0.01,
      str(report["aired_seconds"]))
check("per-kind counts are right",
      report["by_kind"].get("music") == 4
      and report["by_kind"].get("jingle") == 1
      and report["by_kind"].get("mic") == 1, str(report["by_kind"]))

# ── music vs talk ───────────────────────────────────────────────────
check("music and talk are separated",
      report["music_items"] == 4 and report["talk_items"] == 1
      and abs(report["talk_seconds"] - 95.0) < 0.01,
      f"{report['music_items']} music · {report['talk_items']} mic")

# ── artists / titles / repeats ──────────────────────────────────────
# Track One ×2, Track Two, Station ID, Morning talk, Other Song.
check("unique artists and titles are counted",
      report["unique_artists"] == 2 and report["unique_titles"] == 5,
      f"{report['unique_artists']} artists · {report['unique_titles']} titles")
top = report["top_artists"]
check("the most played artist leads",
      top and top[0]["artist"] == "Nova" and top[0]["plays"] == 3, str(top[:2]))
check("a song played twice is listed as a repeat",
      any(r["title"] == "Track One" and r["plays"] == 2
          for r in report["repeats"]), str(report["repeats"]))

# ── endings ─────────────────────────────────────────────────────────
check("a skipped song is counted as skipped",
      report["skipped"] == 1, str(report["skipped"]))

# ── CSV ─────────────────────────────────────────────────────────────
text = daily_report.to_csv(report)
lines = [ln for ln in text.splitlines() if ln.strip()]
check("the CSV has a header and one row per item",
      lines[0].startswith("seq,start,end,kind")
      and len(lines) == 1 + report["items"], f"{len(lines)} lines")
check("the CSV carries the titles",
      "Track One" in text and "Station ID" in text, "titles present")

# ── empty / missing ─────────────────────────────────────────────────
empty = daily_report.build_report(log, "1999-01-01")
check("a day with nothing in it reports zeros",
      empty["items"] == 0 and empty["aired_seconds"] == 0
      and empty["top_artists"] == [], str(empty["items"]))
check("an empty day still draws (no exception)", empty["rows"] == [])
check("a missing log reports zeros instead of raising",
      daily_report.build_report(None)["items"] == 0)

never = asrun_mod.AsRunLog()
never.configure(enabled=True, folder=str(Path("empty_asrun")))
check("a folder with no files reports zeros",
      daily_report.build_report(never)["items"] == 0)

# ── Summary ─────────────────────────────────────────────────────────
passed = sum(1 for _n, ok, _d in RESULTS if ok)
total = len(RESULTS)
print(f"\n{passed}/{total} checks passed")
if passed != total:
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  FAILED: {name} — {detail}")
raise SystemExit(0 if passed == total else 1)
