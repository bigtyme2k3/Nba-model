import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from final_availability import (eligible_games, nba_lineups, injury_groups, audit_game,
                                save_snapshot, latest_games, publish)

NOW = datetime(2026, 12, 3, 0, 45, tzinfo=timezone.utc)
TEAM = {"home": {"id": "1", "code": "ATL", "name": "Atlanta Hawks"},
        "away": {"id": "2", "code": "BOS", "name": "Boston Celtics"}}


def event(minutes=13, state="pre", status="STATUS_SCHEDULED"):
    return {"id": "123", "date": (NOW + timedelta(minutes=minutes)).isoformat(),
            "competitions": [{"status": {"type": {"state": state, "name": status}},
                              "competitors": [
                                  {"homeAway": side, "team": {"id": t["id"], "abbreviation": t["code"],
                                                               "displayName": t["name"]}}
                                  for side, t in TEAM.items()]}]}


def feed(status="Confirmed", count=5):
    return {"games": [{side + "Team": {"teamAbbreviation": t["code"], "players": [
        {"playerName": f"{side} player {i}", "personId": i + 1,
         "position": "PG", "rosterStatus": "Active", "lineupStatus": status}
        for i in range(count)]} for side, t in TEAM.items()}]}


class FinalAvailabilityTest(unittest.TestCase):
    def test_window_excludes_started_postponed_and_outside(self):
        for ev in [event(4), event(21), event(13, "in"), event(13, "pre", "STATUS_POSTPONED")]:
            self.assertEqual(eligible_games({"events": [ev]}, NOW), [])
        self.assertEqual(len(eligible_games({"events": [event()]}, NOW)), 1)

    def test_only_explicit_complete_confirmation(self):
        self.assertEqual(nba_lineups(feed(), "ATL", "BOS")["home"]["status"], "CONFIRMED")
        for f in [feed("Expected"), feed("Confirmed", 4), feed("Unknown")]:
            self.assertNotEqual(nba_lineups(f, "ATL", "BOS")["home"]["status"], "CONFIRMED")
        self.assertEqual(nba_lineups(feed(), "BOS", "ATL")["home"]["status"], "UNAVAILABLE")
        f = feed()
        f["games"].append(f["games"][0])
        self.assertEqual(nba_lineups(f, "ATL", "BOS")["home"]["status"], "UNAVAILABLE")

    def test_late_scratch_and_missing_group_are_flagged(self):
        g = eligible_games({"events": [event()]}, NOW)[0]
        groups = injury_groups({"injuries": [{"team": {"id": "1"}, "injuries": [
            {"athlete": {"id": "999", "displayName": "home player 0"}, "status": "Out"}]}]})
        row = audit_game(g, groups, nba_lineups(feed(), "ATL", "BOS"), {}, NOW.isoformat(), NOW)
        self.assertEqual(row["status"], "REVIEW_REQUIRED")
        self.assertTrue(row["target_window"])
        self.assertEqual(row["teams"]["away"]["injury_status"], "UNVERIFIED")
        self.assertEqual(row["teams"]["home"]["starter_injury_conflicts"], ["home player 0"])
        self.assertEqual(row["teams"]["home"]["changes"][0]["now"], "OUT")
        self.assertIsNone(audit_game(g, groups, nba_lineups(feed(), "ATL", "BOS"), {},
                                     NOW.isoformat(), NOW + timedelta(minutes=14)))

    def test_append_and_latest_report(self):
        g = eligible_games({"events": [event()]}, NOW)[0]
        with tempfile.TemporaryDirectory() as tmp:
            root, public = Path(tmp) / "history", Path(tmp) / "public"
            for now in (NOW, NOW + timedelta(minutes=1)):
                row = audit_game(g, {}, nba_lineups({}, "ATL", "BOS"), {}, None, now)
                save_snapshot({"date": "2026-12-02", "checked_at_utc": now.isoformat(),
                               "games": [row], "errors": {}}, root)
            self.assertEqual(len(list(root.rglob("*.json"))), 2)
            self.assertEqual(latest_games("2026-12-02", root)[0]["minutes_to_tip"], 12)
            publish("2026-12-02", root, public)
            self.assertIn("REVIEW_REQUIRED", (public / "2026-12-02.html").read_text())


if __name__ == "__main__":
    unittest.main()
