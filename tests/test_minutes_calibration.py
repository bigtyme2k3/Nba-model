import csv
import io
import tempfile
import unittest
from pathlib import Path
from minutes_calibration import (box_index, early_rows, adjusted_rows, grade,
                                  metrics, paired, summarize, publish, pretip)

D = "2026-12-02"
T = "2026-12-03T00:00:00Z"
BEFORE = "2026-12-02T22:00:00Z"
LATER = "2026-12-02T23:00:00Z"
GAME = "Memphis Grizzlies @ Detroit Pistons"


def boxes():
    return [
        {"game_date": D, "game_id": "1", "home_away": "away",
         "team_location": "Memphis", "team_name": "Grizzlies", "player_name": "A Player",
         "minutes": "20", "did_not_play": "False", "starter": "False", "pts": "10", "reb": "4", "ast": "2"},
        {"game_date": D, "game_id": "1", "home_away": "home",
         "team_location": "Detroit", "team_name": "Pistons", "player_name": "B Player",
         "minutes": "0", "did_not_play": "True", "starter": "False"},
    ]


def snapshot(player="A Player", minutes=30, generated=BEFORE, stat="PTS", projection=15):
    return {"date": D, "game": GAME, "player": player, "market": "PROP", "stat": stat,
            "projected_minutes": minutes, "base_projected_minutes": 25,
            "projection": projection, "prediction_generated_at_utc": generated, "commence_time": T,
            "opportunity_minutes_delta": 5, "projected_role": "STARTER"}


class MinutesCalibrationTest(unittest.TestCase):
    def test_pre_tip_requires_aware_timestamps(self):
        self.assertTrue(pretip(BEFORE, T))
        self.assertFalse(pretip(T, T))
        self.assertFalse(pretip("2026-12-02T20:00:00", T))
        self.assertFalse(pretip(None, T))

    def test_latest_snapshot_and_dedup(self):
        rows = [snapshot(), snapshot(stat="REB", projection=6),
                snapshot(minutes=28, generated=LATER), snapshot(minutes=99, generated=T)]
        result = adjusted_rows(rows, D)
        self.assertEqual(len(result), 1)
        row = next(iter(result.values()))
        self.assertEqual(row["projected"], 28)
        self.assertEqual(row["stats"], {"PTS": 15})
        rows.append(snapshot(minutes=26, generated=LATER, stat="REB"))
        self.assertEqual(adjusted_rows(rows, D), {})

    def test_box_matching_dnp_and_missing(self):
        rows = boxes()
        s = io.StringIO()
        w = csv.DictWriter(s, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
        s.seek(0)
        actuals = box_index(csv.DictReader(s), D)
        preds = adjusted_rows([snapshot(), snapshot("B Player"), snapshot("C Player")], D)
        result = grade(preds, actuals, D)
        m = metrics(result)
        self.assertEqual((m["matched"], m["dnp"], m["missing"]), (1, 1, 1))
        self.assertEqual(m["mae"], 10)
        self.assertEqual(m["baseline_mae"], 5)
        self.assertEqual(m["bias_projected_minus_actual"], 10)
        diag = summarize(result)["stat_diagnostic"]["PTS"]
        self.assertEqual(diag["original_mae"], 5)
        self.assertEqual(diag["actual_minutes_scaled_mae"], 0)
        self.assertEqual(metrics(grade(preds, box_index(rows + [rows[0]], D), D))["matched"], 0)

    def test_paired_common_players_and_pregame_file(self):
        data = {"date": D, "generated": BEFORE, "games": [{"tip": T,
            "away": {"name": "Memphis Grizzlies"}, "home": {"name": "Detroit Pistons"},
            "props": [{"player": "A Player", "proj_min": 24, "base_proj_min": 25,
                       "props": {"pts": {"pred": 12}}}]}]}
        a = grade(early_rows(data, D), box_index(boxes(), D), D)
        b = grade(adjusted_rows([snapshot(), snapshot("B Player")], D), box_index(boxes(), D), D)
        p = paired(a, b)
        self.assertEqual(p["n"], 1)
        self.assertEqual(p["morning"]["mae"], 4)
        self.assertEqual(p["adjusted"]["mae"], 10)
        data["generated"] = T
        self.assertEqual(early_rows(data, D), {})

    def test_empty_report(self):
        from minutes_calibration import run
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = run(D, 1, root)
            self.assertEqual(report["daily"][0]["status"], "NO_FINAL_BOX_FILE")
            publish(report, root)
            self.assertTrue((root / "docs/minutes/index.html").exists())
            self.assertTrue((root / "data/tracking/minutes_calibration.json").exists())


if __name__ == "__main__":
    unittest.main()
