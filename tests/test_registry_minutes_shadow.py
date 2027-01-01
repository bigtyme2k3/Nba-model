import copy
import unittest
from datetime import date

import pandas as pd

from registry_minutes_shadow import prepare_guard, replay, paired_minutes, profiles_before

DAY = date(2027, 1, 1)
T, U = "Boston Celtics", "New York Knicks"


def profile(name, ident, team=T, mins=24):
    return {"player": name, "player_id": ident, "team": team, "pos": "G",
            "projected_minutes": mins, "mpg": mins, "last_game_date": "2026-12-31",
            "projected_role": "BENCH", "rotation_stability_score": 80, "usage": .2}


def report(profiles, injuries=()):
    index = {p["player"].lower().replace(" ", ""):
             {"player_id": p["player_id"], "team_candidate": p["team"],
              "latest_box_date": "2026-12-31"} for p in profiles}
    return {"registry_audit": {"registry": index, "enriched_injury_rows": [
        {"original": {"player": n, "severity": s, "team": "", "player_id": "", "is_out": "True" if s == "OUT" else "False"},
         "identity": dict(index.get(n.lower().replace(" ", ""), {}))} for n, s in injuries]},
        "roster_snapshot": {"team_states": {t: {"status": "MISSING"} for t in (T, U)}}}


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.ps = [profile("Alex One", "101"), profile("Bob Two", "102"),
                   profile("Chris Three", "103", U)]
        self.expected = {T, U}

    def guard(self, report, profiles=None, fresh=()):
        return prepare_guard(pd.DataFrame(self.ps if profiles is None else profiles), report, DAY, self.expected, fresh)

    def test_clean_rows_explicit_id_and_team(self):
        rs, states, counts = self.guard(report(self.ps, [("Alex One", "OUT")]))
        self.assertEqual((rs[T][0]["player_id"], rs[T][0]["team"]), ("101", T))
        self.assertEqual(states[T]["guard_status"], "HISTORICAL_REPLAY_ONLY")
        self.assertFalse(states[T]["membership_verified"])
        self.assertEqual(counts["HISTORICAL_PROFILE_MATCH"], 1)

    def test_unmatched_row_no_donation(self):
        rs, states, counts = self.guard(report(self.ps, [("Unknown Name", "OUT")]))
        self.assertFalse(rs[T])
        self.assertEqual(counts["UNASSIGNED_NO_PROFILE"], 1)

    def test_conflict_blocks_affected_team_only(self):
        r = report(self.ps, [("Alex One", "OUT")])
        r["registry_audit"]["enriched_injury_rows"][0]["identity"]["team_candidate"] = U
        _, states, _ = self.guard(r)
        self.assertEqual(states[T]["guard_status"], "BLOCKED")
        self.assertEqual(states[U]["guard_status"], "BLOCKED")

    def test_id_conflict_does_not_reallocate(self):
        r = report(self.ps, [("Alex One", "OUT")])
        r["registry_audit"]["enriched_injury_rows"][0]["identity"]["player_id"] = "102"
        _, states, _ = self.guard(r)
        self.assertEqual(states[T]["guard_status"], "BLOCKED")
        self.assertEqual(states[U]["guard_status"], "HISTORICAL_REPLAY_ONLY")

    def test_duplicate_statuses_deduplicated(self):
        rs, states, counts = self.guard(report(self.ps, [("Alex One", "OUT"), ("Alex One", "OUT")]))
        self.assertEqual(len(rs[T]), 1)
        self.assertEqual(counts["DUPLICATE_STATUS_COLLAPSED"], 1)
        self.assertEqual(states[T]["guard_status"], "HISTORICAL_REPLAY_ONLY")

    def test_conflicting_statuses_block(self):
        _, states, counts = self.guard(report(self.ps, [("Alex One", "OUT"), ("Alex One", "QUESTIONABLE")]))
        self.assertEqual(states[T]["guard_status"], "BLOCKED")
        self.assertEqual(counts["DUPLICATE_STATUS_CONFLICT"], 2)

    def test_duplicate_profile_id_blocks(self):
        ps = self.ps + [profile("Alex Other", "101", U)]
        _, states, _ = self.guard(report(ps), profiles=ps)
        self.assertEqual(states[T]["guard_status"], "BLOCKED")
        self.assertEqual(states[U]["guard_status"], "BLOCKED")

    def test_inconsistent_recipient_blocks(self):
        r = report(self.ps)
        r["registry_audit"]["registry"]["bobtwo"]["team_candidate"] = U
        _, states, _ = self.guard(r)
        self.assertEqual(states[T]["guard_status"], "BLOCKED")

    def test_missing_projection_with_mpg_fallback_blocks(self):
        ps = copy.deepcopy(self.ps)
        ps[1]["projected_minutes"] = None
        _, states, _ = self.guard(report(ps), profiles=ps)
        self.assertEqual(states[T]["guard_status"], "BLOCKED")

    def test_no_relevant_profiles_blocks(self):
        ps = [p for p in self.ps if p["team"] != U]
        _, states, _ = self.guard(report(ps), profiles=ps)
        self.assertIn("NO_RELEVANT_PROFILES", states[U]["blocking_reasons"])

    def test_nonprior_profile_blocks(self):
        ps = copy.deepcopy(self.ps)
        ps[0]["last_game_date"] = "2027-01-01"
        _, states, _ = self.guard(report(ps), profiles=ps)
        self.assertEqual(states[T]["guard_status"], "BLOCKED")

    def test_inconsistent_out_flag_blocks(self):
        r = report(self.ps, [("Alex One", "OUT")])
        r["registry_audit"]["enriched_injury_rows"][0]["original"]["is_out"] = "False"
        _, states, _ = self.guard(r)
        self.assertEqual(states[T]["guard_status"], "BLOCKED")

    def test_fresh_profile_coverage_not_membership_verification(self):
        r = report(self.ps, [("Alex One", "OUT")])
        r["roster_snapshot"]["team_states"][T]["status"] = "FRESH_DECLARED"
        fresh = [{"team": T, "player_id": "101", "player": "Alex One"}]
        _, states, _ = self.guard(r, fresh=fresh)
        self.assertFalse(states[T]["fresh_profile_listing_coverage_complete"])
        fresh.append({"team": T, "player_id": "102", "player": "Bob Two"})
        _, states, _ = self.guard(r, fresh=fresh)
        self.assertTrue(states[T]["fresh_profile_listing_coverage_complete"])
        self.assertFalse(states[T]["membership_verified"])

    def test_allocator_same_clean_case_no_double_donation(self):
        ps = pd.DataFrame(self.ps)
        r = report(self.ps, [("Alex One", "OUT")])
        raw = [x["original"] for x in r["registry_audit"]["enriched_injury_rows"]]
        rs, _, _ = self.guard(r)
        c, g = replay(ps, raw, DAY, self.expected), replay(ps, rs[T], DAY, self.expected)
        self.assertEqual(c, g)
        self.assertEqual(g["Alex One"]["adjusted_minutes"], 0)
        self.assertGreater(g["Bob Two"]["minutes_received"], 0)
        self.assertNotIn("Chris Three", g)
        self.assertLessEqual(g["Bob Two"]["adjusted_minutes"], 40)

    def test_duplicate_rows_real_allocator_guard_does_not_double_donate(self):
        ps = pd.DataFrame(self.ps + [profile("Dan Four", "104"), profile("Eli Five", "105")])
        r = report(ps.to_dict("records"), [("Alex One", "OUT"), ("Alex One", "OUT")])
        rs, _, _ = self.guard(r, profiles=ps.to_dict("records"))
        raw = [x["original"] for x in r["registry_audit"]["enriched_injury_rows"]]
        c, g = replay(ps, raw, DAY, self.expected), replay(ps, rs[T], DAY, self.expected)
        self.assertGreater(sum(v["minutes_received"] for v in c.values()),
                           sum(v["minutes_received"] for v in g.values()))
        self.assertLessEqual(sum(v["minutes_received"] for v in g.values()), 24.001)

    def test_questionable_never_donates(self):
        r = report(self.ps, [("Alex One", "QUESTIONABLE")])
        rs, _, _ = self.guard(r)
        g = replay(pd.DataFrame(self.ps), rs[T], DAY, self.expected)
        self.assertEqual(g["Alex One"]["minutes_received"], 0)
        self.assertEqual(g["Alex One"]["adjusted_minutes"], 24)


class GradingTests(unittest.TestCase):
    def test_prior_profile_excludes_target_game(self):
        rows = []
        for d, mins in [("2026-12-30", 20), ("2026-12-31", 22), ("2027-01-01", 48)]:
            rows.append({"game_id": d, "game_date": pd.Timestamp(d), "team": T, "player": "Alex One",
                         "player_id": "101", "position": "G", "starter": True, "actual_minutes": mins,
                         "usage_actual": .2, "ts_pct_actual": .5, "pts": 10, "reb": 3, "ast": 2,
                         "threes": 1, "pra": 15})
        p = profiles_before(pd.DataFrame(rows), DAY).iloc[0]
        self.assertEqual(p["last_game_date"], "2026-12-31")
        self.assertEqual(p["projected_minutes"], 21)

    def test_exact_pair_only_and_pretip(self):
        ps = pd.DataFrame([profile("Alex One", "101")])
        actual = pd.DataFrame([{"game_id": "1", "game_date": pd.Timestamp(DAY), "team": t,
                                "player_id": str(100+i if t == T else 200+i), "actual_minutes": 48}
                               for t in [T, U] for i in range(1, 6)])
        f = {"generated": "2027-01-01T18:00:00Z", "games": [{"away": {"name": T}, "home": {"name": U},
              "tip": "2027-01-01T20:00:00Z", "props": [{"team": T, "player": "Alex One", "proj_min": 30}]}]}
        result = paired_minutes(ps, actual, f, DAY, {"Alex One": {"adjusted_minutes": 30}},
                                {"Alex One": {"adjusted_minutes": 28}}, {T, U})
        self.assertEqual(result["paired"]["n"], 1)
        self.assertEqual(result["paired"]["changed"], 1)
        self.assertEqual(result["paired"]["guarded_mae"], 20)
        self.assertEqual(paired_minutes(ps, actual.iloc[:-1], f, DAY, {}, {}, {T, U})["paired"]["n"], 0)
        f["generated"] = "2027-01-01T20:00:00Z"
        self.assertEqual(paired_minutes(ps, actual, f, DAY, {}, {}, {T, U})["paired"]["n"], 0)


if __name__ == "__main__":
    unittest.main()
