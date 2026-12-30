"""Run the prototype player bar with sample data.

    python player_bar_proto.py            # interactive window
    python player_bar_proto.py --shot p.png   # save a PNG and exit

No audio plays and no playlist or setting is read or written.
"""

from __future__ import annotations

import math
import sys
import time

import customtkinter as ctk

from theme import COLORS
from player_bar import PlayerBar

ctk.set_appearance_mode("dark")

DEMO_TRACKS = [
    {"title": "คลื่น", "artist": "PRAE CHANAA - Topic", "duration": 299},
    {"title": "ว้าว", "artist": "มินตรา อินทิรา", "duration": 214},
    {"title": "Track Three", "artist": "Demo Artist", "duration": 186},
]


def _demo_wave(n: int = 130) -> list[float]:
    """Deterministic peaky envelope that looks like the mock's waveform."""
    out = []
    for i in range(n):
        base = 0.18 + 0.55 * abs(math.sin(i * 0.37) * math.cos(i * 0.11))
        jitter = 0.25 * abs(math.sin(i * 1.7 + 0.4))
        out.append(min(1.0, base * (0.35 + 0.65 * jitter) + 0.12))
    return out


def main() -> int:
    shot = ""
    if "--shot" in sys.argv:
        i = sys.argv.index("--shot")
        shot = sys.argv[i + 1] if i + 1 < len(sys.argv) else "player_bar_proto.png"

    root = ctk.CTk()
    root.title("FreQ — Player bar prototype")
    root.geometry("1280x210+30+80")
    root.attributes("-topmost", True)
    root.configure(fg_color=COLORS["bg"])

    state = {"idx": 0, "cur": 8.0, "playing": True}

    def on_seek(frac: float) -> None:
        total = DEMO_TRACKS[state["idx"]]["duration"]
        state["cur"] = frac * total
        bar.set_times(state["cur"], total)

    def toggle_play() -> None:
        state["playing"] = not state["playing"]
        bar.set_playing(state["playing"])

    def switch(delta: int) -> None:
        state["idx"] = (state["idx"] + delta) % len(DEMO_TRACKS)
        state["cur"] = 0.0
        paint_track()

    def paint_track() -> None:
        t = DEMO_TRACKS[state["idx"]]
        bar.set_track(state["idx"] + 1, 51, t["title"], t["artist"])
        bar.set_waveform(_demo_wave())
        bar.set_times(state["cur"], t["duration"])
        nxt = DEMO_TRACKS[(state["idx"] + 1) % len(DEMO_TRACKS)]
        following = DEMO_TRACKS[(state["idx"] + 2) % len(DEMO_TRACKS)]
        nxt_title = f"{nxt['title']} ({nxt['duration'] // 60}:{nxt['duration'] % 60:02d})"
        bar.set_next("09:15:00", nxt_title,
                     f"{following['title']} — {following['artist']}",
                     jingle="09:14:53")

    bar = PlayerBar(root, on_prev=lambda: switch(-1), on_next=lambda: switch(1),
                    on_play=toggle_play, on_seek=on_seek,
                    on_ad_break=lambda: None, on_announce=lambda: None,
                    on_schedule=lambda: None)
    bar.pack(fill="x", side="bottom")
    # accent line under the bar, same as the app's now-playing bar
    ctk.CTkFrame(root, height=3, fg_color=COLORS["accent"],
                 corner_radius=0).pack(fill="x", side="bottom")

    paint_track()
    bar.set_playing(state["playing"])
    bar.set_mode("repeat", True)

    def tick() -> None:
        if state["playing"]:
            total = DEMO_TRACKS[state["idx"]]["duration"]
            state["cur"] += 0.25
            if state["cur"] >= total:
                switch(1)
            else:
                bar.set_times(state["cur"], total)
        root.after(250, tick)

    root.after(250, tick)

    if shot:
        def capture() -> None:
            root.attributes("-topmost", True)
            root.lift()
            root.focus_force()
            for _ in range(6):
                root.update()
                time.sleep(0.1)
            from PIL import ImageGrab
            x = bar.winfo_rootx()
            y = bar.winfo_rooty()
            w = bar.winfo_width()
            h = bar.winfo_height()
            ImageGrab.grab((x, y, x + w, y + h)).save(shot)
            root.destroy()
        root.after(900, capture)

    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
