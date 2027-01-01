#!/usr/bin/env python3
"""ESPN's public NFL injury feed: a dated status and note per player. No login needed.

Usage:
    python3 injury_feed.py 4262921 4047650     # by ESPN player ID

fetch_week.py --roster and fa_search.py --name print these notes too.
"""
import json
import re
import sys
import urllib.request

URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries"


def parse(data):
    """{player id: "status, date: note"}; the newest entry wins if a player has several."""
    latest = {}
    for team in data.get("injuries", []):
        for item in team.get("injuries", []):
            hrefs = " ".join(link.get("href", "") for link in item.get("athlete", {}).get("links", []))
            match = re.search(r"/id/(\d+)", hrefs)
            if match:
                pid, date = int(match.group(1)), item.get("date") or ""
                if pid not in latest or date > latest[pid][0]:
                    latest[pid] = (date, item.get("status") or "?", " ".join((item.get("shortComment") or "").split()))
    return {pid: f"{status}, {date or 'no date'}: {note or 'no note'}" for pid, (date, status, note) in latest.items()}


def load():
    """(notes, problem). Never raises: a feed outage must not stop a lineup check."""
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            return parse(json.load(resp)), None
    except Exception as exc:
        return {}, f"couldn't load ESPN's injury feed ({type(exc).__name__})"


def show(players):
    """Print the feed's note for each (player id, name)."""
    notes, problem = load()
    print("\nESPN injury feed (dates are UTC; older notes may be from a previous game):")
    if problem:
        return print(f"  note: {problem}")
    for pid, name in players:
        if pid > 0:  # D/STs have negative IDs
            print(f"  {name}: {notes.get(pid, 'no entry')}")


if __name__ == "__main__":
    if len(sys.argv) < 2 or not all(a.isdigit() for a in sys.argv[1:]):
        sys.exit(__doc__)
    show([(int(a), f"id{a}") for a in sys.argv[1:]])
