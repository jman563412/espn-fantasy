import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import injury_feed


def item(pid, date, status="Out", note="a  note"):
    links = [{"href": f"https://www.espn.com/nfl/player/_/id/{pid}/some-name"}] if pid else []
    return {"athlete": {"links": links}, "date": date, "status": status, "shortComment": note}


class InjuryFeed(unittest.TestCase):
    def test_newest_entry_wins_and_unlinked_players_are_skipped(self):
        data = {"injuries": [{"injuries": [item(1, "2026-12-31T00:00Z"), item(1, "2026-12-01T00:00Z", "Active"),
                                           item(None, "2026-12-31T00:00Z")]}]}
        self.assertEqual(injury_feed.parse(data), {1: "Out, 2026-12-31T00:00Z: a note"})

    def test_outage_is_reported_not_raised(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError):
            notes, problem = injury_feed.load()
        self.assertEqual(notes, {})
        self.assertIn("OSError", problem)


if __name__ == "__main__":
    unittest.main()
