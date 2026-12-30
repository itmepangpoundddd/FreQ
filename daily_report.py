#!/usr/bin/env python3
"""The day's report — what actually aired, from the as-run log. (2026.1121.1)

The as-run log already records every item that reached the output; this module
turns one day of it into the numbers a station manager asks for: how long the
station was on, how many songs, which artists were played most, what repeated,
how much was talk (mic) versus music, and what stopped early.

Read-only: it opens the day's file through ``AsRunLog.read_day`` and never
writes, seals or repairs anything. A day that does not exist is a zero report,
not an error — the page has to draw something at 06:00 on a fresh machine.
"""

from __future__ import annotations

import csv
import io
from typing import Optional

# Kinds the log writes (asrun.KINDS) with the words a report should use.
KIND_LABELS = {
    "music": "Music",
    "mic": "Mic",
    "jingle": "Jingle",
    "ad": "Ad",
    "anthem": "Anthem",
    "stream": "Stream",
    "relay": "Relay",
}

MUSIC_KINDS = ("music",)
TALK_KINDS = ("mic",)

MAX_ITEMS = 2000          # a very long day should not build a 20k-row page


def _seconds(value) -> float:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 0.0


def hms(seconds: float) -> str:
    """1:02:03 / 42:07 — the shape operators read at a glance."""
    total = int(round(_seconds(seconds)))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return (f"{hours}:{minutes:02d}:{secs:02d}" if hours
            else f"{minutes}:{secs:02d}")


def build_report(log, day: Optional[str] = None) -> dict:
    """Everything the report page needs for one day of ``log``."""
    report = {
        "date": "", "exists": False,
        "items": 0, "aired_seconds": 0.0, "aired": "0:00",
        "by_kind": {}, "kind_labels": KIND_LABELS,
        "music_items": 0, "music_seconds": 0.0,
        "talk_items": 0, "talk_seconds": 0.0,
        "unique_titles": 0, "unique_artists": 0,
        "top_artists": [], "repeats": [],
        "skipped": 0, "cut_short": 0,
        "first_start": "", "last_end": "",
        "longest": None, "rows": [],
    }
    if log is None:
        return report

    try:
        stats = log.stats(day)
    except Exception:
        return report
    if not isinstance(stats, dict):
        return report
    report["date"] = str(stats.get("date") or "")
    report["exists"] = bool(stats.get("exists"))

    try:
        items = log.read_day(report["date"])
    except Exception:
        items = []
    if not isinstance(items, list):
        items = []

    by_kind: dict = {}
    artists: dict = {}
    titles: dict = {}
    aired = 0.0
    music_seconds = 0.0
    talk_seconds = 0.0
    music_items = 0
    talk_items = 0
    skipped = 0
    cut_short = 0
    first_start = ""
    last_end = ""
    longest = None

    for item in items:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "")
        title = str(item.get("title") or "")
        artist = str(item.get("artist") or "")
        duration = _seconds(item.get("actual_duration"))
        by_kind[kind] = by_kind.get(kind, 0) + 1
        aired += duration
        if kind in MUSIC_KINDS:
            music_items += 1
            music_seconds += duration
        if kind in TALK_KINDS:
            talk_items += 1
            talk_seconds += duration
        if title:
            titles[title] = titles.get(title, 0) + 1
        if artist:
            entry = artists.setdefault(artist, {"plays": 0, "seconds": 0.0})
            entry["plays"] += 1
            entry["seconds"] += duration
        why = str(item.get("ended_why") or "")
        if why == "skipped":
            skipped += 1
        elif why and why != "natural":
            cut_short += 1
        start = str(item.get("ts_start") or "")
        end = str(item.get("ts_end") or "")
        if start and not first_start:
            first_start = start
        if end:
            last_end = end
        if duration and (longest is None or duration > longest["seconds"]):
            longest = {"title": title or "—", "seconds": duration}
        if len(report["rows"]) < MAX_ITEMS:
            report["rows"].append({
                "seq": item.get("seq"),
                "kind": kind,
                "kind_label": KIND_LABELS.get(kind, kind or "—"),
                "title": title,
                "artist": artist,
                "start": start,
                "end": end,
                "duration": duration,
                "duration_text": hms(duration),
                "ended_why": why,
                "open": bool(item.get("open")),
            })

    report["items"] = len(items)
    report["aired_seconds"] = round(aired, 3)
    report["aired"] = hms(aired)
    report["by_kind"] = by_kind
    report["music_items"] = music_items
    report["music_seconds"] = round(music_seconds, 3)
    report["talk_items"] = talk_items
    report["talk_seconds"] = round(talk_seconds, 3)
    report["unique_titles"] = len(titles)
    report["unique_artists"] = len(artists)
    report["skipped"] = skipped
    report["cut_short"] = cut_short
    report["first_start"] = first_start
    report["last_end"] = last_end
    report["longest"] = longest
    report["top_artists"] = [
        {"artist": name, "plays": data["plays"],
         "seconds": round(data["seconds"], 3),
         "aired": hms(data["seconds"])}
        for name, data in sorted(artists.items(),
                                 key=lambda kv: (-kv[1]["plays"], kv[0]))[:8]
    ]
    report["repeats"] = [
        {"title": title, "plays": count}
        for title, count in sorted(titles.items(),
                                   key=lambda kv: (-kv[1], kv[0]))
        if count > 1
    ][:8]
    return report


def to_csv(report: dict) -> str:
    """The same rows as a CSV a spreadsheet (or an inspector) can open."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["seq", "start", "end", "kind", "title", "artist",
                     "seconds", "ended_why"])
    for row in (report or {}).get("rows", []):
        writer.writerow([
            row.get("seq", ""), row.get("start", ""), row.get("end", ""),
            row.get("kind", ""), row.get("title", ""), row.get("artist", ""),
            row.get("duration", ""), row.get("ended_why", ""),
        ])
    return buffer.getvalue()
