#!/usr/bin/env python3
"""Mark down ESPN's projections for red flags: falling real-life usage, tough matchups, and teams with nothing to
play for. Thresholds and penalties are in config.json under rules.nfl.red_flags and rules.nba.red_flags.

Usage:
    python3 red_flags.py nfl --week 16                        # our roster
    python3 red_flags.py nfl --week 16 --pos TE --fa 10       # our TEs plus the top 10 free-agent TEs
    python3 red_flags.py nfl --week 16 --name "Juwan Johnson" # our roster plus a named player
    python3 red_flags.py nba [--day N] [--fa 15]              # NBA, for one day's games

Each flag takes a percentage off the projection; they add up, capped at max_total_pct. Anything that couldn't be
checked is listed under the table and costs nothing. Playoff status is always as of now, even for a past week.
"""
import argparse
import csv
import json
import os
import re
import time
import urllib.request
import config

HERE = os.path.dirname(os.path.abspath(__file__))
FANTASY = "https://lm-api-reads.fantasy.espn.com/apis/v3/games"
STANDINGS = {"nfl": "https://site.api.espn.com/apis/v2/sports/football/nfl/standings?level=3",
             "nba": "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings?level=3"}
SNAPS = "https://github.com/nflverse/nflverse-data/releases/download/snap_counts/snap_counts_{season}.csv"
SNAP_CACHE_HOURS = 6
GAMES = {"nfl": 17, "nba": 82}
GAME_CODE = {"nfl": "ffl", "nba": "fba"}
IR_SLOT = {"nfl": 21, "nba": 13}
NFL_POS = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "D/ST"}
NFL_SLOT = {"QB": 0, "RB": 2, "WR": 4, "TE": 6, "D/ST": 16, "K": 17}
NBA_SLOT = {"PG": 0, "SG": 1, "SF": 2, "PF": 3, "C": 4}
NFLVERSE_TEAM = {"LAR": "LA", "WSH": "WAS"}
RUSH_ATT, TARGETS, NFL_GP = "23", "58", "210"
NBA_MIN, NBA_GP = "40", "42"


# --- the rules (no network) -------------------------------------------------------------------------------------

def mean(xs):
    return sum(xs) / len(xs)


def falling(series, recent, drop_pct, min_drop=0.0):
    """(before, now) if the average of the last `recent` games is down by drop_pct% and by min_drop, else None.
    Needs as many earlier games as recent ones to compare against."""
    if len(series) < 2 * recent:
        return None
    before, now = mean(series[:-recent]), mean(series[-recent:])
    if before > 0 and before - now >= min_drop and (before - now) / before * 100 >= drop_pct:
        return before, now
    return None


def nfl_usage_flag(touches, snaps, r):
    """touches: carries + targets per game played; snaps: offensive snap share (0-1) per game played."""
    why = []
    hit = falling(touches, r["usage_recent_games"], r["usage_drop_pct"], r["usage_min_touch_drop"])
    if hit:
        why.append(f"touches+targets {hit[0]:.1f}->{hit[1]:.1f}")
    hit = falling(snaps, r["usage_recent_games"], r["usage_drop_pct"])
    if hit:
        why.append(f"snaps {hit[0]:.0%}->{hit[1]:.0%}")
    return ("usage", r["usage_penalty_pct"], ", ".join(why)) if why else None


def nba_usage_flag(season, recent, r):
    """season, recent: (total minutes, games) for the season and the last 15 days."""
    (s_min, s_gp), (r_min, r_gp) = season, recent
    earlier = s_gp - r_gp
    if r_gp < r["usage_min_recent_games"] or earlier < r["usage_min_recent_games"]:
        return None
    before, now = (s_min - r_min) / earlier, r_min / r_gp
    if before > 0 and (before - now) / before * 100 >= r["usage_drop_pct"]:
        return "usage", r["usage_penalty_pct"], f"minutes {before:.0f}->{now:.0f}"
    return None


def matchup_flag(rank, label, r):
    """rank 1 = the toughest opponent. matchup_penalties: [[worst rank covered, percent], ...]"""
    if rank:
        for limit, pct in sorted(r["matchup_penalties"]):
            if rank <= limit:
                return "matchup", pct, f"{label} #{rank} toughest"
    return None


def stakes_flag(status, reduced_work, r):
    if not status:
        return None
    pct = r["stakes_reduced_work_pct"] if reduced_work else r["stakes_penalty_pct"]
    return "stakes", pct, status + (" + signs of reduced work" if reduced_work else "")


def adjust(points, flags, r):
    return points * (1 - min(sum(f[1] for f in flags), r["max_total_pct"]) / 100)


def seed_locked(me, teams, sport):
    """True only when no result can change this team's playoff seed. Conservative: ties count as not locked.
    teams: every team in the conference, as dicts of abbrev, division, wins (ties = 0.5), left, clincher."""
    if sport == "nfl" and me["clincher"] == "*":
        return True
    if me["clincher"] not in ("x", "y", "z", "*"):
        return False

    def side(o):
        if o["wins"] > me["wins"] + me["left"]:
            return "ahead"
        if o["wins"] + o["left"] < me["wins"]:
            return "behind"
        return "open"

    rivals = [t for t in teams if t["abbrev"] != me["abbrev"] and t["clincher"] != "e"]
    if sport == "nba":
        return all(side(o) != "open" for o in rivals)
    # NFL: division winners take seeds 1-4 whatever the wild cards' records are
    winners = {t["division"]: t for t in teams if t["clincher"] in ("z", "*")}
    if me["division"] in winners and winners[me["division"]] is me:
        for div in {t["division"] for t in teams} - {me["division"]}:
            contenders = [winners[div]] if div in winners else [t for t in rivals if t["division"] == div]
            sides = {side(o) for o in contenders}
            if "open" in sides or len(sides) > 1:
                return False
        return True
    if {t["division"] for t in teams} - set(winners):
        return False  # a wild card's seed can move while any division is undecided
    return all(side(o) != "open" for o in rivals if o not in winners.values())


def stakes(conferences, sport):
    """{pro team id: "eliminated" | "seed locked"} for teams with nothing to play for."""
    out = {}
    for teams in conferences:
        for t in teams:
            if t["clincher"] == "e":
                out[t["id"]] = "eliminated"
            elif seed_locked(t, teams, sport):
                out[t["id"]] = "seed locked"
    return out


def norm(name):
    name = re.sub(r"[^a-z ]", "", name.lower().replace("-", " "))
    return " ".join(w for w in name.split() if w not in ("jr", "sr", "ii", "iii", "iv", "v"))


def snap_shares(rows, name, team, week):
    """Snap share per game before `week`, oldest first. Two players sharing a name are told apart by team."""
    mine = [r for r in rows.get(norm(name), []) if int(r["week"]) < week and float(r["offense_snaps"] or 0) > 0]
    ids = {r["pfr_player_id"] for r in mine}
    if len(ids) > 1:
        ids = {r["pfr_player_id"] for r in mine if r["team"] == NFLVERSE_TEAM.get(team, team)}
        if len(ids) != 1:
            return []
    return [float(r["offense_pct"]) for r in sorted(mine, key=lambda r: int(r["week"])) if r["pfr_player_id"] in ids]


# --- data -------------------------------------------------------------------------------------------------------

def get(url, filt=None, auth=False):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    if auth:
        if os.environ.get("ESPN_S2") and os.environ.get("ESPN_SWID"):
            c = {"espn_s2": os.environ["ESPN_S2"], "SWID": os.environ["ESPN_SWID"]}
        else:
            with open(os.path.join(HERE, "cookies.json")) as f:
                c = json.load(f)
        req.add_header("Cookie", f"espn_s2={c['espn_s2']}; SWID={c['SWID']}")
    if filt:
        req.add_header("X-Fantasy-Filter", json.dumps(filt))
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def league_url(sport, league, view, period):
    return (f"{FANTASY}/{GAME_CODE[sport]}/seasons/{config.season(sport)}/segments/0/leagues/{league}"
            f"?view={view}&scoringPeriodId={period}")


def load_standings(sport):
    """[[team, ...] per conference], plus {team id: points allowed per game}."""
    conferences, allowed = [], {}
    for conf in get(STANDINGS[sport])["children"]:
        teams = []
        for div in conf.get("children") or [conf]:
            for e in div["standings"]["entries"]:
                s = {x["name"]: x for x in e["stats"] if "name" in x}
                num = lambda k: s.get(k, {}).get("value") or 0
                wins, losses, ties = num("wins"), num("losses"), num("ties")
                teams.append({"id": int(e["team"]["id"]), "abbrev": e["team"]["abbreviation"], "division": div["name"],
                              "wins": wins + ties / 2, "left": GAMES[sport] - wins - losses - ties,
                              "clincher": s.get("clincher", {}).get("displayValue")})
                allowed[int(e["team"]["id"])] = num("avgPointsAgainst")
        conferences.append(teams)
    return conferences, allowed


def load_snaps(season):
    """{normalized name: rows}. nflverse updates daily; cached for a few hours."""
    path = os.path.join(HERE, ".cache", f"snap_counts_{season}.csv")
    if not os.path.exists(path) or time.time() - os.path.getmtime(path) > SNAP_CACHE_HOURS * 3600:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        req = urllib.request.Request(SNAPS.format(season=season), headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
        with open(path + ".tmp", "wb") as f:
            f.write(data)
        os.replace(path + ".tmp", path)
    out = {}
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            out.setdefault(norm(r["player"]), []).append(r)
    return out


class Checker:
    """Loads one period's context; flags(player) and adjusted(player, points) then judge ESPN player objects.
    A source that fails to load is noted in `notes` and its flag is skipped."""

    def __init__(self, sport, league, period):
        self.sport, self.league, self.period = sport, league, period
        self.r = config.rules(sport)["red_flags"]
        self.notes, self.stakes, self.allowed, self.ratings, self.snaps = [], {}, {}, {}, {}
        self.opponent, self.abbrev = {}, {}
        if not self.r["enabled"]:
            self.notes.append("red flags are off (red_flags.enabled)")
            return
        self._try("playoff status", self._standings)
        self._try("opponents", self._schedule)
        if sport == "nfl":
            self._try("matchup ranks", self._ratings)
            self._try("snap counts", self._snaps)

    def _try(self, what, load):
        try:
            load()
        except Exception as exc:  # any one source may be down; the others still count
            self.notes.append(f"couldn't check {what} ({type(exc).__name__})")

    def _standings(self):
        conferences, self.allowed = load_standings(self.sport)
        self.stakes = stakes(conferences, self.sport)

    def _schedule(self):
        d = get(f"{FANTASY}/{GAME_CODE[self.sport]}/seasons/{config.season(self.sport)}?view=proTeamSchedules_wl")
        for t in d["settings"]["proTeams"]:
            self.abbrev[t["id"]] = t["abbrev"]
            for g in (t.get("proGamesByScoringPeriod") or {}).get(str(self.period), [])[:1]:
                self.opponent[t["id"]] = g["awayProTeamId"] if g["homeProTeamId"] == t["id"] else g["homeProTeamId"]

    def _ratings(self):
        filt = {"players": {"limit": 1, "sortPercOwned": {"sortPriority": 1, "sortAsc": False}}}
        d = get(league_url("nfl", self.league, "kona_player_info", self.period), filt, auth=True)
        self.ratings = d["positionAgainstOpponent"]["positionalRatings"]

    def _snaps(self):
        self.snaps = load_snaps(config.season("nfl"))

    def matchup(self, p):
        """(rank, label), rank 1 = toughest; rank None when there's no game or no data."""
        opp = self.opponent.get(p["proTeamId"])
        if opp is None:
            return None, "no game"
        label = f"vs {self.abbrev.get(opp, opp)}"
        if self.sport == "nfl":
            by_opp = self.ratings.get(str(p["defaultPositionId"]), {}).get("ratingsByOpponent", {})
            return by_opp.get(str(opp), {}).get("rank") or None, label
        if not self.allowed.get(opp):
            return None, label
        return 1 + sum(1 for v in self.allowed.values() if v < self.allowed[opp]), label

    def usage(self, p):
        if self.sport == "nba":
            split = {s.get("id"): s.get("stats", {}) for s in p.get("stats", [])}
            totals = [(split.get(f"{k}{config.season('nba')}", {}).get(NBA_MIN, 0),
                       split.get(f"{k}{config.season('nba')}", {}).get(NBA_GP, 0)) for k in ("00", "02")]
            return nba_usage_flag(*totals, self.r)
        pos = NFL_POS.get(p["defaultPositionId"])
        if pos not in ("QB", "RB", "WR", "TE"):
            return None
        games = sorted((s["scoringPeriodId"], s["stats"]) for s in p.get("stats", [])
                       if s.get("statSourceId") == 0 and s.get("seasonId") == config.season("nfl")
                       and 0 < s.get("scoringPeriodId", 0) < self.period and s.get("stats", {}).get(NFL_GP))
        touches = [st.get(RUSH_ATT, 0) + st.get(TARGETS, 0) for _, st in games] if pos != "QB" else []
        return nfl_usage_flag(touches, snap_shares(self.snaps, p["fullName"], self.abbrev.get(p["proTeamId"]),
                                                   self.period), self.r)

    def flags(self, p):
        if not self.r["enabled"]:
            return []
        usage = self.usage(p)
        reduced = bool(usage) or (p.get("injuryStatus") or "ACTIVE") != "ACTIVE"
        found = [usage, matchup_flag(*self.matchup(p), self.r)]
        if self.sport == "nba" or NFL_POS.get(p["defaultPositionId"]) not in ("K", "D/ST"):
            found.append(stakes_flag(self.stakes.get(p["proTeamId"]), reduced, self.r))
        return [f for f in found if f]

    def adjusted(self, p, points):
        return adjust(points, self.flags(p), self.r)


def describe(flags):
    return "; ".join(f"{kind} -{pct:g}% ({why})" for kind, pct, why in flags)


# --- command line -----------------------------------------------------------------------------------------------

def fetch_players(args, extra, limit):
    """kona_player_info entries, with past weeks' stats (NFL) or season/last-15 splits (NBA)."""
    players = {"limit": limit, **extra}
    if args.sport == "nfl":
        s = config.season("nfl")
        players["filterStatsForTopScoringPeriodIds"] = {"value": max(args.period - 1, 1),
                                                         "additionalValue": [f"00{s}", f"11{s}{args.period}"]}
        players.setdefault("sortAppliedStatTotal", {"sortPriority": 1, "sortAsc": False, "value": f"11{s}{args.period}"})
    else:
        s = config.season("nba")
        players.setdefault("sortAppliedStatAverage", {"sortPriority": 1, "sortAsc": False, "value": f"00{s}"})
    return get(league_url(args.sport, args.league, "kona_player_info", args.period), {"players": players},
               auth=True)["players"]


def points(sport, p, period):
    if sport == "nba":
        import nba  # nba.py imports this module
        return nba.value(p)
    return next((s.get("appliedTotal") or 0.0 for s in p.get("stats", [])
                 if s.get("scoringPeriodId") == period and s.get("statSourceId") == 1), 0.0)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sport", choices=["nfl", "nba"])
    ap.add_argument("--week", type=int, help="NFL week (required for nfl)")
    ap.add_argument("--day", type=int, help="NBA scoring period; default today")
    ap.add_argument("--league", help="config.json league name or ID (default: first league of the sport)")
    ap.add_argument("--team", type=int, help="default: that league's team in config.json")
    ap.add_argument("--pos", help="only this position, e.g. TE or C")
    ap.add_argument("--fa", type=int, default=0, metavar="N", help="also check the top N free agents")
    ap.add_argument("--name", action="append", default=[], help="also check this player (repeatable)")
    args = ap.parse_args()
    args.league, args.team = config.cli_league(ap, args.sport, args.league, args.team, need_team=True)
    if args.sport == "nfl" and not args.week:
        ap.error("--week is required for nfl")
    slots = NFL_SLOT if args.sport == "nfl" else NBA_SLOT
    if args.pos and args.pos not in slots:
        ap.error(f"--pos must be one of {', '.join(slots)}")
    args.period = args.week if args.sport == "nfl" else args.day
    if not args.period:
        args.period = get(f"{FANTASY}/fba")["currentSeason"]["currentScoringPeriod"]["id"]

    d = get(league_url(args.sport, args.league, "mRoster", args.period), auth=True)
    team = next((t for t in d["teams"] if t["id"] == args.team), None)
    if not team:
        ap.error(f"no team {args.team} in league {args.league}")
    ids = [e["playerId"] for e in team["roster"]["entries"] if e["lineupSlotId"] != IR_SLOT[args.sport]]
    by_pos = {"filterSlotIds": {"value": [slots[args.pos]]}} if args.pos else {}
    found = fetch_players(args, {"filterIds": {"value": ids}, **by_pos}, len(ids)) if ids else []
    if args.fa:
        found += fetch_players(args, {"filterStatus": {"value": ["FREEAGENT", "WAIVERS"]}, **by_pos}, args.fa)
    for name in args.name:
        hits = fetch_players(args, {"filterName": {"value": name}}, 5)
        if not hits:
            print(f"no player found for {name!r}")
        found += hits

    check = Checker(args.sport, args.league, args.period)
    rows = {}
    for x in found:
        p = x["player"]
        if args.sport == "nfl":
            pos = NFL_POS.get(p["defaultPositionId"], "?")
        else:
            pos = "/".join(k for k, v in NBA_SLOT.items() if v in p.get("eligibleSlots", []))
        base, flags = points(args.sport, p, args.period), check.flags(p)
        rows[p["id"]] = (pos, -adjust(base, flags, check.r), base, x, p, flags)
    print(f"{args.sport.upper()} {'week' if args.sport == 'nfl' else 'day'} {args.period}: projection after red flags")
    print(f"{'pos':<10}{'player':<25}{'who':<8}{'opp':<9}{'proj':>5} {'adj':>5}  flags")
    order = (lambda r: r[:2]) if args.sport == "nfl" else (lambda r: r[1])
    for pos, adj, base, x, p, flags in sorted(rows.values(), key=order):
        owner = x.get("onTeamId") or 0
        who = "ours" if owner == args.team else f"team{owner}" if owner else "FA"
        inj = p.get("injuryStatus") or "ACTIVE"
        print(f"{pos:<10}{p['fullName'][:24]:<25}{who:<8}{check.matchup(p)[1]:<9}{base:5.1f} {-adj:5.1f}  "
              f"{describe(flags) or '-'}{'' if inj == 'ACTIVE' else f' [{inj}]'}  id{p['id']}")
    for note in check.notes:
        print("note:", note)


if __name__ == "__main__":
    main()
