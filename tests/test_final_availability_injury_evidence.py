import unittest
from unittest.mock import patch

from final_availability import (
    audit_game, capture, collect_injury_evidence, eligible_games, injury_groups,
    nba_lineups, reconcile_starters, team_injury_group, fetch_team_injuries,
)
try:
    from test_final_availability import NOW, TEAM, event, feed
except ImportError:
    from tests.test_final_availability import NOW, TEAM, event, feed


def item(name="home player 0", status="Out", pid=""):
    return {"athlete": {"displayName": name, "id": pid}, "status": status}


def official_feed():
    f = feed()
    for p in f["games"][0]["awayTeam"]["players"]:
        p["personId"] += 100
    return f


class FinalInjuryEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.game = eligible_games({"events": [event()]}, NOW)[0]
        self.nba = official_feed()

    def collect(self, payload, fallback=None, nba=None):
        with patch("final_availability.fetch_team_injuries",
                   side_effect=fallback or (lambda _: None)) as f:
            result = collect_injury_evidence(payload, nba or self.nba, [self.game])
            return (*result, sorted(c.args[0] for c in f.call_args_list))

    def test_explicit_team_groups_keep_coverage(self):
        payload = {"injuries": [{"team": {"id": "1"}, "injuries": [item()]},
                                {"team": {"id": "2"}, "injuries": []}]}
        groups, summary, unresolved, checked = self.collect(payload)
        self.assertEqual(checked, [])
        self.assertEqual(summary["explicit_team_reports"], 2)
        self.assertTrue(groups["1"]["verified"])
        self.assertTrue(groups["2"]["verified"])
        self.assertEqual(unresolved, [])

    def test_group_missing_team_and_flat_positive_evidence(self):
        payload = {"injuries": [{"injuries": [item()]}, item("away player 1", "Questionable"),
                                item("Unlisted Player")]}
        groups, summary, unresolved, checked = self.collect(payload)
        self.assertEqual(checked, ["1", "2"])
        self.assertEqual(summary["advisory_roster_matches"], 2)
        self.assertEqual(summary["explicit_team_reports"], 0)
        self.assertEqual(summary["unresolved_rows"], 1)
        self.assertEqual(unresolved[0]["name"], "Unlisted Player")
        self.assertEqual(groups["1"]["rows"][0]["identity_basis"], "NBA_ROSTER_NAME_MATCH_UNVERIFIED")
        self.assertFalse(groups["1"]["verified"])
        row = audit_game(self.game, groups, nba_lineups(self.nba, "ATL", "BOS"),
                         {}, NOW.isoformat(), NOW)
        self.assertEqual(row["teams"]["home"]["injury_status"], "UNVERIFIED")
        self.assertEqual(row["teams"]["home"]["starter_injury_conflicts"], ["home player 0"])
        self.assertEqual(row["teams"]["home"]["starter_reconciliation"][0]["advisory_status"],
                         "UNRESOLVED_OUT_CONFLICT")
        self.assertEqual(row["status"], "REVIEW_REQUIRED")

    def test_bench_or_inactive_roster_name_is_advisory(self):
        self.nba["games"][0]["homeTeam"]["players"].append(
            {"playerName": "Bench Player", "personId": 99, "rosterStatus": "Inactive"})
        groups, summary, _, _ = self.collect({"injuries": [item("Bench Player")]})
        self.assertEqual(summary["advisory_roster_matches"], 1)
        self.assertFalse(groups["1"]["verified"])
        self.assertEqual(groups["1"]["rows"][0]["nba_player_id"], "99")

    def test_ambiguous_names_and_duplicate_reports_never_assign(self):
        self.nba["games"][0]["awayTeam"]["players"][0]["playerName"] = "home player 0"
        payload = {"injuries": [item(), item("home player 1"), item("home player 1", "Questionable")]}
        groups, summary, unresolved, checked = self.collect(payload)
        self.assertEqual(groups, {})
        self.assertEqual(summary["unresolved_rows"], 3)
        self.assertEqual(summary["advisory_roster_matches"], 0)

    def test_wrong_matchup_does_not_associate_roster(self):
        self.nba["games"][0]["awayTeam"]["teamAbbreviation"] = "NYK"
        groups, summary, unresolved, _ = self.collect({"injuries": [item()]})
        self.assertEqual(groups, {})
        self.assertEqual(summary["advisory_roster_matches"], 0)
        self.assertEqual(len(unresolved), 1)

    def test_endpoint_requires_matching_explicit_group_and_nonempty(self):
        self.assertIsNone(team_injury_group({"injuries": [item()]}, "1"))
        self.assertIsNone(team_injury_group({"team": {"id": "1"}, "injuries": []}, "1"))
        self.assertIsNone(team_injury_group({"team": {"id": "2"}, "injuries": [item()]}, "1"))
        self.assertIsNone(team_injury_group({"team": {"id": "2"}, "injuries": [
            {"team": {"id": "1"}, "injuries": [item()]}]}, "1"))
        group = team_injury_group({"team": {"id": "1"}, "injuries": [item()]}, "1")
        self.assertTrue(group["verified"])
        with patch("final_availability.get_json", side_effect=OSError("offline")):
            self.assertIsNone(fetch_team_injuries("1"))
        groups, summary, _, checked = self.collect({"injuries": []},
                                                  fallback=lambda t: group if t == "1" else None)
        self.assertEqual(checked, ["1", "2"])
        self.assertEqual(summary["explicit_team_reports"], 1)
        self.assertTrue(groups["1"]["verified"])
        self.assertNotIn("2", groups)

    def test_conflicting_advisory_row_downgrades_existing_report(self):
        payload = {"injuries": [{"team": {"id": "1"}, "injuries": [item(status="Available")]},
                                item(status="Out")]}
        groups, _, _, _ = self.collect(payload)
        self.assertFalse(groups["1"]["verified"])
        self.assertEqual(len(groups["1"]["rows"]), 2)
        row = audit_game(self.game, groups, nba_lineups(self.nba, "ATL", "BOS"),
                         {}, NOW.isoformat(), NOW)
        self.assertEqual(row["teams"]["home"]["starter_reconciliation"][0]["advisory_status"],
                         "UNRESOLVED_DUPLICATE")

    def test_weak_available_cannot_clear_confirmed_starter_out_conflict(self):
        groups, _, _, _ = self.collect({"injuries": [item(status="Available")]})
        baseline = {("atlantahawks", "homeplayer0"): "OUT"}
        starters = nba_lineups(self.nba, "ATL", "BOS")["home"]
        r = reconcile_starters(starters, groups["1"]["rows"], baseline, TEAM["home"])
        self.assertEqual(r[0]["advisory_status"], "UNRESOLVED_OUT_CONFLICT")
        self.assertFalse(r[0]["model_override"])

    def test_capture_publishes_evidence_summary_and_preserves_missing_coverage(self):
        board = {"events": [event()]}
        league = {"injuries": [item(), item("Other Player")]}
        def source(url):
            if "/scoreboard?" in url:
                return board
            if "/teams/1/injuries" in url:
                return {"team": {"id": "1"}, "injuries": [item()]}
            if "/teams/2/injuries" in url:
                return {"team": {"id": "2"}, "injuries": []}
            if url.endswith("/injuries"):
                return league
            return self.nba
        with patch("final_availability.resolve_target_date", return_value="2026-12-02"), \
             patch("final_availability.get_json", side_effect=source), \
             patch("final_availability.read_baseline", return_value=({}, NOW.isoformat())), \
             patch("final_availability.utcnow", return_value=NOW):
            a = capture("2026-12-02")
        self.assertEqual(a["injury_evidence"]["explicit_team_reports"], 1)
        self.assertEqual(a["injury_evidence"]["unresolved_rows"], 1)
        self.assertEqual(a["games"][0]["teams"]["home"]["injury_status"], "REPORTED")
        self.assertEqual(a["games"][0]["teams"]["away"]["injury_status"], "UNVERIFIED")
        self.assertEqual(a["unresolved_injury_rows"][0]["name"], "Other Player")
        self.assertEqual(a["games"][0]["status"], "REVIEW_REQUIRED")

    def test_malformed_and_duplicate_group_rows_fail_closed(self):
        groups = injury_groups({"injuries": [{"team": {"id": "1"}, "injuries": [
            item(), None, item(status="Questionable")]}]})
        self.assertFalse(groups["1"]["verified"])
        self.assertEqual(len(groups["1"]["rows"]), 2)


if __name__ == "__main__":
    unittest.main()
