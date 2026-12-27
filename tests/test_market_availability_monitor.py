import copy
import unittest
from datetime import datetime, timedelta

from market_availability_monitor import analyze, pairs, BOOKS, CLOSE_POLICY, STAT_MARKETS

DATE = "2026-12-27"
SCHEDULE = "2026-12-27T23:00:00+00:00"
PROVIDER = "2026-12-27T23:10:00+00:00"
EARLY = "2026-12-27T21:52:00+00:00"
LATE = "2026-12-27T22:42:00+00:00"
CHECKED = "2026-12-27T22:42:01+00:00"


def quote(p, stat, book, v, late=False):
    t = LATE if late else EARLY
    r = dict(game_date=DATE, event_id="e1", home_team="Boston Celtics", away_team="Los Angeles Lakers",
             source="the-odds-api", commence_time=SCHEDULE if late else PROVIDER,
             player=p, stat=stat, market_key=STAT_MARKETS[stat], book_key=book,
             line=str(v), price="-110", scraped_at=t, last_update=t)
    if late:
        r.update(schedule_event_id="s1", schedule_commence_time=SCHEDULE, provider_commence_time=PROVIDER,
                 schedule_verified_at_utc=CHECKED, capture_policy=CLOSE_POLICY)
    return [dict(r, side=side) for side in ("OVER", "UNDER")]


def receipt(late):
    return {"date": DATE, "capture_policy": CLOSE_POLICY, "rows": len(late), "attempts": [
        {"status": "CAPTURED", "rows": len(late), "claim_token": "claim", "provider_event_id": "e1",
         "schedule_event_id": "s1", "game": "Los Angeles Lakers @ Boston Celtics", "schedule_commence_time": SCHEDULE,
         "provider_commence_time": PROVIDER, "safe_cutoff": SCHEDULE, "captured_at_utc": LATE,
         "schedule_verified_at_utc": CHECKED}]}


def fixtures():
    a, b = [], []
    for p in ("Missing Player", "Peer One", "Peer Two", "Peer Three", "Peer Four"):
        for stat in ("pts", "ast", "threes"):
            for book in sorted(BOOKS):
                a += quote(p, stat, book, 5.5)
                if p != "Missing Player":
                    b += quote(p, stat, book, 5.5, True)
    return a, b


def run(a, b, r=None, forecast=None):
    return analyze(a, b, receipt(b) if r is None else r, DATE, forecast)


class AvailabilityTests(unittest.TestCase):
    def test_missing_candidate_not_out_and_immutable(self):
        a, b = fixtures(); r = receipt(b); original = copy.deepcopy((a,b,r))
        result = run(a,b,r)
        self.assertEqual(result["games_compared"], 1)
        self.assertEqual(result["comparable_markets"], 36)
        self.assertEqual(result["not_observed_candidates"], 1)
        s = result["games"][0]["signals"][0]
        self.assertEqual(s["type"], "NOT_OBSERVED_IN_ACCEPTED_CLOSE")
        self.assertEqual(s["reason"], "FILTERED_ARCHIVE_ABSENCE_NOT_CONFIRMED_WITHDRAWAL")
        self.assertFalse(result["model_override"])
        self.assertFalse(result["eligibility_authority"])
        self.assertEqual(result["api_requests"], 0)
        self.assertEqual((a,b,r), original)

    def test_invalid_later_row_still_suppresses_absence(self):
        a,b = fixtures(); b += [quote("Missing Player", "pts", "fanduel", 5.5, True)[0]]
        self.assertEqual(run(a,b)["not_observed_candidates"], 0)

    def test_name_punctuation_variant_suppresses_absence(self):
        a,b = fixtures(); b += quote("Missing-Player", "pts", "fanduel", 5.5, True)
        self.assertEqual(run(a,b)["not_observed_candidates"], 0)

    def test_non_core_row_still_suppresses_absence(self):
        a,b = fixtures(); b += quote("Missing Player", "pts", "novig", 5.5, True)
        self.assertEqual(run(a,b)["not_observed_candidates"], 0)

    def test_peer_coverage_loss_is_warning_not_absence(self):
        a,b = fixtures(); b = [r for r in b if r["player"] not in {"Peer Three", "Peer Four"}]
        result = run(a,b); self.assertEqual(result["not_observed_candidates"], 0)
        self.assertTrue(any(w["type"] == "INSUFFICIENT_PEER_COVERAGE" for w in result["games"][0]["warnings"]))

    def test_book_outage_does_not_create_consensus(self):
        a,b = fixtures(); b = [r for r in b if r["book_key"] == "fanduel"]
        self.assertEqual(run(a,b)["not_observed_candidates"], 0)
        self.assertTrue(any(w["type"] == "MISSING_VALID_BOOK_COVERAGE" for w in run(a,b)["games"][0]["warnings"]))

    def test_consensus_and_material_direction(self):
        a,b = fixtures()
        for r in b:
            if r["player"] == "Peer One" and r["stat"] == "pts" and r["book_key"] != "fanatics":
                r["line"] = "7.5"
        result = run(a,b)
        self.assertEqual(result["cross_book_moves"], 1)
        self.assertEqual(result["material_moves"], 1)
        movement = result["games"][0]["signals"][0]
        self.assertEqual(movement["direction"], "UP")
        self.assertEqual(movement["books"][0]["before"]["over_price"], -110)
        for r in b:
            if r["player"] == "Peer One" and r["stat"] == "pts" and r["book_key"] == "fanatics": r["line"] = "4.5"
        self.assertEqual(run(a,b)["cross_book_moves"], 0)

    def test_small_movement_is_informational(self):
        a,b = fixtures()
        for r in b:
            if r["player"] == "Peer One" and r["stat"] == "pts": r["line"] = "6.5"
        result = run(a,b)
        self.assertEqual(result["cross_book_moves"], 1)
        self.assertEqual(result["material_moves"], 0)

    def test_alt_duplicate_stale_future_bad_price_and_wrong_stat_rejected(self):
        base = quote("Player", "threes", "fanduel", 1.5)
        self.assertEqual(len(pairs(base)[0]), 1)
        cases = [base + base, base + quote("Player", "threes", "fanduel", 2.5),
                 [dict(base[0], last_update="2026-12-27T21:00:00Z"), base[1]],
                 [dict(base[0], last_update="2026-12-27T22:00:00Z"), base[1]],
                 [dict(base[0], price="nan"), base[1]], [dict(base[0], price="-110.5"), base[1]],
                 [dict(base[0], market_key="player_points"), base[1]], [base[0]]]
        for rr in cases:
            with self.subTest(rr=rr): self.assertEqual(pairs(rr)[0], {})

    def test_duplicate_receipt_and_wrong_receipt_count(self):
        a,b = fixtures(); r=receipt(b); r["attempts"]*=2
        with self.assertRaises(ValueError): run(a,b,r)
        r=receipt(b); r["attempts"][0]["rows"]-=1
        with self.assertRaises(ValueError): run(a,b,r)
        r=receipt(b); r["rows"]-=1
        with self.assertRaises(ValueError): run(a,b,r)

    def test_duplicate_schedule_identity_across_provider_events(self):
        a,b=fixtures(); r=receipt(b); r["rows"]*=2
        r["attempts"].append(dict(r["attempts"][0], provider_event_id="e2"))
        a += [dict(x,event_id="e2") for x in a]; b += [dict(x,event_id="e2") for x in b]
        result=run(a,b,r)
        self.assertEqual(result["games_compared"],0)
        self.assertTrue(all(g["warnings"][0]["type"]=="AMBIGUOUS_SCHEDULE_IDENTITY" for g in result["games"]))

    def test_known_clippers_alias_and_unknown_partial_not_matched(self):
        a,b=fixtures(); a=[dict(x,home_team="Los Angeles Clippers") for x in a]; b=[dict(x,home_team="Los Angeles Clippers") for x in b]
        r=receipt(b); r["attempts"][0]["game"]="Los Angeles Lakers @ LA Clippers"
        self.assertEqual(run(a,b,r)["games_compared"],1)
        a=[dict(x,home_team="Los Angeles") for x in a]
        self.assertEqual(run(a,b,r)["games_compared"],0)

    def test_wrong_team_date_event_and_changed_provider_time(self):
        for key,val in [("home_team","Third"),("game_date","2026-12-26"),("event_id","e2"),
                        ("commence_time","2026-12-27T23:15:00Z"),("source","other")]:
            a,b=fixtures(); a=[dict(x,**{key:val}) for x in a]
            self.assertEqual(run(a,b)["games_compared"], 0)

    def test_reject_posttip_legacy_and_missing_timestamp(self):
        for key,val in [("scraped_at","2026-12-27T23:01:00Z"),("capture_policy","LEGACY"),
                        ("schedule_verified_at_utc",""),("schedule_event_id","other")]:
            a,b=fixtures(); b=[dict(x,**{key:val}) for x in b]
            self.assertEqual(run(a,b)["games_compared"], 0)
        a,b=fixtures(); a=[dict(x,scraped_at="2026-12-27T21:52:00") for x in a]
        self.assertEqual(run(a,b)["games_compared"], 0)

    def test_no_close_is_unknown(self):
        a,_=fixtures(); r={"date":DATE,"capture_policy":CLOSE_POLICY,"rows":0,"attempts":[]}
        result=run(a,[],r)
        self.assertEqual(result["games_compared"],0)
        self.assertEqual(result["not_observed_candidates"],0)
        self.assertEqual(result["games"][0]["warnings"][0]["type"],"MISSING_EVENT_SNAPSHOT")

    def test_prior_exact_team_context_and_future_rejection(self):
        a,b=fixtures()
        for r in b:
            if r["player"] in {"Peer One","Peer Two"} and r["stat"] == "pts": r["line"]="7.5"
        forecast={"date":DATE,"generated":"2026-12-27T21:53:00Z","games":[{
            "home":{"name":"Boston Celtics"},"away":{"name":"Los Angeles Lakers"},"tip":SCHEDULE,
            "props":[{"player":p,"team":"Boston Celtics"} for p in ("Peer One","Peer Two")]}]}
        self.assertEqual(run(a,b,forecast=forecast)["team_clusters"],1)
        self.assertEqual(run(a,b)["team_clusters"],0)
        forecast["games"][0]["props"].append({"player":"Peer One","team":"Los Angeles Lakers"})
        self.assertEqual(run(a,b,forecast=forecast)["team_clusters"],0)
        forecast["games"][0]["props"].pop(); forecast["generated"]="2026-12-27T23:01:00Z"
        self.assertEqual(run(a,b,forecast=forecast)["team_clusters"],0)

    def test_receipt_policy_and_slate_match_required(self):
        a,b=fixtures(); r=receipt(b); r["capture_policy"]="old"
        with self.assertRaises(ValueError): run(a,b,r)


if __name__ == "__main__": unittest.main()
