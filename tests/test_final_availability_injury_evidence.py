import unittest
from unittest.mock import patch

from final_availability import (
    audit_game, capture, collect_injury_evidence, eligible_games, injury_groups,
    nba_lineups, reconcile_starters, team_injury_group, fetch_team_injuries,
    classify_team_payload, fetch_team_injury_attempt,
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
        def attempt(tid):
            group = fallback(tid) if fallback else None
            return group, {"result": group["quality"] if group else "TRANSPORT_ERROR",
                           "received_at_utc": NOW.isoformat(), "named_rows": len(group["rows"]) if group else 0}
        with patch("final_availability.fetch_team_injury_attempt", side_effect=attempt) as f:
            result = collect_injury_evidence(payload, nba or self.nba, [self.game])
            return (*result, sorted(c.args[0] for c in f.call_args_list))

    def test_explicit_team_groups_keep_coverage(self):
        payload = {"injuries": [{"team": {"id": "1"}, "injuries": [item()]},
                                {"team": {"id": "2"}, "injuries": []}]}
        groups, summary, unresolved, checked = self.collect(payload)
        self.assertEqual(checked, ["2"])
        self.assertEqual(summary["explicit_team_reports"], 1)
        self.assertTrue(groups["1"]["verified"])
        self.assertFalse(groups["2"]["verified"])
        self.assertEqual(summary["teams"]["2"]["league_result"], "EMPTY")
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
        self.assertFalse(groups["1"]["verified"])
        self.assertEqual(len(groups["1"]["rows"]), 2)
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
        self.assertEqual(a["injury_evidence"]["teams"]["1"]["fallback"]["result"], "POSITIVE")
        self.assertEqual(a["injury_evidence"]["teams"]["2"]["fallback"]["result"], "EMPTY")
        self.assertEqual(a["source_receipts"]["league_attempt_completed_at_utc"], NOW.isoformat())
        self.assertEqual(a["games"][0]["teams"]["home"]["injury_status"], "REPORTED")
        self.assertEqual(a["games"][0]["teams"]["away"]["injury_status"], "UNVERIFIED")
        self.assertEqual(a["unresolved_injury_rows"][0]["name"], "Other Player")
        self.assertEqual(a["games"][0]["status"], "REVIEW_REQUIRED")

    def test_malformed_and_duplicate_group_rows_fail_closed(self):
        groups = injury_groups({"injuries": [{"team": {"id": "1"}, "injuries": [
            item(), None, item(status="Questionable")]}]})
        self.assertFalse(groups["1"]["verified"])
        self.assertEqual(len(groups["1"]["rows"]), 2)

    def test_empty_explicit_team_is_unknown_and_positive_fallback_can_recover(self):
        payload = {"injuries": [{"team": {"id": "1"}, "injuries": []}]}
        positive = team_injury_group({"team": {"id": "1"}, "injuries": [item()]}, "1")
        groups, summary, _, checked = self.collect(payload, fallback=lambda tid: positive if tid == "1" else None)
        self.assertEqual(checked, ["1", "2"])
        self.assertTrue(groups["1"]["verified"])
        self.assertEqual(summary["teams"]["1"]["league_result"], "EMPTY")
        self.assertEqual(summary["teams"]["1"]["fallback"]["result"], "POSITIVE")
        self.assertFalse(summary["teams"]["2"]["reported"])

    def test_explicit_malformed_conflict_never_replaced_by_fallback(self):
        payload = {"injuries": [{"team": {"id": "1"}, "injuries": [
            item("Alice", pid="123"), item("Bob", pid="123")]}]}
        groups, summary, _, checked = self.collect(payload)
        self.assertNotIn("1", checked)
        self.assertFalse(groups["1"]["verified"])
        self.assertEqual(summary["teams"]["1"]["league_result"], "INVALID_OR_CONFLICTING_ROWS")

    def test_fallback_response_types(self):
        cases = [
            (None, "MALFORMED_RESPONSE"),
            ({"injuries": [item()]}, "MISSING_TEAM_ID"),
            ({"team": {"id": "2"}, "injuries": [item()]}, "TEAM_ID_MISMATCH"),
            ({"team": {"id": "1"}, "injuries": []}, "EMPTY"),
            ({"injuries": [{"team": {"id": "1"}, "injuries": [item()]}, item("Flat")]},
             "AMBIGUOUS_GROUP_SHAPE"),
            ({"team": {"id": "1"}, "injuries": [dict(item(), team={"id":"2"})]},
             "INVALID_OR_CONFLICTING_ROWS"),
        ]
        for payload, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(classify_team_payload(payload, "1"), (None, expected))
        with patch("final_availability.get_json", side_effect=OSError("offline")), \
             patch("final_availability.utcnow", return_value=NOW):
            group, attempt = fetch_team_injury_attempt("1")
        self.assertIsNone(group)
        self.assertEqual(attempt, {"result":"TRANSPORT_ERROR","received_at_utc":NOW.isoformat(),"named_rows":0})

    def test_duplicate_unscoped_disagreement_downgrades_explicit_group(self):
        payload = {"injuries": [{"team": {"id": "1"}, "injuries": [item(status="Available")]},
                                 item(status="Out"), item(status="Questionable")]}
        groups, summary, unresolved, _ = self.collect(payload)
        self.assertFalse(groups["1"]["verified"])
        self.assertEqual(summary["teams"]["1"]["final_result"], "UNRESOLVED_NAME_CONFLICT")
        self.assertEqual(len(unresolved), 2)
        row = audit_game(self.game, groups, nba_lineups(self.nba, "ATL", "BOS"), {}, NOW.isoformat(), NOW)
        self.assertIn("home player 0", row["teams"]["home"]["starter_injury_conflicts"])
        self.assertEqual(row["teams"]["home"]["starter_reconciliation"][0]["advisory_status"], "UNRESOLVED_DUPLICATE")

    def test_malformed_group_available_never_clears_out(self):
        groups = injury_groups({"injuries": [{"team": {"id": "1"}, "injuries": [
            item(status="Available"), None]}]})
        row = audit_game(self.game, groups, nba_lineups(self.nba,"ATL","BOS"),
                         {("atlantahawks","homeplayer0"):"OUT"}, NOW.isoformat(), NOW)
        self.assertEqual(row["teams"]["home"]["starter_reconciliation"][0]["advisory_status"], "UNRESOLVED_OUT_CONFLICT")
        self.assertEqual(row["teams"]["home"]["injury_status"], "UNVERIFIED")

    def test_conflicting_explicit_item_scope_is_not_joined(self):
        payload = {"injuries": [dict(item(), team={"id": "2"})]}
        groups, summary, unresolved, _ = self.collect(payload)
        self.assertEqual(groups, {})
        self.assertEqual(len(unresolved), 1)
        self.assertEqual(summary["advisory_roster_matches"], 0)

    def test_matching_name_different_espn_id_is_conflicting(self):
        payload = {"injuries": [{"team": {"id": "1"}, "injuries": [item(pid="123")]}, item(pid="456")]}
        groups, summary, _, _ = self.collect(payload)
        self.assertFalse(groups["1"]["verified"])
        self.assertEqual(summary["teams"]["1"]["final_result"], "UNRESOLVED_NAME_CONFLICT")


if __name__ == "__main__":
    unittest.main()
