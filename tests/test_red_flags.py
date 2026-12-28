"""python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config
import red_flags as rf

NFL = config.DEFAULTS["rules"]["nfl"]["red_flags"]
NBA = config.DEFAULTS["rules"]["nba"]["red_flags"]


def team(abbrev, division, wins, left, clincher=None):
    return {"id": abbrev, "abbrev": abbrev, "division": division, "wins": wins, "left": left, "clincher": clincher}


class Usage(unittest.TestCase):
    def test_falling_touches(self):
        self.assertEqual(rf.nfl_usage_flag([18, 20, 19, 10, 9, 8], [], NFL)[:2], ("usage", NFL["usage_penalty_pct"]))

    def test_steady_rising_or_short_history(self):
        for s in ([15] * 6, [5, 5, 5, 9, 9, 9], [20, 5, 5, 5], []):
            self.assertIsNone(rf.nfl_usage_flag(s, [], NFL))

    def test_small_volume_noise_is_ignored(self):
        self.assertIsNone(rf.nfl_usage_flag([3, 3, 3, 2, 2, 2], [], NFL))

    def test_falling_snaps_alone(self):
        self.assertIn("snaps 80%->50%", rf.nfl_usage_flag([], [.8, .8, .8, .5, .5, .5], NFL)[2])

    def test_nba_minutes_compare_recent_with_earlier_games(self):
        self.assertEqual(rf.nba_usage_flag((900, 30), (140, 7), NBA)[2], "minutes 33->20")
        self.assertIsNone(rf.nba_usage_flag((900, 30), (210, 7), NBA))
        self.assertIsNone(rf.nba_usage_flag((900, 30), (10, 1), NBA))


class Penalties(unittest.TestCase):
    def test_matchup_tiers(self):
        r = {"matchup_penalties": [[8, 15], [3, 20]]}
        self.assertEqual([(rf.matchup_flag(n, "", r) or (0, 0))[1] for n in (1, 3, 4, 8, 9, None)], [20, 20, 15, 15, 0, 0])

    def test_stakes_cost_more_with_reduced_work(self):
        self.assertEqual(rf.stakes_flag("eliminated", False, NFL)[1], NFL["stakes_penalty_pct"])
        self.assertEqual(rf.stakes_flag("eliminated", True, NFL)[1], NFL["stakes_reduced_work_pct"])
        self.assertIsNone(rf.stakes_flag(None, True, NFL))

    def test_adjust_adds_up_and_caps(self):
        r = {"max_total_pct": 35}
        self.assertAlmostEqual(rf.adjust(10, [("a", 15, ""), ("b", 8, "")], r), 7.7)
        self.assertAlmostEqual(rf.adjust(10, [("a", 30, ""), ("b", 30, "")], r), 6.5)


class SeedLocked(unittest.TestCase):
    def test_division_winner(self):
        me = team("A", "N", 10, 1, "z")
        rest = [team("B", "S", 13, 1, "z"), team("C", "E", 8, 1, "z"), team("D", "N", 10, 1, "x")]
        self.assertTrue(rf.seed_locked(me, [me] + rest + [team("E", "W", 7, 1, "z")], "nfl"))
        self.assertFalse(rf.seed_locked(me, [me] + rest + [team("E", "W", 9, 1, "z")], "nfl"))

    def test_undecided_division_split_around_us_is_open(self):
        me = team("A", "N", 10, 1, "z")
        self.assertFalse(rf.seed_locked(me, [me, team("B", "S", 12, 1, "x"), team("C", "S", 8, 1)], "nfl"))

    def test_wild_card(self):
        me = team("A", "N", 10, 1, "x")
        n = team("B", "N", 13, 1, "z")
        self.assertTrue(rf.seed_locked(me, [me, n, team("C", "S", 9, 1, "z"), team("D", "S", 8, 1)], "nfl"))
        self.assertFalse(rf.seed_locked(me, [me, n, team("C", "S", 9, 1), team("D", "S", 8, 1)], "nfl"))

    def test_not_clinched_is_never_locked(self):
        me = team("A", "N", 10, 0)
        self.assertFalse(rf.seed_locked(me, [me], "nfl"))

    def test_nba(self):
        me = team("A", "N", 50, 2, "x")
        self.assertTrue(rf.seed_locked(me, [me, team("B", "S", 55, 2, "x"), team("C", "S", 45, 2)], "nba"))
        self.assertFalse(rf.seed_locked(me, [me, team("B", "S", 51, 2, "x")], "nba"))


class Snaps(unittest.TestCase):
    def test_names_weeks_and_namesakes(self):
        row = lambda wk, pct, pid="1", tm="LA": {"week": wk, "offense_snaps": "9", "offense_pct": pct,
                                                 "pfr_player_id": pid, "team": tm}
        rows = {"kyren williams": [row("10", ".5"), row("9", ".7"), row("11", ".1"), row("9", ".2", "2", "NYJ")]}
        self.assertEqual(rf.snap_shares(rows, "Kyren Williams Jr.", "LAR", 11), [.7, .5])


if __name__ == "__main__":
    unittest.main()
