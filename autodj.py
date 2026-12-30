#!/usr/bin/env python3
"""Auto-DJ — fill the rundown by rule, not by hand. (Build 2026.1121.1)

A station that runs unattended still needs the *next* ten songs to make sense:
not the same artist twice in a row, not the song that aired five minutes ago,
not a mic segment whose device is unplugged, not the note line.

This module is a **planner only**. It decides which songs to append and never
touches the player, the current item or the library — so it is safe to call
while the station is on air, and it can be tested without audio hardware.

Rules (every one optional):

    count          how many songs to add (default 10)
    artist_gap     songs that must pass before the same artist returns (3)
    recent_gap     skip songs this close to the end of play history (5)
    shuffle        pick at random from what is allowed (True); False keeps
                   library order, for a deterministic show

Everything is by song identity (`Song.id`), never by title text, because two
different files can share a title and a station must not treat them as one.
"""

from __future__ import annotations

import dataclasses
import random
import uuid
from typing import Iterable, Optional

from radio_manager import Song, SongStatus

# A rundown row that can actually air unattended. Mic segments need a capture
# device, live streams need a network feed and note lines are not audio at all,
# so none of them may be chosen by a planner that nobody is watching.
PLAYABLE_SOURCES = ("local", "youtube", "file")

DEFAULT_RULES: dict = {
    "count": 10,
    "artist_gap": 3,
    "recent_gap": 5,
    "shuffle": True,
}


def is_playable(song) -> bool:
    """True when this queue row is a song the rundown can play by itself."""
    if song is None:
        return False
    source = str(getattr(song, "source", "") or "").strip().lower()
    if source == "note":
        return False
    if source not in PLAYABLE_SOURCES:
        return False
    # A mic segment routed through the file source is still an item that needs
    # an operator and a device.
    if getattr(song, "mic_device_index", None) is not None:
        return False
    return True


def clone_for_queue(song: Song) -> Song:
    """A fresh, queued copy of ``song`` — never the library object itself.

    The queue hands out skip flags, end marks and status; borrowing the
    library's object would write those onto the song everywhere else it is
    shown. The copy keeps everything that describes the audio and gets a new
    identity so the rundown treats it as its own row.
    """
    data = {field.name: getattr(song, field.name)
            for field in dataclasses.fields(Song)}
    data["id"] = uuid.uuid4().hex[:8]
    data["status"] = SongStatus.QUEUED
    data["skip"] = False
    data["end_mode"] = "auto"
    data["note_color"] = ""
    data["note_action"] = "none"
    for key in ("mic_gains", "mic_endpoint_ids"):
        if isinstance(data.get(key), list):
            data[key] = list(data[key])
    return Song(**data)


def _key(song) -> str:
    return str(getattr(song, "id", "") or "")


def _artist(song) -> str:
    return " ".join(str(getattr(song, "artist", "") or "").split()).casefold()


def plan(library: Iterable, history: Iterable = (), queue: Iterable = (),
         rules: Optional[dict] = None, rng: Optional[random.Random] = None
         ) -> list:
    """Return the songs to append, in order. Changes nothing.

    ``library`` is what may be played, ``history`` the tail of what already
    played (newest last) and ``queue`` what is already lined up — a song in
    either of the last two is not a candidate.
    """
    options = dict(DEFAULT_RULES)
    options.update(rules or {})
    try:
        count = max(0, int(options.get("count", 0)))
    except (TypeError, ValueError):
        count = 0
    if count == 0:
        return []

    library = list(library or ())
    history = list(history or ())
    queue = list(queue or ())
    rng = rng or random.Random()

    try:
        artist_gap = max(0, int(options.get("artist_gap", 3)))
    except (TypeError, ValueError):
        artist_gap = 3
    try:
        recent_gap = max(0, int(options.get("recent_gap", 5)))
    except (TypeError, ValueError):
        recent_gap = 5

    pool = [song for song in library if is_playable(song)]
    if not pool:
        return []

    # Identities that must not be picked: already lined up, or played so
    # recently that hearing it again would be a mistake.
    blocked_ids = {_key(song) for song in queue if song is not None}
    blocked_ids |= {_key(song) for song in history[-recent_gap:]} if recent_gap \
        else set()
    blocked_ids.discard("")

    # Artists already audible in the queue tail keep their gap across the join.
    tail_artists = [_artist(song) for song in queue if is_playable(song)]
    recent_artists = list(tail_artists[-artist_gap:]) if artist_gap else []

    candidates = [song for song in pool if _key(song) not in blocked_ids]
    if not candidates:
        # Everything is "too recent" — a station with a tiny library still
        # wants a rundown, so fall back to the whole pool rather than nothing.
        candidates = list(pool)
    if options.get("shuffle", True):
        rng.shuffle(candidates)

    picks: list = []
    used_ids: set = set()
    artists_in_play: list = list(recent_artists)

    def blocked_by_artist(song) -> bool:
        if artist_gap <= 0:
            return False
        artist = _artist(song)
        if not artist:
            return False
        return artist in artists_in_play[-artist_gap:]

    for _ in range(count):
        choice = None
        for song in candidates:
            key = _key(song)
            if not key or key in used_ids or key in blocked_ids:
                continue
            if blocked_by_artist(song):
                continue
            choice = song
            break
        if choice is None:
            # Relax the artist gap before giving up: one repeat after three
            # songs is better than a rundown that stops early.
            for song in candidates:
                key = _key(song)
                if not key or key in used_ids or key in blocked_ids:
                    continue
                choice = song
                break
        if choice is None:
            break
        picks.append(clone_for_queue(choice))
        used_ids.add(_key(choice))
        artists_in_play.append(_artist(choice))

    return picks


def fill_queue(rq, rules: Optional[dict] = None,
               rng: Optional[random.Random] = None) -> list:
    """Append planned songs to ``rq``'s rundown and return them.

    Appends to the queue only — the library keeps one copy of each song, so
    filling the rundown does not turn a 200-song library into 400 search
    results. Playback, the item on air and every flag stay exactly as they were.
    """
    if rq is None:
        return []
    picks = plan(getattr(rq, "library", ()), getattr(rq, "history", ()),
                 getattr(rq, "queue", ()), rules, rng)
    if picks:
        rq.queue.extend(picks)
        try:
            rq.current_index = int(rq.current_index)
        except Exception:
            pass
    return picks
