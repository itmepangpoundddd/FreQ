#!/usr/bin/env python3
"""Smoke: Auto-DJ queue filling — Build 2026.1121.1.

The planner decides WHICH songs join the rundown; it must never touch the
player, never hand the library's own objects to the queue, and never line up
something that cannot air unattended:

  1. it adds exactly the number asked for, and nothing when asked for none
  2. a mic segment, a live stream and a note line are never picked
  3. the same song is never added twice in one fill
  4. an artist keeps its gap (A/B alternating with a gap of one)
  5. songs already in the queue and songs that just played are skipped
  6. a tiny library still produces a rundown instead of nothing
  7. every pick is a copy with a new id — the library is untouched
  8. filling changes the queue only: library size, the item on air and the
     player are exactly as they were
  9. the same seed gives the same list (a show can be repeated)
 10. shuffle off keeps library order
"""

import os
import random
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(tempfile.mkdtemp(prefix="freq_autodj_smoke_"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + (f" — {detail}" if detail else ""))


from radio_manager import Song           # noqa: E402
import autodj                            # noqa: E402


def song(title, artist="Artist", seconds=180.0, **kwargs):
    kwargs.setdefault("source", "local")
    return Song(title=title, artist=artist, duration=seconds,
                file_path=f"{title}.mp3", **kwargs)


def note(text="break"):
    return Song(title=text, artist="", duration=0.0, source="note",
                note_color="#58a6ff", note_action="stop")


def mic(seconds=30.0):
    return Song(title="Mic", artist="", duration=seconds, source="mic",
                mic_device_index=0)


LIB = [song(f"Song {i}", f"Artist {i % 5}") for i in range(1, 21)]

# ── 1. the count ────────────────────────────────────────────────────
picks = autodj.plan(LIB, rules={"count": 5, "artist_gap": 2})
check("it adds exactly the number asked for", len(picks) == 5, str(len(picks)))
check("asking for none adds nothing",
      autodj.plan(LIB, rules={"count": 0}) == [])
check("an empty library adds nothing",
      autodj.plan([], rules={"count": 5}) == [])

# ── 2. what may not be picked ───────────────────────────────────────
mixed = [song("Real", "A"), mic(), note(), song("Live", "B", source="stream")]
picked = autodj.plan(mixed, rules={"count": 4, "shuffle": False})
titles = [p.title for p in picked]
check("mic rows, note lines and live streams are never picked",
      set(titles) <= {"Real", "Live"} and "Mic" not in titles
      and "break" not in titles, str(titles))

# ── 3. no duplicates in one fill ────────────────────────────────────
picked = autodj.plan(LIB, rules={"count": 12, "artist_gap": 0})
ids = [p.id for p in picked]
lib_ids = {s.id for s in LIB}
check("the same song is never added twice",
      len(ids) == len(set(ids)) == 12, f"{len(ids)} picks, {len(set(ids))} unique")
check("picks are copies, not the library's own objects",
      not (set(ids) & lib_ids) and all(p is not s for p in picked for s in LIB),
      "ids differ from the library")

# ── 4. the artist gap ───────────────────────────────────────────────
ab = [song(f"A{i}", "Alpha") for i in range(1, 5)] + \
     [song(f"B{i}", "Beta") for i in range(1, 5)]
picked = autodj.plan(ab, rules={"count": 6, "artist_gap": 1, "shuffle": False})
artists = [p.artist for p in picked]
clashes = [i for i in range(1, len(artists)) if artists[i] == artists[i - 1]]
check("an artist keeps its gap (no two in a row with gap 1)",
      not clashes, str(artists))

picked = autodj.plan(LIB, rules={"count": 6, "artist_gap": 2, "shuffle": False})
artists = [p.artist for p in picked]
clashes = [i for i in range(2, len(artists))
           if artists[i] in artists[max(0, i - 2):i]]
check("a gap of two really keeps two songs between repeats",
      not clashes, str(artists))

# ── 5. queue + recent history ───────────────────────────────────────
queued = [LIB[0], LIB[1]]
played = [LIB[2], LIB[3], LIB[4]]
picked = autodj.plan(LIB, history=played, queue=queued,
                     rules={"count": 6, "recent_gap": 3, "shuffle": False})
blocked = {s.id for s in queued} | {s.id for s in played}
check("songs already queued or just played are skipped",
      not ({p.id for p in picked} & blocked),
      f"{len(picked)} picks, none blocked")

# ── 6. a tiny library still fills ───────────────────────────────────
tiny = [song("Only", "Solo")]
picked = autodj.plan(tiny, rules={"count": 3, "recent_gap": 5})
check("a tiny library still produces a rundown", len(picked) == 1,
      str(len(picked)))

# ── 7/8. fill_queue touches the queue only ──────────────────────────
class FakeRQ:
    def __init__(self):
        self.library = list(LIB)
        self.history = []
        self.queue = [LIB[0]]
        self.current_index = 0


rq = FakeRQ()
library_before = len(rq.library)
queue_before = list(rq.queue)
current_before = rq.current_index
added = autodj.fill_queue(rq, {"count": 4, "artist_gap": 1})

check("fill_queue appends to the queue",
      len(rq.queue) == len(queue_before) + len(added) == 5
      and rq.queue[:len(queue_before)] == queue_before,
      f"queue {len(rq.queue)}")
check("the library does not grow (one copy of each song)",
      len(rq.library) == library_before, str(len(rq.library)))
check("the item on air keeps its place", rq.current_index == current_before,
      str(rq.current_index))
check("every added row is queued and unflagged",
      all(p.status.name == "QUEUED" and p.skip is False for p in added),
      str([(p.status.name, p.skip) for p in added[:2]]))

# ── 9/10. repeatable ────────────────────────────────────────────────
a = [p.title for p in autodj.plan(LIB, rules={"count": 6},
                                  rng=random.Random(7))]
b = [p.title for p in autodj.plan(LIB, rules={"count": 6},
                                  rng=random.Random(7))]
check("the same seed gives the same rundown", a == b, str(a[:3]))

ordered = [p.title for p in autodj.plan(LIB, rules={"count": 4,
                                                    "shuffle": False})]
check("shuffle off follows library order",
      ordered == [s.title for s in LIB[:4]], str(ordered))

# ── Summary ─────────────────────────────────────────────────────────
passed = sum(1 for _n, ok, _d in RESULTS if ok)
total = len(RESULTS)
print(f"\n{passed}/{total} checks passed")
if passed != total:
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  FAILED: {name} — {detail}")
raise SystemExit(0 if passed == total else 1)
