import json
import unittest
from datetime import date, datetime, timedelta, timezone

from engine import actions as a, actions_run, bands, digest_feeds, feed_items as fi, feeds, fetch

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 11, 23, 10, 20, tzinfo=IST)
TS = int(NOW.timestamp())
TODAY = "2026-11-23"


def item(desc, text, kind="nse", symbol="ABC.NS", age_h=1):
    return {"kind": kind, "symbol": symbol, "name": "Abc Ltd", "desc": desc, "title": f"Abc: {desc}", "text": text, "ts": TS - age_h * 3600, "link": "https://example.com/f.pdf"}


class AnnouncementTests(unittest.TestCase):
    def test_the_exchange_category_decides_the_type(self):
        for desc, kind in (("Amalgamation/Merger", "merger"), ("Demerger", "demerger"), ("Scheme of Arrangement", "scheme"), ("Stock split", "split"), ("Bonus", "bonus"),
                           ("Buyback", "buyback"), ("Rights Issue", "rights"), ("Record Date", "record_date"), ("Suspension of Trading", "suspension"), ("Open Offer", "open_offer")):
            self.assertEqual(a.classify_announcement(desc, "anything"), kind)

    def test_a_precise_phrase_is_used_only_in_generic_categories(self):
        self.assertEqual(a.classify_announcement("General Updates", "Notice of delisting of equity shares"), "delisting")
        self.assertEqual(a.classify_announcement("Outcome of Board Meeting", "approved the scheme of arrangement"), "scheme")
        self.assertIsNone(a.classify_announcement("Credit Rating", "rating upgraded after merger talks"), "a specific other category is not second-guessed")
        self.assertIsNone(a.classify_announcement("General Updates", "annual general meeting notice"))

    def test_records_are_made_for_official_filings_only_and_recent_ones(self):
        rows = [item("Demerger", "NCLT order on the demerger"), item("Demerger", "x", kind="media"), item("Demerger", "old", age_h=200), item("Updates", "nothing special"),
                item(None, "BSE: Scheme of arrangement approved by shareholders", kind="bse")]
        records = a.announcement_records(rows, TS)
        self.assertEqual(sorted(r["type"] for r in records), ["demerger", "scheme"])
        self.assertTrue(all(r["source"].endswith("(official)") and r["id"] and r["group"] for r in records))

    def test_the_same_filing_twice_is_one_record(self):
        self.assertEqual(len(a.announcement_records([item("Bonus", "1:1"), item("Bonus", "1:1")], TS)), 1)


class CorporateActionTests(unittest.TestCase):
    ROWS = [{"symbol": "ABC", "comp": "Abc Ltd", "subject": "Bonus 1:1", "exDate": "25-Nov-2026", "recDate": "26-Nov-2026"},
            {"symbol": "DEF", "comp": "Def Ltd", "subject": "Interim Dividend - Rs 4 Per Share", "exDate": "25-Nov-2026", "recDate": "26-Nov-2026"},
            {"symbol": "GHI", "comp": "Ghi Ltd", "subject": "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share", "exDate": "01-Dec-2026", "recDate": "-"},
            {"symbol": "OLD", "comp": "Old Ltd", "subject": "Buy Back", "exDate": "01-Nov-2026", "recDate": "02-Nov-2026"}]

    def test_share_actions_are_kept_with_their_dates_and_dividends_are_not(self):
        records = a.corporate_action_records(self.ROWS, TS)
        self.assertEqual([(r["symbol"], r["type"], r["ex_date"]) for r in records], [("ABC.NS", "bonus", "2026-11-25"), ("GHI.NS", "split", "2026-12-01"), ("OLD.NS", "buyback", "2026-11-01")])

    def test_an_action_with_the_same_ex_and_record_date_is_listed_once(self):
        rows = a.corporate_action_records([{"symbol": "ABC", "comp": "Abc", "subject": "Rights issue", "exDate": "25-Nov-2026", "recDate": "25-Nov-2026"}], 1)
        self.assertEqual(len(a.upcoming_dates(rows, date(2026, 11, 24), 7)), 1)

    def test_upcoming_dates_cover_the_next_week_soonest_first(self):
        rows = a.upcoming_dates(a.corporate_action_records(self.ROWS, TS), date(2026, 11, 23), 7)
        self.assertEqual([(w.isoformat(), k, r["symbol"]) for w, k, r in rows], [("2026-11-25", "ex_date", "ABC.NS")], "one row per action, and the split on 1 December is 8 days away")
        self.assertEqual(len(a.upcoming_dates(a.corporate_action_records(self.ROWS, TS), date(2026, 11, 23), 8)), 2)


class CircuitWatchTests(unittest.TestCase):
    """Warnings for stocks heading for the band: price and turnover from the NSE list, evidence from what the app knows of the stock."""

    def row(self, symbol, ltp, change, band, turnover=3e7):
        return {"symbol": symbol, "series": "EQ", "ltp": str(ltp), "change": str(change), "priceBand": str(band), "turnovercsv": turnover}

    def stock(self, **extra):
        base = {"price": 110.0, "short": {"score": 45, "label": "Strong Buy"}, "news": {"score": 0.4, "items": [{"title": "x"}]}, "patterns": [{"name": "Breakout", "bias": "bullish"}],
                "pressure": {"label": "Buying pressure"}, "indicators": {"sma50": 100.0, "sma200": 95.0}, "fundamentals": {"profit_margin": 0.1, "revenue_growth": 0.2}}
        base.update(extra)
        return base

    def watch(self, upper=None, lower=None, stocks=None, **kw):
        return a.circuit_watch_records({"AllSec": {"data": upper or []}}, {"AllSec": {"data": lower or []}}, TS, TODAY, stocks, **kw)

    def test_a_stock_most_of_the_way_to_the_band_with_evidence_is_warned_about(self):
        rows = self.watch([self.row("UP", 118.0, 18.0, 20)], stocks={"UP.NS": self.stock()})
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["type"], r["progress"], r["limit"], r["points"]), ("circuit_watch_up", 0.9, 120.0, 6))
        self.assertIn("breakout pattern", r["detail"])

    def test_a_stock_at_the_limit_is_a_circuit_not_a_warning(self):
        self.assertEqual(self.watch([self.row("UP", 120.0, 20.0, 20)], stocks={"UP.NS": self.stock()}), [])

    def test_too_little_progress_or_a_move_the_wrong_way_is_not_warned_about(self):
        rows = self.watch([self.row("SLOW", 112.0, 12.0, 20), self.row("WRONG", 95.0, -5.0, 20)], stocks={"SLOW.NS": self.stock(), "WRONG.NS": self.stock()})
        self.assertEqual(rows, [], "60% of the band is below the 70% line, and a fall on the upper list is no upper-circuit warning")

    def test_a_followed_stock_without_evidence_for_the_direction_is_left_out(self):
        bare = {"price": 110.0}
        self.assertEqual(self.watch([self.row("UP", 118.0, 18.0, 20)], stocks={"UP.NS": bare}), [])
        bearish = self.stock(short={"score": -50, "label": "Strong Sell"}, news={"score": -0.5, "items": [{"t": 1}]}, patterns=[{"name": "Breakdown", "bias": "bearish"}],
                             pressure={"label": "Selling pressure"}, indicators={"sma50": 130.0, "sma200": 140.0}, fundamentals={"profit_margin": 0.1})
        self.assertEqual(self.watch([self.row("UP", 118.0, 18.0, 20)], stocks={"UP.NS": bearish}), [], "everything points down, so a rise to the upper circuit has no support")

    def test_a_lower_circuit_warning_reads_the_evidence_the_other_way(self):
        weak = self.stock(price=80.0, short={"score": -40, "label": "Sell"}, news={"score": -0.3, "items": [{"t": 1}]}, patterns=[{"name": "Breakdown", "bias": "bearish"}],
                          pressure={"label": "Selling pressure"}, indicators={"sma50": 100.0, "sma200": 110.0}, fundamentals={"profit_margin": -0.05})
        rows = self.watch(lower=[self.row("DN", 82.0, -18.0, 20)], stocks={"DN.NS": weak})
        self.assertEqual([(r["type"], r["progress"]) for r in rows], [("circuit_watch_down", 0.9)])
        self.assertIn("loss-making company", rows[0]["reasons"])

    def test_a_loss_making_company_heading_up_carries_a_caution(self):
        rows = self.watch([self.row("UP", 118.0, 18.0, 20)], stocks={"UP.NS": self.stock(fundamentals={"profit_margin": -0.2})})
        self.assertEqual(rows[0]["cautions"], ["loss-making on the last reported year"])

    def test_a_stock_the_app_does_not_follow_needs_more_progress_and_turnover(self):
        self.assertEqual(self.watch([self.row("UNK", 118.0, 18.0, 20, turnover=2e8)]) [0]["reasons"], [], "90% of the band on 20 crore: price and volume alone")
        self.assertEqual(self.watch([self.row("A", 116.0, 16.0, 20, turnover=2e8)]), [], "80% is under the 85% line for an unfollowed stock")
        self.assertEqual(self.watch([self.row("B", 118.0, 18.0, 20, turnover=3e7)]), [], "3 crore is under the 10 crore line for an unfollowed stock")

    def test_small_bands_and_thin_trading_are_left_out_and_bad_rows_do_not_raise(self):
        rows = self.watch([self.row("TWO", 101.8, 1.8, 2), self.row("TINY", 118.0, 18.0, 20, turnover=1e6), {"symbol": "X"}, {"ltp": "abc"}, "junk"], stocks={"TWO.NS": self.stock(), "TINY.NS": self.stock()})
        self.assertEqual(rows, [])

    def test_the_strongest_warning_comes_first_and_the_alert_line_names_the_evidence(self):
        records = self.watch([self.row("A", 116.0, 16.0, 20), self.row("B", 119.0, 19.0, 20)], stocks={"A.NS": self.stock(), "B.NS": self.stock(patterns=[])})
        self.assertEqual([r["symbol"] for r in records], ["A.NS", "B.NS"], "more evidence first")
        items, _ = fi.action_alert_items(records, {}, TS)
        self.assertEqual(items[0]["title"], fi.UP + " NEAR UPPER LIMIT NOW")
        self.assertIn("breakout pattern", items[0]["text"])

    def test_a_warning_is_one_record_per_stock_and_day(self):
        first = self.watch([self.row("UP", 118.0, 18.0, 20)], stocks={"UP.NS": self.stock()})
        again = self.watch([self.row("UP", 119.0, 19.0, 20)], stocks={"UP.NS": self.stock()})
        self.assertEqual(first[0]["id"], again[0]["id"])


class CircuitLogTests(unittest.TestCase):
    """The list for the next session and the record of how circuit warnings turned out."""

    def rec(self, kind, symbol, day=TODAY, **extra):
        base = {"id": f"{kind}-{symbol}-{day}", "type": kind, "symbol": symbol + ".NS", "name": symbol, "date": day, "ts": TS, "band": 20, "price": 120.0, "move_pct": 20.0,
                "turnover": 3e8, "points": 2, "reasons": ["breakout pattern"], "cautions": []}
        base.update(extra)
        return base

    def test_candidates_are_ranked_by_evidence_and_a_hit_and_its_warning_are_one_stock(self):
        records = [self.rec("circuit_watch_up", "AAA", progress=0.9, points=3), self.rec("upper_circuit", "AAA", points=2), self.rec("circuit_watch_up", "BBB", progress=0.88, points=1, turnover=3e7),
                   self.rec("upper_circuit", "CCC", points=0, reasons=[], turnover=3e7), self.rec("upper_circuit", "OLD", day="2026-11-20")]
        got = a.next_session_candidates(records, TODAY)
        self.assertEqual([(c["symbol"], c["score"], c["hit"]) for c in got], [("AAA.NS", 6, True)], "BBB (score 1), CCC (2) and a hit from another day are not candidates")
        self.assertEqual(got[0]["points"], 3, "the best evidence of the two records is kept")

    def test_a_big_hit_without_evidence_still_qualifies_on_turnover(self):
        records = [self.rec("upper_circuit", "BIG", points=0, reasons=[], turnover=3e8)]
        self.assertEqual([c["symbol"] for c in a.next_session_candidates(records, TODAY)], ["BIG.NS"], "2 for the hit and 1 for 20 crore of trading")

    def test_a_warning_is_a_hit_the_same_day_it_reaches_the_circuit_and_a_miss_once_the_day_is_over(self):
        watch = self.rec("circuit_watch_up", "AAA", progress=0.9)
        log = a.track_circuit_log(None, [watch], [], TODAY, True, False, TS)
        self.assertEqual(next(iter(log["alerts"].values()))["result"], "open")
        log = a.track_circuit_log(log, [watch, self.rec("upper_circuit", "AAA")], [], TODAY, True, False, TS)
        self.assertEqual(next(iter(log["alerts"].values()))["result"], "hit")
        miss = a.track_circuit_log(a.track_circuit_log(None, [watch], [], TODAY, True, False, TS), [watch], [], TODAY, False, True, TS)
        self.assertEqual(next(iter(miss["alerts"].values()))["result"], "miss", "the session is over and it never got there")
        wrong_way = a.track_circuit_log(a.track_circuit_log(None, [watch], [], TODAY, True, False, TS), [watch, self.rec("lower_circuit", "AAA")], [], TODAY, True, False, TS)
        self.assertEqual(next(iter(wrong_way["alerts"].values()))["result"], "open", "a lower circuit does not make an upper-circuit warning right")

    def test_a_next_session_candidate_is_judged_on_the_next_open_day(self):
        candidates = a.next_session_candidates([self.rec("upper_circuit", "AAA")], TODAY)
        log = a.track_circuit_log(None, [self.rec("upper_circuit", "AAA")], candidates, TODAY, False, True, TS)
        entry = next(v for v in log["alerts"].values() if v["kind"] == "next")
        self.assertEqual(entry["result"], "open", "no later open day has been seen yet")
        log = a.track_circuit_log(log, [], [], "2026-11-24", True, False, TS)
        self.assertEqual(next(v for v in log["alerts"].values() if v["kind"] == "next")["result"], "open", "the next day is not over")
        hit = a.track_circuit_log(log, [self.rec("upper_circuit", "AAA", day="2026-11-24")], [], "2026-11-24", True, False, TS)
        self.assertEqual(next(v for v in hit["alerts"].values() if v["kind"] == "next")["result"], "hit")
        miss = a.track_circuit_log(log, [], [], "2026-11-24", False, True, TS)
        self.assertEqual(next(v for v in miss["alerts"].values() if v["kind"] == "next")["result"], "miss")

    def test_listing_again_the_same_day_does_not_double_count_and_old_entries_are_dropped(self):
        candidates = a.next_session_candidates([self.rec("upper_circuit", "AAA")], TODAY)
        once = a.track_circuit_log(None, [], candidates, TODAY, False, True, TS)
        twice = a.track_circuit_log(once, [], candidates, TODAY, False, True, TS)
        self.assertEqual(len(twice["alerts"]), 1)
        old = {"alerts": {"x": {"kind": "watch", "symbol": "Z.NS", "direction": "upper", "day": "2026-08-01", "result": "miss"}}, "days": []}
        self.assertEqual(a.track_circuit_log(old, [], [], TODAY, True, False, TS)["alerts"], {})

    def test_the_summary_counts_settled_warnings_and_says_when_there_are_too_few(self):
        log = {"alerts": {str(i): {"kind": "watch", "symbol": "A.NS", "direction": "upper", "day": TODAY, "result": "hit" if i < 3 else "miss" if i < 10 else "open"} for i in range(12)}}
        got = a.circuit_log_summary(log)["watch"]
        self.assertEqual((got["settled"], got["hits"], got["open"], got["reliable"]), (10, 3, 2, False))
        self.assertEqual(len(got["range"]), 2)
        self.assertIsNone(a.circuit_log_summary(None)["watch"]["range"])

    def test_the_next_session_entries_name_the_evidence_and_say_it_is_not_certain(self):
        entries = fi.circuit_next_entries([self.rec("upper_circuit", "AAA", points=3, reasons=["breakout pattern", "news tone is positive"], cautions=["loss-making on the last reported year"])], TODAY)
        self.assertEqual(len(entries), 1)
        text = digest_feeds.render_feed(entries, [None], TS, "Circuit watch for the next session", ["#CircuitWatch"])[0][0]
        self.assertIn("For: breakout pattern, news tone is positive", text)
        self.assertIn("Against: loss-making", text)
        self.assertIn("A possibility, not a prediction", text)
        self.assertEqual(entries[0]["heading"], "AAA: hit the upper circuit today")
        self.assertEqual(fi.circuit_next_entries([], TODAY), [])

    def test_the_next_session_feed_exists_and_runs_after_the_close(self):
        self.assertIn("circuit_next", feeds.settings())
        self.assertEqual(feeds.FEEDS["circuit_next"]["start"], "15:50")


class CircuitTests(unittest.TestCase):
    def row(self, symbol, ltp, change, band, turnover=3e7, series="EQ"):
        return {"symbol": symbol, "series": series, "ltp": str(ltp), "change": str(change), "priceBand": str(band), "turnovercsv": turnover}

    def test_a_stock_at_the_band_limit_is_a_circuit_and_one_below_it_is_not(self):
        upper = {"AllSec": {"data": [self.row("UP", 120.0, 20.0, 20), self.row("NEAR", 11.0, 1.0, 20), self.row("TINY", 105.0, 5.0, 5, turnover=1e6), self.row("TWO", 102.0, 2.0, 2)]}}
        lower = {"AllSec": {"data": [self.row("DN", 95.0, -5.0, 5, series="BE"), self.row("WRONGWAY", 95.0, 5.0, 5)]}}
        records = a.circuit_records(upper, lower, TS, TODAY)
        self.assertEqual({(r["symbol"], r["type"]) for r in records}, {("UP.NS", "upper_circuit"), ("DN.NS", "lower_circuit")})
        self.assertEqual(len(records), 2)
        self.assertEqual(len(a.circuit_records(upper, lower, TS, TODAY, min_band=2, min_turnover=1e5)), 4, "a lower bar adds the 2% band and the thin stock")

    def test_a_circuit_is_one_record_per_stock_and_day(self):
        upper = {"AllSec": {"data": [self.row("UP", 120.0, 20.0, 20)]}}
        first = a.circuit_records(upper, None, TS, TODAY)[0]["id"]
        self.assertEqual(first, a.circuit_records(upper, None, TS + 900, TODAY)[0]["id"])
        self.assertNotEqual(first, a.circuit_records(upper, None, TS, "2026-11-24")[0]["id"])

    def test_bad_rows_are_skipped_without_error(self):
        bad = {"AllSec": {"data": [{"symbol": "X"}, {"symbol": "Y", "ltp": "abc", "change": "1", "priceBand": "5"}, "nonsense"]}}
        self.assertEqual(a.circuit_records(bad, bad, TS, TODAY), [])
        self.assertEqual(a.circuit_records(None, [], TS, TODAY), [])


class SurveillanceTests(unittest.TestCase):
    ASM = {"longterm": {"data": [{"symbol": "AAA", "companyName": "Aaa Ltd", "asmSurvIndicator": "Stage I", "survDesc": "LTASM"}]}, "shortterm": {"data": []}}
    GSM = [{"symbol": "GGG", "companyName": "Ggg Ltd", "gsmStage": "II", "survDesc": "GSM stage II"}]

    def test_the_first_read_only_records_the_lists_then_changes_are_reported(self):
        records, state = a.surveillance_records(self.ASM, self.GSM, None, TS, TODAY)
        self.assertEqual(records, [])
        self.assertEqual(len(state), 2)
        bigger = {"longterm": {"data": self.ASM["longterm"]["data"] + [{"symbol": "NEW", "companyName": "New Ltd", "asmSurvIndicator": "Stage II", "survDesc": "d"}]}, "shortterm": {"data": []}}
        records, state = a.surveillance_records(bigger, [], state, TS, TODAY)
        text = sorted(r["title"] for r in records)
        self.assertEqual(text, ["Added to the ASM list: Long-term Stage II", "Removed from the GSM list: Stage II"])

    def test_the_ban_file_reports_entries_and_exits(self):
        first, state = a.fo_ban_records("Securities in Ban For Trade Date 23-NOV-2026:\n1,MANAPPURAM\n2,ZEEL\n", None, TS, TODAY)
        self.assertEqual((first, state), ([], ["MANAPPURAM", "ZEEL"]))
        records, state = a.fo_ban_records("Securities in Ban For Trade Date 24-NOV-2026:\n1,MANAPPURAM\n2,SAIL\n", state, TS, TODAY)
        self.assertEqual(sorted(r["title"] for r in records), ["SAIL entered the F&O ban period", "ZEEL left the F&O ban period"])
        self.assertEqual(a.fo_ban_records("<html>error</html>", state, TS, TODAY), ([], state), "a bad answer changes nothing")


class QuoteMoveTests(unittest.TestCase):
    def test_gaps_need_liquidity_and_both_prices(self):
        q = {"open": 104.5, "prev_close": 100.0, "price": 105.0, "avg_volume": 500000, "cap": 1e10, "state": "REGULAR"}
        records = a.gap_records({"A.NS": q, "B.NS": {**q, "open": 101.0}, "C.NS": {**q, "avg_volume": 10}, "D.NS": {**q, "open": None}, "E.NS": {**q, "open": 95.0}}, {k: "IN" for k in "ABCDE" if False} | {f"{k}.NS": "IN" for k in "ABCDE"}, TS, TODAY)
        self.assertEqual({(r["symbol"], r["type"]) for r in records}, {("A.NS", "gap_up"), ("E.NS", "gap_down")})

    def test_surge_and_crash_need_ten_percent(self):
        events = [{"symbol": "A.NS", "move": 12.0, "tags": ["+12.0%"], "price": 10.0}, {"symbol": "B.NS", "move": -11.0, "tags": [], "price": 5.0}, {"symbol": "C.NS", "move": 9.0, "tags": [], "price": 1.0}]
        self.assertEqual([(r["symbol"], r["type"]) for r in a.surge_crash_records(events, {}, TS, TODAY)], [("A.NS", "surge"), ("B.NS", "crash")])


class ArchiveTests(unittest.TestCase):
    def test_the_archive_keeps_first_seen_time_drops_old_records_and_caps(self):
        old = [{"id": "1", "ts": TS - 8 * 86400, "type": "bonus"}, {"id": "2", "ts": TS - 3600, "type": "split", "title": "a"}]
        merged = a.merge_archive(old, [{"id": "2", "ts": TS, "type": "split", "title": "b"}, {"id": "3", "ts": TS, "type": "bonus"}], TS)
        self.assertEqual([r["id"] for r in merged], ["3", "2"], "the 8-day-old record is gone, newest first")
        self.assertEqual(next(r for r in merged if r["id"] == "2")["ts"], TS - 3600, "first seen time kept")
        self.assertEqual(next(r for r in merged if r["id"] == "2")["title"], "b", "newer fields win")
        self.assertEqual(len(a.merge_archive([], [{"id": str(i), "ts": TS} for i in range(900)], TS, cap=800)), 800)


class AlertItemTests(unittest.TestCase):
    def records(self):
        return (a.announcement_records([item("Demerger", "NCLT order on the demerger")], TS)
                + a.circuit_records({"AllSec": {"data": [{"symbol": "UP", "series": "EQ", "ltp": "120", "change": "20", "priceBand": "20", "turnovercsv": 3e7}]}}, None, TS, TODAY)
                + a.surveillance_records({"longterm": {"data": [{"symbol": "N", "asmSurvIndicator": "Stage I"}]}, "shortterm": {}}, [], [], TS, TODAY)[0])

    def test_the_first_run_only_remembers_and_later_runs_alert_each_record_once(self):
        records = self.records()
        items, seen = fi.action_alert_items(records, None, TS, baseline=True)
        self.assertEqual(items, [])
        self.assertEqual(len(seen), len(records))
        items, seen = fi.action_alert_items(records, seen, TS + 60)
        self.assertEqual(items, [], "already seen")
        items, _ = fi.action_alert_items(records, {}, TS)
        self.assertEqual(sorted((i["feed"], i["kind"]) for i in items), [("circuits", "line"), ("corp_actions", "entry"), ("surveillance", "line")])

    def test_removals_from_surveillance_lists_are_not_alerted(self):
        records, _ = a.surveillance_records({"longterm": {"data": []}, "shortterm": {}}, [], ["asm|N|Long-term Stage I"], TS, TODAY)
        self.assertEqual(fi.action_alert_items(records, {}, TS)[0], [])

    def test_each_feed_is_capped_per_run(self):
        many = [{"id": str(i), "type": "upper_circuit", "label": "Upper circuit", "symbol": f"S{i}.NS", "name": f"S{i}", "band": 5.0, "price": 10.0, "move_pct": 5.0, "turnover": 2e7, "title": "t", "source": "s", "date": TODAY} for i in range(40)]
        items, _ = fi.action_alert_items(many, {}, TS)
        self.assertEqual(len(items), fi.LIMITS["circuits"])

    def test_the_messages_render_with_hashtags_and_the_new_feeds_exist(self):
        items, _ = fi.action_alert_items(self.records(), {}, TS)
        for feed in ("circuits", "corp_actions", "surveillance", "gaps", "action_dates"):
            self.assertIn(feed, feeds.settings())
        text = " ".join(digest_feeds.render_feed([i for i in items if i["feed"] == "corp_actions"], [None], TS, "Corporate actions", ["#CorporateActions"])[0][0].split())
        self.assertIn("#ABC #Demerger #CorporateAction", text)
        self.assertIn(">Read filing</a>", digest_feeds.render_feed([i for i in items if i["feed"] == "corp_actions"], [None], TS, "Corporate actions", ["#CorporateActions"])[0][0], "an official filing says Read filing")
        line = digest_feeds.render_feed([i for i in items if i["feed"] == "circuits"], [None], TS, "Circuit hits", ["#Circuits"])[0][0]
        self.assertIn("UPPER CIRCUIT", line)
        self.assertIn("#UpperCircuit", line)

    def test_ex_dates_are_listed_for_the_week_ahead(self):
        records = a.corporate_action_records(CorporateActionTests.ROWS, TS)
        entries = fi.action_dates_entries(records, date(2026, 11, 23))
        self.assertEqual(len(entries), 1, "one entry per action, not one for each of its dates")
        self.assertIn("ex-date 25 Nov", entries[0]["heading"])


class RiseCrashTests(unittest.TestCase):
    def test_movers_are_split_into_rising_and_falling_with_surge_and_crash_tags(self):
        movers = [{"kind": "mover", "symbol": "A.NS", "name": "A", "tags": ["+12.0%"], "price": 10.0, "currency": "INR", "move": 12.0},
                  {"kind": "mover", "symbol": "B.NS", "name": "B", "tags": ["-11.0%"], "price": 9.0, "currency": "INR", "move": -11.0},
                  {"kind": "mover", "symbol": "C.NS", "name": "C", "tags": ["-8.5%"], "price": 9.0, "currency": "INR", "move": -8.5}]
        text = digest_feeds.render_feed(sorted(movers, key=lambda i: (i["move"] < 0)), [None] * 3, TS, "Movers", ["#Movers"])[0][0]
        self.assertIn("RISING", text)
        self.assertIn("FALLING", text)
        self.assertIn("#Surge", text)
        self.assertIn("#Crash", text)
        self.assertIn("#Falling", text)


class CollectTests(unittest.TestCase):
    def getter(self, calls):
        def get(url, headers=None, retries=0, timeout=0):
            calls.append(url)
            if "corporateActions" in url:
                return json.dumps(CorporateActionTests.ROWS).encode()
            if "price-band" in url:
                side = "upper" if "upper" in url else "lower"
                row = {"symbol": "UP" if side == "upper" else "DN", "series": "EQ", "ltp": "120" if side == "upper" else "95", "change": "20" if side == "upper" else "-5",
                       "priceBand": "20" if side == "upper" else "5", "turnovercsv": 3e7}
                return json.dumps({"AllSec": {"data": [row]}}).encode()
            if "reportASM" in url:
                return json.dumps(SurveillanceTests.ASM).encode()
            if "reportGSM" in url:
                return json.dumps(SurveillanceTests.GSM).encode()
            if "secban" in url:
                return b"Securities in Ban For Trade Date 23-NOV-2026:\n1,ZEEL\n"
            raise AssertionError(url)
        return get

    def test_every_source_is_read_and_slow_ones_are_not_read_again_within_the_hour(self):
        calls, nse = [], {}
        records, memory = actions_run.collect(NOW, TS, nse, [item("Demerger", "x")], {}, {}, True, [], {}, {}, getter=self.getter(calls))
        kinds = {r["type"] for r in records}
        self.assertTrue({"demerger", "bonus", "upper_circuit", "lower_circuit"} <= kinds)
        self.assertEqual(len(calls), 6)
        self.assertEqual(memory["ban_state"], ["ZEEL"])
        later = NOW + timedelta(minutes=10)
        calls.clear()
        actions_run.collect(later, int(later.timestamp()), nse, [], {}, {}, True, [], {}, memory, getter=self.getter(calls))
        self.assertEqual(sorted(u.split("?")[1] for u in calls), ["index=lower", "index=upper"], "only the price bands are read every run")

    def test_circuits_are_not_read_when_the_market_is_closed_and_a_failing_source_changes_nothing(self):
        calls, nse = [], {}
        actions_run.collect(NOW, TS, nse, [], {}, {}, False, [], {}, {}, getter=self.getter(calls))
        self.assertFalse(any("price-band" in u for u in calls))

        def failing(url, **kw):
            raise actions_run.sessions.FetchError("HTTP Error 403")
        records, memory = actions_run.collect(NOW, TS, {}, [item("Bonus", "1:1")], {}, {}, True, [], {}, {"ban_state": ["X"]}, getter=failing)
        self.assertEqual([r["type"] for r in records], ["bonus"], "announcements still come from what was already read")
        self.assertEqual(memory["ban_state"], ["X"], "a failed read keeps the last state")

    def test_the_status_lists_every_source(self):
        nse = {}
        actions_run.collect(NOW, TS, nse, [], {}, {}, True, [], {}, {}, getter=self.getter([]))
        status = actions_run.source_status(nse)
        self.assertEqual(len(status), 7)
        self.assertTrue(all(s["ok"] for s in status if s["name"] != "NSE price band list"), "the band list is read by engine/bands.py, not by collect")


if __name__ == "__main__":
    unittest.main()


class CorporateActionTrimTests(unittest.TestCase):
    def rec(self, i, kind, symbol, title):
        return {"id": f"r{i}", "type": kind, "symbol": symbol, "name": symbol, "label": kind, "title": title, "detail": "", "source": "NSE", "date": "2026-12-10"}

    def test_paperwork_and_repeat_filings_are_not_posted(self):
        records = [self.rec(1, "buyback", "A.NS", "A has informed the Exchange about Buyback"),
                   self.rec(2, "buyback", "A.NS", "A has informed the Exchange about public Announcement - Buyback of Shares"),
                   self.rec(3, "buyback", "B.NS", "B has informed the Exchange about post Buyback Public Announcement"),
                   self.rec(4, "split", "C.NS", "C has informed the Exchange about New ISIN pursuant to stock split"),
                   self.rec(5, "suspension", "D.NS", "trading in Non-Convertible Debentures of D shall be suspended"),
                   self.rec(6, "split", "E.NS", "Face Value Split (Sub-Division) - From Rs 10 To Rs 2")]
        items, seen = fi.action_alert_items(records, {}, 1765000000)
        self.assertEqual([i["symbol"] for i in items], ["A.NS", "E.NS"])
        self.assertEqual(len([k for k in seen if not k.startswith("repeat|")]), 6, "trimmed records are still remembered, so they are not reconsidered")


class CorporateActionTextTests(unittest.TestCase):
    def rec(self, kind, title, detail="", label=None, symbol="A.NS", i=1):
        return {"id": f"r{i}", "type": kind, "symbol": symbol, "name": "Aaa Industries Limited", "label": label or kind.title(), "title": title, "detail": detail, "source": "NSE", "date": "2026-12-10"}

    def points(self, *records):
        items, _ = fi.action_alert_items(list(records), {}, 1765000000)
        return items

    def test_the_lead_in_is_dropped_and_the_company_suffix_is_left_off_the_heading(self):
        item = self.points(self.rec("merger", "Aaa Industries Limited has informed the Exchange about Plan of Merger of wholly owned subsidiaries"))[0]
        self.assertEqual(item["heading"], "Aaa Industries: Merger")
        self.assertEqual(item["points"][0], "Plan of Merger of wholly owned subsidiaries")

    def test_split_figures_and_dates_come_first_and_the_title_is_not_repeated(self):
        item = self.points(self.rec("split", "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share", "Ex-date 2026-12-10, Record date 2026-12-10", "Stock split"))[0]
        self.assertEqual(item["points"][0], "Face value Rs 10 to Rs 2; Ex-date 10 Dec, Record date 10 Dec")
        self.assertEqual(len(item["points"]), 2, "the figures and the source: the title says nothing more")

    def test_a_price_per_share_and_a_ratio_are_read_from_the_title(self):
        self.assertIn("Rs 350 per share", self.points(self.rec("buyback", "Board approved buyback of shares at Rs 350 per share"))[0]["points"][0])
        self.assertIn("Ratio 1:1", self.points(self.rec("bonus", "Board recommended bonus shares in the ratio 1:1"))[0]["points"][0])

    def test_a_title_that_only_repeats_the_kind_is_not_a_bullet(self):
        item = self.points(self.rec("buyback", "Buyback"))[0]
        self.assertEqual(item["points"], ["Source: NSE \u00b7 10 Dec"])

    def test_the_same_kind_for_a_company_waits_three_days_and_one_filing_is_not_posted_under_two_kinds(self):
        first = self.rec("buyback", "Aaa has informed the Exchange about Buyback")
        items, seen = fi.action_alert_items([first], {}, 1765000000)
        self.assertEqual(len(items), 1)
        later = {**first, "id": "r2", "title": "Aaa has informed the Exchange about public Announcement - Buyback of Shares"}
        self.assertEqual(fi.action_alert_items([later], seen, 1765000000 + 86400)[0], [], "another filing of the same kind a day later")
        self.assertEqual(len(fi.action_alert_items([{**later, "id": "r3"}], seen, 1765000000 + 4 * 86400)[0]), 1, "four days later it is news again")
        one = self.rec("merger", "Aaa has informed the Exchange regarding Record Date fixed for 18 Dec", i=1, symbol="B.NS")
        two = {**one, "id": "r9", "type": "record_date", "label": "Record date"}
        self.assertEqual(len(self.points(one, two)), 1)


class CircuitContextTests(unittest.TestCase):
    ROW = {"symbol": "ZZ", "series": "EQ", "ltp": "117", "change": "17", "priceBand": "20", "turnovercsv": 3e8}

    def watch(self, context, stocks=None, **kw):
        return a.circuit_watch_records({"AllSec": {"data": [self.ROW]}}, None, TS, TODAY, stocks, context=context, **kw)

    def followed(self):
        return {"ZZ.NS": {"price": 117, "short": {"score": 40, "label": "Buy"}, "news": {"items": [1], "score": 0.5}}}

    def test_surveillance_costs_a_point_and_adds_a_caution(self):
        ctx = a.circuit_context(["asm|ZZ|Long-term 1"], None, [], TODAY)
        plain = self.watch(None, self.followed())[0]
        flagged = self.watch(ctx, self.followed())[0]
        self.assertEqual(flagged["points"], plain["points"] - 1)
        self.assertIn("surveillance", flagged["tags"])
        self.assertTrue(any("surveillance list" in c for c in flagged["cautions"]))

    def test_a_followed_stock_with_only_one_point_drops_out_when_it_is_on_a_surveillance_list(self):
        stock = {"ZZ.NS": {"price": 117, "short": {"score": 40, "label": "Buy"}}}
        self.assertEqual(len(self.watch(None, stock)), 1)
        self.assertEqual(self.watch(a.circuit_context(["gsm|ZZ|Stage 1"], None, [], TODAY), stock), [])

    def test_a_wider_band_helps_an_upper_warning_and_a_narrower_one_counts_against_it(self):
        wider = {"changes": {"ZZ": {"from": 10.0, "to": 20.0, "date": "2026-11-20"}}}
        narrower = {"changes": {"ZZ": {"from": 20.0, "to": 10.0, "date": "2026-11-20"}}}
        base = self.watch(None, self.followed())[0]["points"]
        up = self.watch(a.circuit_context([], wider, [], TODAY), self.followed())[0]
        down = self.watch(a.circuit_context([], narrower, [], TODAY), self.followed())[0]
        self.assertEqual((up["points"], down["points"]), (base + 1, base - 1))
        self.assertIn("band_wider", up["tags"])
        self.assertIn("band_narrower", down["tags"])

    def test_a_short_run_adds_a_point_and_a_long_run_is_a_caution(self):
        def hits(days):
            return [{"type": "upper_circuit", "symbol": "ZZ.NS", "date": d} for d in days]
        base = self.watch(None, self.followed())[0]["points"]
        two = self.watch(a.circuit_context([], None, hits(["2026-11-20", "2026-11-23"]), TODAY), self.followed())[0]
        self.assertEqual(two["points"], base + 1)
        self.assertIn("short_run", two["tags"])
        days = ["2026-11-18", "2026-11-19", "2026-11-20", "2026-11-23"]
        long = self.watch(a.circuit_context([], None, hits(days), TODAY), self.followed())[0]
        self.assertEqual(long["points"], base)
        self.assertTrue(any("straight days" in c for c in long["cautions"]))

    def test_a_run_ends_when_a_trading_day_is_missed(self):
        archive = [{"type": "upper_circuit", "symbol": "ZZ.NS", "date": "2026-11-18"}, {"type": "upper_circuit", "symbol": "OTHER.NS", "date": "2026-11-19"},
                   {"type": "upper_circuit", "symbol": "ZZ.NS", "date": "2026-11-20"}]
        ctx = a.circuit_context([], None, archive, TODAY)
        self.assertEqual(ctx["streaks"][("ZZ", "upper")], 1)

    def test_tags_are_logged_and_summed_when_a_warning_settles(self):
        rec = a.circuit_watch_records({"AllSec": {"data": [self.ROW]}}, None, TS, TODAY, self.followed())[0]
        log = a.track_circuit_log(None, [rec], [], TODAY, True, False, TS)
        self.assertEqual(sorted(log["alerts"][rec["id"]]["tags"]), sorted(rec["tags"]))
        hit = {"type": "upper_circuit", "symbol": "ZZ.NS", "date": TODAY}
        log = a.track_circuit_log(log, [rec, hit], [], TODAY, True, False, TS)
        summary = a.circuit_log_summary(log)
        self.assertEqual(summary["by_tag"]["news"], {"settled": 1, "hits": 1})


class BandListTests(unittest.TestCase):
    TEXT = 'Symbol,Series,Security Name,Band,Remarks\nAAA,EQ,A LTD,20,"-"\nBBB,EQ,B LTD,5,"-"\nCCC,EQ,C LTD,No Band,"-"\n,EQ,X,5,"-"\nDDD,EQ,D LTD,abc,"-"\n'

    def test_parse_reads_bands_and_skips_bad_rows(self):
        self.assertEqual(bands.parse(self.TEXT), {"AAA": 20.0, "BBB": 5.0, "CCC": 0.0})

    def test_update_records_changes_between_lists_and_keeps_them_ten_days(self):
        from datetime import datetime, timezone
        now = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)
        days = {"09122026": self.TEXT, "08122026": self.TEXT.replace("AAA,EQ,A LTD,20", "AAA,EQ,A LTD,10")}

        def getter(url, headers=None, retries=2):
            for stamp, text in days.items():
                if stamp in url:
                    return text.encode()
            raise fetch.FetchError("404")
        first = bands.update(None, now, {}, getter=getter, log=lambda *_: None)
        self.assertEqual((first["date"], first["changes"]), ("2026-12-09", {}), "the first list has nothing to compare with")
        days.pop("09122026")
        days["09122026"] = self.TEXT
        later = bands.update({**first, "date": "2026-12-08", "bands": bands.parse(days["08122026"]), "checked_at": None}, now, {}, getter=getter, log=lambda *_: None)
        self.assertEqual(later["changes"], {"AAA": {"from": 10.0, "to": 20.0, "date": "2026-12-09"}})
        self.assertEqual(bands.update(later, now, {}, getter=getter, log=lambda *_: None)["checked_at"], later["checked_at"], "not checked again within the hour")


class MarketMovementTests(unittest.TestCase):
    def row(self, symbol, ltp, change, band=20, turnover=3e8):
        return {"symbol": symbol, "series": "EQ", "ltp": str(ltp), "change": str(change), "priceBand": str(band), "turnovercsv": turnover}

    def test_an_index_move_the_same_way_adds_a_point_and_the_other_way_is_a_caution(self):
        stock = {"ZZ.NS": {"price": 117, "sector": "Tech", "short": {"score": 40, "label": "Buy"}}}
        upper = {"AllSec": {"data": [self.row("ZZ", 117, 17)]}}
        base = a.circuit_watch_records(upper, None, TS, TODAY, stock, context=a.circuit_context([], None, [], TODAY))[0]
        with_it = a.circuit_watch_records(upper, None, TS, TODAY, stock, context=a.circuit_context([], None, [], TODAY, index_pct=1.2))[0]
        against = a.circuit_watch_records(upper, None, TS, TODAY, stock, context=a.circuit_context([], None, [], TODAY, index_pct=-1.2))[0]
        self.assertEqual((with_it["points"], against["points"]), (base["points"] + 1, base["points"]))
        self.assertIn("market_with", with_it["tags"])
        self.assertIn("market_against", against["tags"])

    def test_a_wave_of_upper_circuits_and_sector_peers_each_add_a_point(self):
        hits = [self.row(f"H{i}", 120, 20) for i in range(10)]
        stocks = {f"H{i}.NS": {"sector": "Metals"} for i in range(10)}
        stocks["ZZ.NS"] = {"price": 117, "sector": "Metals", "short": {"score": 40, "label": "Buy"}}
        upper = {"AllSec": {"data": hits + [self.row("ZZ", 117, 17)]}}
        rec = a.circuit_watch_records(upper, None, TS, TODAY, stocks)[0]
        self.assertIn("wave", rec["tags"])
        self.assertIn("sector_wave", rec["tags"])
        self.assertTrue(any("10 other Metals stocks" in r for r in rec["reasons"]))

    def test_a_few_hits_are_not_a_wave(self):
        stocks = {"ZZ.NS": {"price": 117, "sector": "Metals", "short": {"score": 40, "label": "Buy"}}}
        upper = {"AllSec": {"data": [self.row("H1", 120, 20), self.row("ZZ", 117, 17)]}}
        self.assertNotIn("wave", a.circuit_watch_records(upper, None, TS, TODAY, stocks)[0]["tags"])
