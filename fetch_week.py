#!/usr/bin/env python3
"""Pull ESPN fantasy football data for one week using cookies from fetch_cookies.js.

Usage:
    python3 fetch_week.py --week 1 [--league NAME|ID] [--season YEAR]
    python3 fetch_week.py --week 1 --roster 7     # one team's slots, injury statuses, projections and locks
"""
import argparse
import json
import os
import urllib.request
import config
import injury_feed

HERE = os.path.dirname(os.path.abspath(__file__))
COOKIE_FILE = os.path.join(HERE, "cookies.json")
SLOT = {0: "QB", 2: "RB", 4: "WR", 6: "TE", 16: "D/ST", 17: "K", 20: "BENCH", 21: "IR", 23: "FLEX"}


def load_cookies():
    # servers and cloud runs pass these in the environment; locally fall back to cookies.json
    if os.environ.get("ESPN_S2") and os.environ.get("ESPN_SWID"):
        return os.environ["ESPN_S2"], os.environ["ESPN_SWID"]
    with open(COOKIE_FILE) as f:
        c = json.load(f)
    return c["espn_s2"], c["SWID"]


def fetch(league_id, season, week):
    espn_s2, swid = load_cookies()
    url = (
        f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}"
        f"/segments/0/leagues/{league_id}?view=mMatchupScore&view=mTeam&view=mRoster"
        f"&scoringPeriodId={week}"
    )
    req = urllib.request.Request(url)
    req.add_header("Cookie", f"espn_s2={espn_s2}; SWID={swid}")
    with urllib.request.urlopen(req) as resp:
        return json.load(resp)


def summarize(data, week):
    teams = {}
    for t in data["teams"]:
        teams[t["id"]] = t.get("name") or f"{t.get('location', '')} {t.get('nickname', '')}".strip()

    team_totals = {}
    rosters = {}
    for t in data["teams"]:
        tid = t["id"]
        total = 0.0
        starters, bench = [], []
        for e in t.get("roster", {}).get("entries", []):
            slot = e.get("lineupSlotId")
            player = e.get("playerPoolEntry", {}).get("player", {})
            name = player.get("fullName", "?")
            pts = None
            for s in player.get("stats", []):
                if s.get("scoringPeriodId") == week and s.get("statSourceId") == 0:
                    pts = s.get("appliedTotal")
            if slot == 21:
                continue
            if slot == 20:
                bench.append((name, pts))
            else:
                starters.append((name, pts))
                total += pts or 0.0
        team_totals[tid] = round(total, 2)
        rosters[tid] = {"starters": starters, "bench": bench}

    matchups = [m for m in data["schedule"] if m["matchupPeriodId"] == week]
    print(f"=== Week {week} matchups ===")
    for m in matchups:
        hid, aid = m["home"]["teamId"], m["away"]["teamId"]
        h, a = teams[hid], teams[aid]
        hs, as_ = team_totals[hid], team_totals[aid]
        print(f"{h}: {hs}  vs  {a}: {as_}")

    return teams, team_totals, rosters


def show_roster(data, team_id, week):
    team = next((t for t in data["teams"] if t["id"] == team_id), None)
    if team is None:
        raise SystemExit(f"no team {team_id} in this league")
    print(f"=== {team.get('name')} (team {team_id}), week {week} ===")
    for e in sorted(team["roster"]["entries"], key=lambda e: e["lineupSlotId"]):
        p = e["playerPoolEntry"]["player"]
        pts = {s.get("statSourceId"): s.get("appliedTotal") for s in p.get("stats", [])
               if s.get("scoringPeriodId") == week}
        actual, proj = (f"{pts[k]:.1f}" if pts.get(k) is not None else "-" for k in (0, 1))
        print(f"{SLOT.get(e['lineupSlotId'], e['lineupSlotId']):<5} {p['fullName']:<24} "
              f"{p.get('injuryStatus') or '-':<14} proj {proj:>5}  actual {actual:>5}  "
              f"{'LOCKED' if e['playerPoolEntry'].get('lineupLocked') else 'open':<6}  id{e['playerId']}")
    injury_feed.show([(e["playerId"], e["playerPoolEntry"]["player"]["fullName"]) for e in team["roster"]["entries"]])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", type=int, required=True)
    ap.add_argument("--league", help="config.json league name or ID (default: first NFL league)")
    ap.add_argument("--season", type=int, help="default: config.json season.nfl")
    ap.add_argument("--roster", type=int, metavar="TEAM", help="show this team's roster instead of the matchups")
    args = ap.parse_args()
    args.league, _ = config.cli_league(ap, "nfl", args.league)
    args.season = args.season or config.season("nfl")

    data = fetch(args.league, args.season, args.week)
    if args.roster is not None:
        show_roster(data, args.roster, args.week)
    else:
        summarize(data, args.week)
