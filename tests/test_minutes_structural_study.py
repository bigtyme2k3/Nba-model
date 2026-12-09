import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from minutes_structural_study import (TeamHistory, date_bootstrap, list_snapshots, m3_profiles, m5_adds,
                                      m5c_deltas, OVER_BUDGET_DAMPING,                                      metrics, pick_snapshot, run, situation, snapshot_usable)

DAY = "2026-12-10"


def logs():
    """Team A: games g1 (Dec 5) and g2 (Dec 7). 'star' played g1 only. Team B: g0 (Dec 6)."""
    rows = [("g1", "2026-12-05", k) for k in ("star", "s2", "s3", "s4", "s5", "b1")]
    rows += [("g2", "2026-12-07", k) for k in ("s2", "s3", "s4", "s5", "b1", "b2", "new")]
    rows = [(g, d, k, "A") for g, d, k in rows] + [("g0", "2026-12-06", "old", "B")]
    return pd.DataFrame([{"game_id": g, "game_date": pd.Timestamp(d), "team": t, "key": k}
                         for g, d, k, t in rows])


def profiles(minutes):
    return pd.DataFrame([{"key": k, "player": k, "team": "A", "projected_minutes": m,
                          "last_game_date": "2026-12-07"} for k, m in minutes.items()])


def snapshot(out):
    return pd.DataFrame([{"key": k, "player": k, "severity": "OUT"} for k in out])


class StructuralStudyTests(unittest.TestCase):
    def test_snapshot_must_precede_prediction(self):
        taken = datetime(2026, 12, 7, 0, 52, tzinfo=timezone.utc)
        self.assertTrue(snapshot_usable(taken, "2026-12-07T00:52:30+00:00"))
        self.assertFalse(snapshot_usable(taken, "2026-12-06T19:21:39+00:00"))
        self.assertFalse(snapshot_usable(None, "2026-12-07T00:52:30+00:00"))

    def test_latest_snapshot_before_forecast_is_used(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            arch = root / "data/raw/injury_snapshots" / DAY
            arch.mkdir(parents=True)
            for name in ("injuries_20261210T180000Z.csv.gz", "injuries_20261210T230000Z.csv.gz",
                         "injuries_20261210T230000Z_1.csv.gz"):
                snapshot(["x"]).drop(columns=["key"]).to_csv(arch / name, index=False, compression="gzip")
            snapshot(["x"]).drop(columns=["key"]).assign(scraped_at="2026-12-11T01:00:00+00:00").to_csv(
                root / "data/raw" / f"injuries_{DAY}.csv", index=False)
            snaps = list_snapshots(root, DAY)
            self.assertEqual([s[1].name for s in snaps],
                             ["injuries_20261210T180000Z.csv.gz", "injuries_20261210T230000Z.csv.gz",
                              "injuries_20261210T230000Z_1.csv.gz", f"injuries_{DAY}.csv"])
            self.assertIsNone(pick_snapshot(snaps, "2026-12-10T17:59:59+00:00"))
            self.assertEqual(pick_snapshot(snaps, "2026-12-10T22:00:00+00:00")[1].name,
                             "injuries_20261210T180000Z.csv.gz")
            self.assertEqual(pick_snapshot(snaps, "2026-12-10T23:30:00+00:00")[1].name,
                             "injuries_20261210T230000Z_1.csv.gz")
            self.assertEqual(pick_snapshot(snaps, "2026-12-11T02:00:00+00:00")[1].name, f"injuries_{DAY}.csv")

    def test_previous_game_rule(self):
        h = TeamHistory(logs(), DAY)
        self.assertEqual(h.previous_game_players("A"), {"s2", "s3", "s4", "s5", "b1", "b2", "new"})
        self.assertEqual(h.participation("A", "star"), 0.5)

    def test_m3_only_newly_absent_donate(self):
        h = TeamHistory(logs(), DAY)
        p = profiles({"star": 34, "s2": 30, "new": 10})
        out = m3_profiles(p, snapshot(["star", "new"]), h).set_index("key")["last_game_date"]
        self.assertEqual(out["star"], "1900-01-01")   # missed previous game: already in baselines
        self.assertEqual(out["new"], "2026-12-07")    # played previous game: new vacancy
        self.assertEqual(out["s2"], "2026-12-07")     # not OUT: untouched

    def test_m5_room_limited_by_headroom(self):
        h = TeamHistory(logs(), DAY)
        p = profiles({"s2": 30, "s3": 30, "s4": 30, "s5": 30, "b1": 20, "star": 34})
        adds, info = m5_adds(p, {"star"}, h, DAY, "A")
        self.assertNotIn("star", adds)
        self.assertAlmostEqual(info["expected"], 140.0)   # five players, all participated 2/2
        self.assertAlmostEqual(info["room"], 100.0)
        # Only 60 minutes of headroom under the 40-minute cap: allocate it, leave the rest.
        self.assertAlmostEqual(sum(adds.values()), 60.0)
        self.assertEqual(adds, {"s2": 10, "s3": 10, "s4": 10, "s5": 10, "b1": 20})

    def test_m5_shares_room_by_participation_and_headroom(self):
        h = TeamHistory(logs(), DAY)
        p = profiles({"star": 34, "s2": 34, "s3": 34, "s4": 34, "s5": 34, "b1": 20, "b2": 30, "new": 30})
        adds, info = m5_adds(p, set(), h, DAY, "A")
        self.assertAlmostEqual(info["expected"], 203.0)   # star, b2, new participated 1/2
        self.assertAlmostEqual(sum(adds.values()), 37.0)
        self.assertGreater(adds["b1"], adds["s2"])        # more headroom, more minutes
        self.assertGreater(adds["s2"], adds["star"])      # higher participation, more minutes

    def test_m5b_counts_previous_game_players_as_active(self):
        h = TeamHistory(logs(), DAY)
        p = profiles({"star": 34, "s2": 34, "s3": 34, "s4": 34, "s5": 34, "b1": 20, "b2": 30, "new": 30})
        adds, info = m5_adds(p, set(), h, DAY, "A", active_last_game=True)
        # b2 and new played the previous game (g2): participation 1. star missed it: stays 1/2.
        self.assertAlmostEqual(info["expected"], 233.0)
        self.assertAlmostEqual(info["room"], 7.0)
        self.assertAlmostEqual(sum(adds.values()), 7.0)
        self.assertAlmostEqual(adds["b2"], adds["new"])
        self.assertGreater(adds["b2"], adds["star"])

    def test_m5b_equals_m5_when_everyone_played_last_game(self):
        h = TeamHistory(logs(), DAY)
        p = profiles({"s2": 30, "s3": 30, "s4": 30, "s5": 30, "b1": 20})
        self.assertEqual(m5_adds(p, set(), h, DAY, "A"),
                         m5_adds(p, set(), h, DAY, "A", active_last_game=True))

    def test_m5_never_subtracts_over_budget(self):
        h = TeamHistory(logs(), DAY)
        p = profiles({k: 40 for k in ("s2", "s3", "s4", "s5", "b1", "b2", "new")})
        adds, info = m5_adds(p, set(), h, DAY, "A")
        self.assertEqual(info["room"], 0.0)
        self.assertTrue(all(v == 0 for v in adds.values()))

    def test_m5c_fills_room_like_m5b(self):
        h = TeamHistory(logs(), DAY)
        p = profiles({"star": 34, "s2": 34, "s3": 34, "s4": 34, "s5": 34, "b1": 20, "b2": 30, "new": 30})
        deltas, info = m5c_deltas(p, set(), h, "A")
        adds, _ = m5_adds(p, set(), h, DAY, "A", active_last_game=True)
        self.assertAlmostEqual(info["gap"], 7.0)
        self.assertEqual(deltas.keys(), adds.keys())
        for k in adds:
            self.assertAlmostEqual(deltas[k], adds[k])

    def test_m5c_scales_down_over_budget_damped(self):
        h = TeamHistory(logs(), DAY)
        p = profiles({k: 36 for k in ("s2", "s3", "s4", "s5", "b1", "b2", "new")})
        deltas, info = m5c_deltas(p, set(), h, "A")
        self.assertAlmostEqual(info["gap"], -12.0)
        self.assertAlmostEqual(sum(deltas.values()), -12.0 * OVER_BUDGET_DAMPING)

    def test_m5c_cuts_bench_more_than_starters(self):
        h = TeamHistory(logs(), DAY)
        p = profiles({"star": 38, "s2": 38, "s3": 38, "s4": 38, "s5": 38, "b1": 36, "b2": 36, "new": 30})
        deltas, info = m5c_deltas(p, set(), h, "A")
        self.assertAlmostEqual(info["gap"], -33.0)
        # star missed g2, the previous game (participation 1/2). Weight = p * (40 - baseline).
        self.assertLess(deltas["new"], deltas["b2"])
        self.assertLess(deltas["b2"], deltas["s2"])
        self.assertAlmostEqual(deltas["star"], deltas["s2"] / 2)
        self.assertAlmostEqual(sum(deltas.values()), -33.0 * OVER_BUDGET_DAMPING)
        self.assertTrue(all(d <= 0 for d in deltas.values()))

    def test_m5c_rotation_is_team_game_window_without_out_players(self):
        h = TeamHistory(logs(), DAY)
        p = profiles({"s2": 30, "s3": 30, "ghost": 30, "b1": 20})   # ghost played no team-A game
        deltas, info = m5c_deltas(p, {"s3"}, h, "A")
        self.assertEqual(set(deltas), {"s2", "b1"})
        self.assertEqual(info["pool"], 2)

    def test_situation(self):
        h = TeamHistory(logs(), DAY)
        p = profiles({"star": 34, "s2": 30, "new": 10})
        self.assertEqual(situation("A", {"new"}, p, h), "NEW_ABSENCE")
        self.assertEqual(situation("A", {"star"}, p, h), "PROLONGED_ONLY")
        self.assertEqual(situation("A", set(), p, h), "NO_ABSENCE")

    def test_metrics_and_paired_bootstrap(self):
        rows = [{"date": d, "actual": 30, "M0": 28, "M1": 36} for d in ("a", "b", "c")]
        self.assertEqual(metrics(rows, "M1")["bias"], 6)
        self.assertEqual(metrics(rows, "M0")["within_3"], 1)
        b = date_bootstrap(rows, "M0", "M1", draws=100)
        self.assertEqual((b["mae_diff"], b["ci95"]), (-4, [-4, -4]))
        self.assertEqual(date_bootstrap(rows[:1], "M0", "M1")["status"], "INSUFFICIENT_DATES")

    def test_no_mixed_periods(self):
        with self.assertRaises(ValueError):
            run(date(2026, 12, 9), date(2026, 12, 10))

    @staticmethod
    def empty_root(tmp):
        root = Path(tmp)
        (root / "data/processed").mkdir(parents=True)
        pd.DataFrame(columns=["game_id", "game_date", "player", "player_id", "team", "position",
                              "starter", "actual_minutes", "usage_actual", "ts_pct_actual",
                              "pts", "reb", "ast", "threes", "pra"]).to_csv(
            root / "data/processed/player_logs.csv", index=False)
        return root

    def test_missing_inputs_are_counted_and_nothing_written(self):
        with TemporaryDirectory() as tmp:
            root = self.empty_root(tmp)
            before = sorted(root.rglob("*"))
            result = run(date(2026, 12, 10), date(2026, 12, 10), root)
            self.assertEqual(result["period"], "PROSPECTIVE")
            self.assertEqual(result["coverage"][0]["status"], "MISSING_INPUT")
            self.assertEqual(sorted(root.rglob("*")), before)

    def test_m5b_reported_only_from_its_own_start(self):
        with TemporaryDirectory() as tmp:
            root = self.empty_root(tmp)
            self.assertNotIn("M5b", run(date(2026, 12, 10), date(2026, 12, 11), root)["models_reported"])
            self.assertIn("M5b", run(date(2026, 12, 11), date(2026, 12, 11), root)["models_reported"])
            self.assertIn("M5b", run(date(2026, 11, 1), date(2026, 11, 1), root)["models_reported"])

    def test_m5c_reported_only_from_its_own_start(self):
        with TemporaryDirectory() as tmp:
            root = self.empty_root(tmp)
            self.assertNotIn("M5c", run(date(2026, 12, 11), date(2026, 12, 12), root)["models_reported"])
            self.assertIn("M5b", run(date(2026, 12, 11), date(2026, 12, 12), root)["models_reported"])
            self.assertIn("M5c", run(date(2026, 12, 12), date(2026, 12, 12), root)["models_reported"])
            self.assertIn("M5c", run(date(2026, 11, 1), date(2026, 11, 1), root)["models_reported"])


if __name__ == "__main__":
    unittest.main()
