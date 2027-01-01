import csv
import gzip
import io
import tempfile
import unittest
from copy import deepcopy
from datetime import date, datetime, timezone
from pathlib import Path

from player_registry import IdentitySeed, RegistryError, audit
from registry_shadow_refresh import (
    digest, inspect_bundle, load_injuries, run_daily, seed_from_release, slate_teams,
)
from teams import TEAM_ESPN_ID

DAY = date(2027, 1, 1)
ASOF = datetime(2027, 1, 1, 17, 0, tzinfo=timezone.utc)
A, H = "Atlanta Hawks", "Charlotte Hornets"
SEED_URL = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_rosters/rosters_2027.csv"


def history(name="Alex Example", pid="101", **changes):
    return {"game_date": "2026-12-29", "team_location": "Atlanta", "team_name": "Hawks",
            "team_abbr": "ATL", "player_id": pid, "player_name": name, "source": "espn_api", **changes}


def injury(name="Alex Example", **changes):
    return {"game_date": DAY.isoformat(), "team": "", "player": name, "player_id": "",
            "source": "espn_league", "scraped_at": "2027-01-01T14:20:08.753Z",
            "severity": "OUT", **changes}


def capture(t=A, name="Alex Example", pid="101", source_as_of="2027-01-01T15:00Z", **changes):
    tid = str(TEAM_ESPN_ID[t])
    return {"team_id": tid, "observed_at": "2027-01-01T16:00Z", "source_as_of": source_as_of,
            "source": "fictional fixture",
            "payload": {"season":{"year":2027}, "team":{"id":tid}, "athletes":[
                {"id":pid,"displayName":name,"status":{"name":"Active"}}]}, **changes}


def run(captures=None, hist=None, rows=None, seeds=(), evidence=()):
    return run_daily([history()] if hist is None else hist, [], evidence,
                     [injury()] if rows is None else rows, DAY, ASOF, {A,H},
                     bundle={"captures":captures} if captures is not None else None,
                     release_seeds=seeds)


def identity(result):
    return result["registry_audit"]["enriched_injury_rows"][0]["identity"]


def seed_csv():
    return b"season,team_id,athlete_id,display_name,full_name\n2027,1,999,New Example,New Example\n"


def seed_meta(raw):
    return {"sha256": digest(raw), "retrieved_at":"2027-01-01T15:00Z", "source_url":SEED_URL}


class RefreshTests(unittest.TestCase):
    def test_missing_roster_history_is_not_fresh(self):
        r = run()
        q = r["injury_identity_quality"]
        self.assertEqual(q["candidate_both_rows"], 1)
        self.assertEqual(q["raw_team_missing_or_invalid"], 1)
        self.assertEqual(q["raw_id_missing_or_invalid"], 1)
        self.assertEqual(q["fresh_roster_listing_matches"], 0)
        self.assertFalse(q["injury_submission_verified"])
        self.assertEqual(r["roster_snapshot"]["team_state_counts"], {"MISSING":30})
        self.assertEqual(q["status"], "REVIEW_REQUIRED")

    def test_fresh_snapshot_can_update_team_without_claiming_availability(self):
        original = injury()
        copy = deepcopy(original)
        r = run([capture(H)], rows=[original])
        hit = identity(r)
        self.assertEqual(hit["team_candidate"], H)
        self.assertEqual(hit["team_evidence"], "ROSTER_SNAPSHOT")
        self.assertEqual(hit["team_effective_at"], "2027-01-01T15:00:00+00:00")
        self.assertEqual(hit["team_observed_at"], "2027-01-01T16:00:00+00:00")
        self.assertEqual(r["injury_identity_quality"]["fresh_roster_listing_matches"], 1)
        self.assertEqual(r["slate_teams"][H]["candidate_injury_rows"], 1)
        self.assertFalse(hit["membership_verified"])
        self.assertFalse(r["registry_audit"]["enriched_injury_rows"][0]["injury_availability_verified"])
        self.assertEqual(original,copy)
        self.assertFalse(r["model_override"])

    def test_unknown_source_time_never_team_assertion(self):
        r = run([capture(H, source_as_of=None)])
        self.assertEqual(r["roster_snapshot"]["team_states"][H]["status"], "SOURCE_TIME_UNKNOWN")
        self.assertEqual(identity(r)["team_candidate"], A)
        self.assertEqual(r["injury_identity_quality"]["fresh_roster_listing_matches"], 0)

    def test_stale_capture_new_identity_only(self):
        r = run([capture(H, "New Example", "999", "2026-12-30T15:00Z")], hist=[], rows=[injury("New Example")])
        self.assertEqual(r["roster_snapshot"]["team_states"][H]["status"], "STALE_SOURCE")
        self.assertEqual(identity(r)["resolution"], "ID_ONLY_SEED")
        self.assertEqual(identity(r)["player_id"], "999")
        self.assertIsNone(identity(r)["team_candidate"])

    def test_future_acquisition_or_source_never_used(self):
        for cap in (capture(H, observed_at="2027-01-01T17:01Z"),
                    capture(H, source_as_of="2027-01-01T16:01Z")):
            r = run([cap], hist=[])
            self.assertEqual(r["roster_snapshot"]["team_states"][H]["status"], "FUTURE_OR_INCONSISTENT_TIME")
            self.assertEqual(identity(r)["resolution"], "UNMATCHED")

    def test_duplicate_team_captures_reject_both(self):
        r = run([capture(H), capture(H, name="Other Example",pid="102")])
        self.assertEqual(r["roster_snapshot"]["team_states"][H]["status"], "DUPLICATE_CAPTURE")
        self.assertEqual(identity(r)["team_candidate"], A)

    def test_cross_team_id_conflict_suppresses_even_history(self):
        r = run([capture(A), capture(H)])
        self.assertEqual(r["roster_snapshot"]["cross_team_conflicting_ids"], 1)
        self.assertEqual(identity(r)["resolution"], "ROSTER_SNAPSHOT_IDENTITY_CONFLICT")
        self.assertIsNone(identity(r)["team_candidate"])
        self.assertEqual(r["injury_identity_quality"]["candidate_both_rows"], 0)
        self.assertEqual(r["registry_audit"]["resolution_counts"], {"ROSTER_SNAPSHOT_IDENTITY_CONFLICT":1})

    def test_cross_team_name_conflict_different_ids(self):
        r = run([capture(A), capture(H,pid="102")])
        self.assertEqual(identity(r)["resolution"], "ROSTER_SNAPSHOT_IDENTITY_CONFLICT")
        self.assertEqual(r["roster_snapshot"]["cross_team_conflicting_names"], 1)

    def test_wrong_season_and_empty_payload_diagnostics(self):
        for payload in ({"season":{"year":2026},"athletes":[{"id":"101","displayName":"Alex Example"}]},
                        {"season":{"year":2027},"athletes":[]}):
            r = run([capture(H, payload=payload)])
            self.assertEqual(r["roster_snapshot"]["team_states"][H]["status"], "INVALID")
            self.assertEqual(identity(r)["team_candidate"], A)

    def test_all_30_nonempty_structure_still_not_verified(self):
        captures = [capture(t,f"Example {i}",str(1000+i)) for i,t in enumerate(TEAM_ESPN_ID)]
        rows = [injury(f"Example {i}",team=t,player_id=str(1000+i)) for i,t in enumerate(TEAM_ESPN_ID)]
        r = run(captures, hist=[], rows=rows)
        self.assertTrue(r["roster_snapshot"]["structurally_complete"])
        self.assertEqual(r["roster_snapshot"]["teams_fresh_declared"],30)
        self.assertEqual(r["injury_identity_quality"]["fresh_roster_listing_matches"],30)
        self.assertFalse(r["roster_snapshot"]["membership_verified"])
        self.assertFalse(r["injury_identity_quality"]["injury_submission_verified"])
        self.assertEqual(r["injury_identity_quality"]["status"],"FIELDS_COMPLETE_NOT_VERIFIED")

    def test_empty_feed_unknown(self):
        self.assertEqual(run(rows=[])["injury_identity_quality"]["status"],"EMPTY_UNKNOWN")

    def test_raw_conflict_and_duplicates_not_hidden(self):
        r = run([capture(A)],rows=[injury(team=H),injury()])
        q = r["injury_identity_quality"]
        self.assertEqual(q["raw_duplicate_name_rows"],2)
        self.assertEqual(q["unresolved_identity_rows"],1)
        self.assertEqual(q["status"], "REVIEW_REQUIRED")

    def test_release_seed_id_only_and_hash_check(self):
        raw = seed_csv()
        seeds, m = seed_from_release(raw, seed_meta(raw), DAY, ASOF)
        self.assertEqual(m["role"],"IDENTITY_ONLY")
        r = run(hist=[],rows=[injury("New Example")],seeds=seeds)
        self.assertEqual(identity(r)["player_id"],"999")
        self.assertIsNone(identity(r)["team_candidate"])
        self.assertEqual(identity(r)["id_evidence"],"ROSTER_SEED_ESPN_ID")
        self.assertEqual(r["injury_identity_quality"]["candidate_both_rows"],0)
        with self.assertRaises(RegistryError):
            seed_from_release(raw+b"\n",seed_meta(raw),DAY,ASOF)

    def test_seed_source_and_time_guards(self):
        raw=seed_csv()
        for patch in ({"retrieved_at":"2027-01-01T17:01Z"},{"source_url":"https://example.com/roster.csv"},
                      {"source_url": SEED_URL.replace("2027","2026")}):
            with self.subTest(patch=patch),self.assertRaises(RegistryError):
                seed_from_release(raw,seed_meta(raw)|patch,DAY,ASOF)

    def test_seed_same_id_wrong_name_fail_closed(self):
        r = run(seeds=[IdentitySeed("Other Example","101","fixture")])
        self.assertEqual(identity(r)["resolution"],"SEED_ID_NAME_CONFLICT")
        self.assertIsNone(identity(r)["player_id"])

    def test_seed_ambiguity_does_not_guess(self):
        r = run(seeds=[IdentitySeed("Alex Example","999","fixture")])
        self.assertEqual(identity(r)["resolution"],"AMBIGUOUS_OR_MISSING_NAME")

    def test_immutable_archive_filename_bound(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"injuries_20270101T142008Z.csv.gz"
            out=io.StringIO(); row=injury()
            w=csv.DictWriter(out,fieldnames=row.keys());w.writeheader();w.writerow(row)
            p.write_bytes(gzip.compress(out.getvalue().encode()))
            rs,m=load_injuries(p,ASOF)
            self.assertEqual(rs,[row])
            self.assertEqual(m["archive_capture_upper_bound"],"2027-01-01T14:20:09+00:00")
            with self.assertRaises(RegistryError):
                load_injuries(p,datetime(2027,1,1,14,20,8,tzinfo=timezone.utc))

    def test_later_slate_scope_and_duplicate_team_rejected(self):
        payload={"date":DAY.isoformat(),"generated":"2027-01-01T16:00Z","games":[{"away":{"name":A},"home":{"name":H}}]}
        self.assertEqual(slate_teams(payload,DAY,ASOF),{A,H})
        for bad in (payload|{"generated":"2027-01-01T18:00Z"},payload|{"games":payload["games"]*2}):
            with self.assertRaises(RegistryError):
                slate_teams(bad,DAY,ASOF)


if __name__ == "__main__":
    unittest.main()
