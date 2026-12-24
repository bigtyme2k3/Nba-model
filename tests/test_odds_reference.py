import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pandas as pd

import merge_data
import scrape_odds
from game_markets import OFFERED_SOURCE, middle_price, middle_quote, offers_from_event


def event(tip, spreads, totals, moneylines):
    books = []
    for i, key in enumerate(("fanduel", "draftkings", "fanatics", "novig")):
        (line, price), (total, over), (home, away) = spreads[i], totals[i], moneylines[i]
        books.append({"key": key, "title": key, "last_update": tip, "markets": [
            {"key": "spreads", "outcomes": [{"name": "Home", "point": line, "price": price},
                                            {"name": "Away", "point": -line, "price": -110}]},
            {"key": "totals", "outcomes": [{"name": "Over", "point": total, "price": over},
                                           {"name": "Under", "point": total, "price": -110}]},
            {"key": "h2h", "outcomes": [{"name": "Home", "price": home}, {"name": "Away", "price": away}]}]})
    return {"id": "e1", "commence_time": tip, "home_team": "Home", "away_team": "Away", "bookmakers": books}


class MiddleQuoteTests(unittest.TestCase):
    def test_prices_across_even_money_stay_valid(self):
        self.assertEqual(middle_price([-105, 100]), -105)            # mean was -2.5
        self.assertEqual(middle_price([-110, -105, 100, 102]), -105)

    def test_line_and_price_were_offered_together(self):
        quotes = [(-10.5, -115), (-10.5, -108), (-11.0, 100), (-10.5, -110)]
        self.assertEqual(middle_quote(quotes), (-10.5, -110))

    def test_even_split_uses_price_nearest_standard_in_either_order(self):
        quotes = [(-7.0, 105), (-6.5, -112)]
        self.assertEqual(middle_quote(quotes), (-6.5, -112))
        self.assertEqual(middle_quote(quotes[::-1]), (-6.5, -112))

    def test_unusable_quotes_are_missing_not_zero(self):
        self.assertEqual(middle_quote([(None, -110), (-4.5, None), (-4.5, -53.75)]), (None, None))
        self.assertIsNone(middle_price([None, 0, float("nan")]))


class ScrapeReferenceTests(unittest.TestCase):
    def test_row_uses_real_quotes_and_leaves_exact_offers_alone(self):
        tip_at = datetime.now(timezone.utc) + timedelta(hours=3)
        tip = tip_at.isoformat().replace("+00:00", "Z")
        game = event(tip, [(10.5, -110), (10.5, -105), (11.0, -115), (10.5, 102)],
                     [(221.5, -110), (222.5, -105), (221.5, 100), (221.5, -108)],
                     [(-105, -115), (100, -120), (-102, -118), (104, -106)])
        row = scrape_odds.parse_games([game], tip_at.astimezone(ZoneInfo("America/New_York")).date().isoformat()).iloc[0]
        self.assertEqual((row.spread_home, row.spread_home_juice), (10.5, -105))
        self.assertEqual((row.total, row.total_over_juice), (221.5, -108))
        self.assertEqual((row.ml_home, row.ml_away), (-102, -118))
        self.assertEqual(row.source, OFFERED_SOURCE)
        self.assertEqual(row.game_offers, scrape_odds.json.dumps(offers_from_event(game, row.scraped_at)))


class LegacyFlagTests(unittest.TestCase):
    def test_averaged_rows_are_flagged_and_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            pd.DataFrame([
                {"game_date": "2026-12-23", "home_team": "Milwaukee Bucks", "away_team": "Boston Celtics",
                 "spread_home": 10.62, "spread_home_juice": -53.5, "source": "the-odds-api-consensus-display-only"},
                {"game_date": "2026-12-25", "home_team": "New York Knicks", "away_team": "Boston Celtics",
                 "spread_home": 3.5, "spread_home_juice": -110, "source": OFFERED_SOURCE},
            ]).to_csv(Path(d, "odds_historical.csv"), index=False)
            with patch.object(merge_data, "RAW_DIR", d):
                odds = merge_data.load_odds(2026)
        self.assertEqual(odds["odds_offered"].tolist(), [False, True])
        self.assertEqual(odds["spread_home_juice"].tolist(), [-53.5, -110])


if __name__ == "__main__":
    unittest.main()
