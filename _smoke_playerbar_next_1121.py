#!/usr/bin/env python3
"""Smoke: the player bar's Next-up block (Build 2026.1121.1).

The bar shows the NEXT SONG with its own start time, the JINGLE on a separate
line with the time it really airs (same stamp as the queue header), and the
jingle time never sits on the next-song title line.

  1. next song label carries the song's own start clock
  2. the jingle time is printed on its own label — equal to the queue header
  3. the jingle label is a different widget from the next-song title
  4. the jingle airs before the next song starts (chronological order)
  5. with no jingle scheduled the line is empty
  6. the extra line still fits inside the bar height
"""
from __future__ import annotations

import os
import re
import struct
import sys
import tempfile
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(tempfile.mkdtemp(prefix="freq_pbnext_"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from radio_manager import Song  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def make_wav(path: str, seconds: float) -> None:
    frames = int(seconds * 44100)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"".join(struct.pack("<h", 0) for _ in range(frames)))


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail else ""))


def main() -> None:
    import gui as gui_mod

    app = gui_mod.RadioApp()
    app.withdraw()
    try:
        app.audio_player.volume = 0.0
        app.audio_player.get_position = lambda: 0.0
        app.rq.queue.clear()
        for i, title in enumerate(("Song A", "Song B", "Song C", "Song D")):
            s = Song(title=title, artist="Art", source="file",
                     file_path=f"/tmp/pbnext_{i}.mp3", duration=120.0)
            s.id = f"pbnext-{i}"
            app.rq.queue.append(s)
        jingle_wav = str(Path.cwd() / "jingle.wav")
        make_wav(jingle_wav, 6.0)
        app.jingle.enabled = True
        app.jingle.jingle_file = jingle_wav
        app.jingle.interval = 1
        app.jingle.song_counter = 0
        app.rq.current_index = 0
        app._playing = True
        app._refresh_queue()
        app._update_now_playing()
        app.update()

        pb = app.player_bar
        header = app._queue_next_insert_text()
        m = re.search(r"jingle (\d{2}:\d{2}:\d{2})", header)
        header_jingle = m.group(1) if m else ""
        next_song_start = app._clock_time(app._queue_times[1][0])
        when_txt = str(pb.lbl_next_when.cget("text"))
        title_txt = str(pb.lbl_next_title.cget("text"))
        jingle_txt = str(pb.lbl_next_jingle.cget("text"))

        check("queue header names the jingle time", bool(header_jingle), header)
        check("next song shows its OWN start time",
              when_txt == f"Next · {next_song_start}",
              f"label={when_txt!r} row1={next_song_start}")
        check("next-up title is the next song, not the jingle",
              title_txt.startswith("Song B") and "Jingle" not in title_txt,
              title_txt)
        check("jingle has its own line with the header's play time",
              jingle_txt == f"Jingle · {header_jingle}"
              and header_jingle != "" and header_jingle != next_song_start,
              f"bar={jingle_txt!r} header={header_jingle!r}")
        check("jingle line is a separate widget from the song title",
              pb.lbl_next_jingle is not pb.lbl_next_title
              and pb.lbl_next_jingle is not pb.lbl_next_when)
        check("jingle airs before the next song starts",
              header_jingle < next_song_start,
              f"jingle={header_jingle} next={next_song_start}")

        next_h = sum(int(lbl.cget("height")) for lbl in (
            pb.lbl_next_when, pb.lbl_next_title,
            pb.lbl_next_jingle, pb.lbl_next_then))
        info_h = sum(int(lbl.cget("height")) for lbl in (
            pb.lbl_position, pb.lbl_title, pb.lbl_artist, pb.lbl_status))
        check("next block with the jingle line still fits the bar height",
              next_h <= info_h + 4, f"next={next_h}px info={info_h}px")

        # No jingle scheduled → the separate line is empty.
        app.jingle.enabled = False
        app._refresh_queue()
        app._update_now_playing()
        app.update()
        check("no jingle → the jingle line is empty",
              str(pb.lbl_next_jingle.cget("text")) == "",
              repr(pb.lbl_next_jingle.cget("text")))
        check("next song + its start time still show without a jingle",
              str(pb.lbl_next_when.cget("text")).startswith("Next · ")
              and str(pb.lbl_next_title.cget("text")).startswith("Song B"))
    finally:
        try:
            app.destroy()
        except Exception:
            pass

    passed = sum(1 for _n, ok, _d in RESULTS if ok)
    print(f"\n{passed}/{len(RESULTS)} passed")
    sys.exit(0 if passed == len(RESULTS) else 1)


if __name__ == "__main__":
    main()
