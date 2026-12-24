import csv
import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from research.assist_rate_study import (ARMS, CANDIDATE, bootstrap, evaluate_day,
                                        index_history, prior_rate, review_gate,
                                        run, summarize)


DAY = date(2026, 12, 20)


def history_row(day, *, player="1", team="AAA", minutes=20, ast=4, game=None, dnp=False):
    return {"game_id": game or day.isoformat() + team, "game_date": day.isoformat(),
            "player_id": player, "team_abbr": team, "minutes": str(minutes),
            "ast": str(ast), "did_not_play": str(dnp)}


def history():
    return [history_row(DAY-timedelta(days=i)) for i in range(1, 13)]


def box_rows(actual=5, minutes=22, dnp=False):
    return [
        {**history_row(DAY, ast=actual, minutes=minutes, dnp=dnp, game="game"),
         "player_name": "Test Guard", "team_location": "Alpha", "team_name": "Aces",
         "home_away": "away", "starter": "True"},
        {**history_row(DAY, player="2", team="BBB", game="game"),
         "player_name": "Test Opponent", "team_location": "Beta", "team_name": "Bears",
         "home_away": "home", "starter": "True"},
    ]


def snapshot(**changes):
    return {**{"date": DAY.isoformat(), "market": "PROP", "game": "Alpha Aces @ Beta Bears",
               "player": "Test Guard", "stat": "AST", "projected_minutes": 28,
               "base_projected_minutes": 20, "projected_role": "STARTER",
               "projection": 7, "opportunity_minutes_delta": 8,
               "execution_generated_at_utc": "2026-12-20T23:00:00Z",
               "commence_time": "2026-12-21T00:00:00Z"}, **changes}


class AssistRateStudyTests(unittest.TestCase):
    def test_strict_earlier_date_same_team_last_ten(self):
        rows = history() + [history_row(DAY, ast=99), history_row(DAY+timedelta(days=1), ast=999),
                            history_row(DAY-timedelta(days=1), team="BBB", ast=50)]
        rows[11]["ast"] = "1000"  # 12th prior appearance, outside window
        self.assertAlmostEqual(prior_rate(index_history(rows)["1"], DAY, "AAA"), .2)

    def test_pooled_rate_not_average_per_game_rate(self):
        rows = [history_row(DAY-timedelta(days=i), minutes=(60 if i==1 else 10),
                            ast=(12 if i==1 else 1)) for i in range(1, 6)]
        self.assertAlmostEqual(prior_rate(index_history(rows)["1"], DAY, "AAA"), .16)

    def test_excludes_dnp_and_requires_minimum_history(self):
        rows = [history_row(DAY-timedelta(days=i), minutes=20, dnp=(i==1)) for i in range(1, 6)]
        self.assertIsNone(prior_rate(index_history(rows)["1"], DAY, "AAA"))
        short = [history_row(DAY-timedelta(days=i), minutes=10) for i in range(1, 6)]
        self.assertIsNone(prior_rate(index_history(short)["1"], DAY, "AAA"))

    def test_missing_stat_fails_closed(self):
        rows = history()
        rows[0]["ast"] = ""
        self.assertIsNone(prior_rate(index_history(rows)["1"], DAY, "AAA"))

    def test_duplicate_history_fails_closed(self):
        rows = history()
        with self.assertRaises(ValueError):
            index_history(rows + [rows[0]])

    def test_four_arms_and_actual_is_not_feature(self):
        archive = [snapshot(), snapshot(stat="REB", projection=6)]
        rows, cov = evaluate_day(DAY, box_rows(), archive, index_history(history()))
        self.assertEqual(cov["n"], 1)
        self.assertEqual(rows[0]["v1"], 7)
        self.assertEqual(rows[0]["m2_v1_rate"], 5.5)
        self.assertEqual(rows[0]["baseline_prior_rate"], 4)
        self.assertAlmostEqual(rows[0][CANDIDATE], 4.4)
        changed, _ = evaluate_day(DAY, box_rows(actual=30, minutes=44), archive, index_history(history()))
        self.assertEqual({a:rows[0][a] for a in ARMS}, {a:changed[0][a] for a in ARMS})

    def test_posttip_snapshot_rejected_and_newest_pretip_used(self):
        archive = [snapshot(projection=3, execution_generated_at_utc="2026-12-20T22:00:00Z"),
                   snapshot(), snapshot(projection=99, execution_generated_at_utc="2026-12-21T00:00:00Z")]
        rows, _ = evaluate_day(DAY, box_rows(), archive, index_history(history()))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["v1"], 7)

    def test_no_fallback_when_latest_missing_assists(self):
        archive = [snapshot(execution_generated_at_utc="2026-12-20T22:00:00Z"), snapshot(stat="REB")]
        rows, cov = evaluate_day(DAY, box_rows(), archive, index_history(history()))
        self.assertEqual(rows, [])
        self.assertEqual(cov["excluded"]["missing_or_invalid_ast"], 1)

    def test_conflicting_latest_baseline_excluded(self):
        rows, cov = evaluate_day(DAY, box_rows(), [snapshot(), snapshot(stat="REB", base_projected_minutes=25)],
                                 index_history(history()))
        self.assertEqual(rows, [])
        self.assertEqual(cov["excluded"]["conflicting_or_missing_baseline"], 1)

    def test_conflicting_latest_ast_excluded(self):
        rows, _ = evaluate_day(DAY, box_rows(), [snapshot(), snapshot(projection=9)], index_history(history()))
        self.assertEqual(rows, [])

    def test_dnp_and_ambiguous_box_excluded(self):
        for boxes in (box_rows(dnp=True), box_rows()+box_rows()[:1]):
            rows, _ = evaluate_day(DAY, boxes, [snapshot()], index_history(history()))
            self.assertEqual(rows, [])

    def test_bootstrap_keeps_dates_whole_and_is_deterministic(self):
        good = {"date":"2026-12-20", "actual":5, CANDIDATE:5, "v1":8}
        bad = {"date":"2026-12-21", "actual":5, CANDIDATE:7, "v1":5}
        result = bootstrap([good]*3+[bad], "v1")
        self.assertAlmostEqual(result["mae_diff"], (-9+2)/4)
        self.assertEqual(result["ci95"], [-3, 2])
        self.assertEqual(result, bootstrap([good]*3+[bad], "v1"))
        self.assertEqual(bootstrap([good],"v1")["status"], "INSUFFICIENT_DATES")

    def test_gate_does_not_promote_discovery_even_with_perfect_candidate(self):
        rows = [{"date":(DAY+timedelta(days=i)).isoformat(), "actual":4, "v1":8, "m2_v1_rate":7,
                 "baseline_prior_rate":6, CANDIDATE:4, "role":"STARTER","opportunity_up":True}
                for i in range(14) for _ in range(36)]
        overall = summarize(rows)["overall"]
        self.assertEqual(review_gate(rows, overall, False)["status"], "HOLD")
        gate = review_gate(rows, overall, True)
        self.assertEqual(gate["status"], "ELIGIBLE_FOR_MANUAL_REVIEW")
        self.assertFalse(gate["promotion_authorized"])
        self.assertEqual(review_gate(rows[:36], summarize(rows[:36])["overall"], True)["status"], "HOLD")

    def test_date_boundary_and_stale_archive(self):
        with self.assertRaises(ValueError):
            run(DAY-timedelta(days=1), DAY)
        with self.assertRaises(ValueError):
            run(DAY-timedelta(days=1), DAY, discovery=True)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root/"data/raw"
            exe = root/"data/tracking/execution_daily"
            raw.mkdir(parents=True); exe.mkdir(parents=True)
            hist = raw/"espn_current_player_box_2026.csv"
            data = history()
            with hist.open("w",newline="") as f:
                writer = csv.DictWriter(f, fieldnames=list(data[0]))
                writer.writeheader(); writer.writerows(data)
            missing = run(DAY,DAY,root)
            self.assertEqual(missing["coverage"][0]["status"], "MISSING_INPUT")
            (raw/f"result_player_box_{DAY}.csv").write_text("")
            (exe/f"{DAY}.json").write_text(json.dumps({"rows":[]}))
            before = {str(p):p.read_bytes() for p in root.rglob("*") if p.is_file()}
            stale = run(DAY,DAY,root)
            self.assertEqual(stale["coverage"][0]["status"], "HISTORY_NOT_CURRENT")
            self.assertEqual(before,{str(p):p.read_bytes() for p in root.rglob("*") if p.is_file()})


if __name__ == "__main__":
    unittest.main()
