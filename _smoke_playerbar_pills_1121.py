#!/usr/bin/env python3
"""Smoke: Ad break and Schedule pills on the player bar (Build 2026.1121.1).

  1. the two pills sit beside the existing mode pills, with the designed labels
  2. Schedule pill opens the scheduler dialog
  3. Ad break pill arms a Ctrl+key confirmation (it cuts what is on air)
  4. Ctrl+K confirms and runs the manual ad break
  5. the manual ad break plays the next ad, marks the ads channel, advances the
     round-robin index, then restores the interrupted song
  6. the new action is in the Keys tab as a confirm action with Ctrl
"""
from __future__ import annotations

import os
import struct
import sys
import tempfile
import time
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(tempfile.mkdtemp(prefix="freq_pbpills_"))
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
    import keys_tab

    app = gui_mod.RadioApp()
    app.withdraw()
    try:
        pb = app.player_bar
        check("player bar has the Ad break pill",
              hasattr(pb, "btn_ad_break")
              and str(pb.btn_ad_break.cget("text")) == "Ad break",
              str(getattr(pb, "btn_ad_break", None)))
        check("player bar has the Schedule pill",
              hasattr(pb, "btn_schedule")
              and str(pb.btn_schedule.cget("text")) == "Schedule",
              str(getattr(pb, "btn_schedule", None)))
        check("both pills share the actions row with the existing mode pills",
              pb.btn_ad_break.master is pb.btn_shuffle.master
              and pb.btn_schedule.master is pb.btn_shuffle.master
              and pb.btn_ad_break.master is pb.btn_auto_cue.master)
        check("both pills use the mode-pill look",
              pb.btn_ad_break.cget("height") == pb.btn_shuffle.cget("height")
              and pb.btn_schedule.cget("corner_radius") == pb.btn_shuffle.cget("corner_radius"))

        # Schedule → the existing scheduler dialog.
        check("Schedule is wired to the scheduler dialog",
              pb._cb["schedule"] is not None
              and getattr(pb._cb["schedule"], "__func__", None)
              is gui_mod.RadioApp._show_scheduler_dialog)
        opened = []
        pb._cb["schedule"] = lambda: opened.append(1)
        pb.btn_schedule.invoke()
        check("pressing Schedule runs the scheduler callback", opened == [1])

        # Ad break → Ctrl+key confirm arm.
        toasts = []
        app._show_toast = lambda msg, *a, **k: toasts.append(str(msg))
        app._danger_armed = None
        app._danger_armed_at = 0.0
        pb.btn_ad_break.invoke()
        check("pressing Ad break only arms — it does not cut on air",
              app._danger_armed == "ad", str(app._danger_armed))
        check("the arm toast names the Ctrl+key chord",
              bool(toasts) and "Ctrl+" in toasts[-1], str(toasts[-1:]))
        ran = []
        orig_play_ad = app._play_ad_break_manual
        app._play_ad_break_manual = lambda: ran.append(1)
        app._run_danger("ad")
        app._play_ad_break_manual = orig_play_ad
        check("the Ctrl+key confirms and runs the ad break",
              ran == [1] and app._danger_armed is None, str(ran))

        # The manual ad break itself (engine stubbed, no audible output).
        song_wav = str(Path.cwd() / "song.wav")
        ad_wav = str(Path.cwd() / "ad.wav")
        make_wav(song_wav, 1.0)
        make_wav(ad_wav, 1.0)
        s = Song(title="Real Song", artist="Art", source="file",
                 file_path=song_wav, duration=120.0)
        app.rq.queue.clear()
        app.rq.queue.append(s)
        app.rq.current_index = 0
        app._playing = True
        app.commercial.enabled = True
        app.commercial.ads = [ad_wav]
        app.commercial.current_ad_index = 0
        app._ad_playing = False
        app._ad_was_playing = False
        app._jingle_playing = False
        app._anthem_playing = False
        app._channel_factor = lambda name: 1.0
        app._apply_mixer_volumes = lambda: None
        app._set_play_icon = lambda playing: None
        app._play_index = lambda i: None
        calls = []

        def fake_play_file(path, duration=0, on_finish=None, **kw):
            calls.append((path, on_finish))
            return True

        expected_pos = 1.0 if app.audio_player.available else 0.0
        app.audio_player.get_position = lambda: 1.0
        app.audio_player.play_file = fake_play_file
        app.audio_player.stop = lambda: None

        app._play_ad_break_manual()
        check("the manual ad break plays the next ad file",
              len(calls) == 1 and calls[0][0] == ad_wav, str(calls[:1]))
        check("the ad marks the ads channel and the ad state",
              app._ad_playing is True
              and app._active_source_channel == "ads",
              f"ad={app._ad_playing} ch={app._active_source_channel}")
        check("the round-robin index advances",
              app.commercial.current_ad_index == 1,
              str(app.commercial.current_ad_index))
        check("status line says the ad is manual",
              "manual" in str(app.np_status.cget("text")).lower(),
              str(app.np_status.cget("text")))

        # Let the ad finish: the song on air comes back.
        if calls and calls[0][1] is not None:
            calls[0][1]()
            app.update()
            time.sleep(0.05)
            app.update()
        check("after the ad the interrupted song is restored",
              len(calls) == 2 and calls[1][0] == song_wav
              and app._ad_playing is False
              and app._active_source_channel == "music"
              and app._saved_playback_position == expected_pos,
              f"calls={len(calls)} ad={app._ad_playing} "
              f"ch={app._active_source_channel} pos={app._saved_playback_position}")

        # Keys tab: the new on-air action is a confirm action with Ctrl.
        check("Keys tab declares Ad break as a confirm action",
              "ad_confirm" in keys_tab.CONFIRM_ACTIONS
              and keys_tab.DEFAULT_KEYS.get("ad_confirm", ("", "", ""))[1] == "Ctrl+K",
              str(keys_tab.DEFAULT_KEYS.get("ad_confirm")))
        check("the Ctrl+K binding is installed on the window",
              bool(app.bind("<Control-k>")), str(app.bind("<Control-k>"))[:40])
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
