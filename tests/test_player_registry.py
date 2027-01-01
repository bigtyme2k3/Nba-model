import unittest
from copy import deepcopy
from datetime import date, datetime, timezone

from player_registry import (
    ID_NAMESPACE, RegistryError, audit, roster_payload_rows, name_key,
)

SLATE = date(2027, 1, 1)
NOW = datetime(2027, 1, 1, 17, 0, tzinfo=timezone.utc)
A, H = "Atlanta Hawks", "Charlotte Hornets"


def box(name="Alex Example", pid="101", game="2026-12-29", **kwargs):
    return {"game_date": game, "team_location": "Atlanta", "team_name": "Hawks",
            "team_abbr": "ATL", "player_id": pid, "player_name": name, "source": "espn_api", **kwargs}


def old(name="Alex Example", pid="101", game="2026-04-01", **kwargs):
    return {"game_date": game, "team_location": "Atlanta", "team_name": "Hawks",
            "team_abbreviation": "ATL", "athlete_display_name": name, "athlete_id": pid, **kwargs}


def injury(name="Alex Example", **kwargs):
    return {"game_date": SLATE.isoformat(), "team": "", "player": name, "player_id": "",
            "source": "espn_league", "scraped_at": "2027-01-01T14:20Z", "status": "Out", **kwargs}


def roster(name="Alex Example", pid="", t=H, time="2027-01-01T16:00Z", **kwargs):
    return {"kind": "ROSTER", "observed_at": time, "effective_at": time,
            "team": t, "previous_team": "", "player": name, "player_id": pid,
            "id_namespace": ID_NAMESPACE if pid else "", "source": "fixture", **kwargs}


def trade(name="Alex Example", effective="2026-12-31T23:00Z", **kwargs):
    return roster(name, **({"kind": "TRANSACTION", "previous_team": A,
                           "effective_at": effective} | kwargs))


def run(current=None, hoopr=None, evidence=None, injuries=None, as_of=NOW):
    return audit(current if current is not None else [box()], hoopr or [], evidence or [],
                 injuries if injuries is not None else [injury()], SLATE, as_of)


def match(**kwargs):
    return run(**kwargs)["enriched_injury_rows"][0]["identity"]


class RegistryTests(unittest.TestCase):
    def test_recent_candidate_and_no_override(self):
        hit = match()
        self.assertEqual((hit["team_candidate"], hit["player_id"]), (A, "101"))
        self.assertEqual(hit["resolution"], "RECENT_HISTORY_CANDIDATE")
        self.assertFalse(hit["membership_verified"])
        self.assertFalse(hit["model_override"])

    def test_old_hoopr_id_same_namespace(self):
        hit = match(current=[], hoopr=[old()])
        self.assertEqual(hit["resolution"], "STALE_HISTORY_CANDIDATE")
        self.assertEqual(hit["id_namespace"], ID_NAMESPACE)

    def test_excludes_exhibition_and_blank_team_total(self):
        r = run(current=[], hoopr=[old(name="",pid=""), old(team_location="World",team_name="World",team_abbreviation="WORLD")])
        self.assertEqual(r["history_rows"], 0)
        self.assertEqual(r["hoopr_nonplayer_rows_excluded"], 1)
        self.assertEqual(r["hoopr_exhibition_rows_excluded"], 1)

    def test_same_day_and_future_not_used(self):
        self.assertEqual(match(current=[box(game="2027-01-01"), box(game="2027-01-02")])["resolution"], "UNMATCHED")

    def test_historical_collision(self):
        self.assertEqual(match(current=[box(pid="101"), box(pid="102")])["resolution"], "AMBIGUOUS_OR_MISSING_NAME")

    def test_recent_roster_can_update_old_team(self):
        hit = match(evidence=[roster()])
        self.assertEqual(hit["team_candidate"], H)
        self.assertEqual(hit["id_evidence"], "HISTORICAL_ESPN_ID")
        self.assertEqual(hit["team_evidence"], "ROSTER")
        self.assertFalse(hit["membership_verified"])

    def test_roster_adds_new_player(self):
        hit = match(current=[], evidence=[roster(pid="999")])
        self.assertEqual((hit["team_candidate"], hit["player_id"]), (H, "999"))
        self.assertEqual(hit["id_evidence"], "SUPPLIED_ESPN_ID")

    def test_team_only_keeps_id_blank(self):
        hit = match(current=[], evidence=[roster()])
        self.assertEqual(hit["resolution"], "REVIEWED_TEAM_ONLY")
        self.assertIsNone(hit["player_id"])

    def test_transaction_reassigns_without_rewriting_history(self):
        hit = match(evidence=[trade()])
        self.assertEqual(hit["team_candidate"], H)
        self.assertEqual(hit["latest_box_team"], A)
        self.assertEqual(hit["team_evidence"], "TRANSACTION")

    def test_transaction_predecessor_conflict(self):
        hit = match(evidence=[trade(previous_team="Boston Celtics")])
        self.assertEqual(hit["resolution"], "TRANSACTION_PRIOR_TEAM_CONFLICT")
        self.assertIsNone(hit["team_candidate"])

    def test_older_trade_does_not_override_later_box(self):
        hit = match(evidence=[trade(effective="2026-12-28T23:00Z")])
        self.assertEqual(hit["resolution"], "TEAM_EVIDENCE_CONFLICT")

    def test_tied_conflicting_team_assertions(self):
        hit = match(evidence=[roster(), roster(t=A)])
        self.assertEqual(hit["resolution"], "TEAM_EVIDENCE_CONFLICT")
        self.assertIsNone(hit["team_candidate"])

    def test_late_stale_evidence_excluded(self):
        r = run(evidence=[roster(time="2027-01-01T17:01Z"), roster(time="2026-12-31T16:59Z")])
        self.assertEqual(r["excluded_evidence_rows"], 2)
        self.assertEqual(r["enriched_injury_rows"][0]["identity"]["team_candidate"], A)

    def test_id_conflict_and_invalid_namespace(self):
        self.assertEqual(match(evidence=[roster(pid="999")])["resolution"], "AMBIGUOUS_OR_MISSING_NAME")
        with self.assertRaises(RegistryError):
            run(evidence=[roster(pid="999", id_namespace="NBA_PLAYER")])

    def test_new_name_cannot_reuse_unrelated_existing_id(self):
        hit = match(evidence=[roster(name="Unrelated Example", pid="101")])
        self.assertEqual(hit["resolution"], "SUPPLIED_ID_NAME_CONFLICT")
        self.assertIsNone(hit["player_id"])

    def test_latest_box_team_conflict(self):
        conflict = box(team_location="Charlotte", team_name="Hornets", team_abbr="CHA")
        self.assertEqual(match(current=[box(), conflict])["resolution"], "AMBIGUOUS_LATEST_BOX")

    def test_reject_bad_history_team_or_id(self):
        for r in (box(team_abbr="CHA"), box(pid="101.0"), box(team_name="Unknown")):
            with self.subTest(r=r), self.assertRaises(RegistryError):
                run(current=[r])

    def test_unattributed_current_ignored(self):
        self.assertEqual(match(current=[box(source="other")])["resolution"], "UNMATCHED")

    def test_exact_normalization_does_not_remove_suffix(self):
        self.assertEqual(name_key("Bláir Example Jr."), name_key("Blair Example Jr"))
        self.assertNotEqual(name_key("Blair Example Jr"), name_key("Blair Example"))

    def test_raw_conflict_preserved(self):
        raw = injury(team=H, player_id="777")
        original = deepcopy(raw)
        r = run(injuries=[raw])["enriched_injury_rows"][0]
        self.assertEqual(r["original"], original)
        self.assertEqual(raw, original)
        self.assertEqual(r["identity"]["resolution"], "RAW_IDENTITY_CONFLICT")
        self.assertIsNone(r["identity"]["player_id"])

    def test_input_wrong_slate_and_future_capture(self):
        for r in (injury(game_date="2026-12-31"), injury(scraped_at="2027-01-01T18:01Z")):
            with self.assertRaises(RegistryError):
                run(injuries=[r])
        with self.assertRaises(RegistryError):
            run(as_of=datetime(2027, 1, 2, 17, tzinfo=timezone.utc))

    def test_naive_timestamp_and_reversed_observation_rejected(self):
        for r in (roster(time="2027-01-01T16:00"), trade(effective="2027-01-01T17:30Z")):
            with self.assertRaises(RegistryError):
                run(evidence=[r])

    def test_roster_adapter_metadata_and_status(self):
        payload = {"season":{"year":2027}, "team":{"id":"1"}, "athletes":[
            {"id":"101", "displayName":"Alex Example","status":{"name":"Active"}}]}
        rows = roster_payload_rows(payload, team_id=1, observed_at="2027-01-01T16:00Z",
                                   source="fixture", expected_season=2027)
        hit = match(evidence=rows)
        self.assertEqual(hit["roster_status"], "Active")
        self.assertFalse(hit["membership_verified"])
        for bad in (payload | {"season":{"year":2026}}, payload | {"team":{"id":"2"}},
                    payload | {"athletes":[]}, payload | {"athletes":payload["athletes"]*2}):
            with self.assertRaises(RegistryError):
                roster_payload_rows(bad, team_id=1, observed_at="2027-01-01T16:00Z",
                                    source="fixture", expected_season=2027)

    def test_partial_roster_never_claims_coverage(self):
        r = run(evidence=[roster()], injuries=[injury(),injury("Other Example")])
        self.assertEqual(r["candidate_both_rows"], 1)
        self.assertEqual(r["teams_with_any_roster_assertions"], 1)
        self.assertFalse(r["roster_coverage_verified"])
        self.assertEqual(r["injury_rows"], 2)


if __name__ == "__main__":
    unittest.main()
