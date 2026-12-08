import json
import unittest

from engine import ipo_rhp_data as data


def filing(name, key, kind="rhp", status="parsed", filed="2026-12-01", fy=None, **extra):
    return {"name": name, "key": key, "kind": kind, "status": status, "filed": filed, "page": f"https://www.sebi.gov.in/{key.replace(' ', '-')}.html",
            "latest_fy": "2026", "fy": fy if fy is not None else {"2026": {"revenue": 100.0, "pat": 10.0}}, "stub": {}, "derived": {}, **extra}


def feed(filings, v=1):
    return json.dumps({"v": v, "generated_at": "2026-12-08T06:00:00+00:00", "filings": filings}).encode()


class LoadTests(unittest.TestCase):
    def test_reads_the_data_branch_file(self):
        rows, at = data.load_facts("o/r", None, getter=lambda url, **kw: feed([filing("A", "a")]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(at, "2026-12-08T06:00:00+00:00")

    def test_falls_back_to_the_previous_builds_copy(self):
        def down(url, **kw):
            raise OSError("no")
        previous = {"v": 1, "generated_at": "old", "filings": [filing("A", "a")]}
        rows, at = data.load_facts("o/r", previous, getter=down)
        self.assertEqual((len(rows), at), (1, "old"))

    def test_bad_data_or_no_source_gives_nothing_and_never_raises(self):
        self.assertEqual(data.load_facts("o/r", None, getter=lambda url, **kw: b"not json"), ([], None))
        self.assertEqual(data.load_facts("o/r", None, getter=lambda url, **kw: feed([], v=2)), ([], None))
        self.assertEqual(data.load_facts("", None), ([], None))
        self.assertEqual(data.load_facts("o/r", {"v": 1}, getter=lambda url, **kw: b"{}"), ([], None))


class AttachTests(unittest.TestCase):
    def test_exact_name_match_ignoring_limited_and_punctuation(self):
        rows = [{"name": "Atomberg Technologies Ltd."}, {"name": "Other Co"}]
        n = data.attach(rows, [filing("Atomberg Technologies Limited", "atomberg technologies")])
        self.assertEqual(n, 1)
        self.assertEqual(rows[0]["rhp"]["name"], "Atomberg Technologies Limited")
        self.assertNotIn("rhp", rows[1])

    def test_row_name_with_extra_words_matches_when_unambiguous(self):
        rows = [{"name": "Tempsens Instruments India IPO"}]
        self.assertEqual(data.attach(rows, [filing("Tempsens Instruments (India) Limited", "tempsens instruments")]), 1)

    def test_ambiguous_partial_match_attaches_nothing(self):
        filings = [filing("Shree Cement Works Limited", "shree cement works"), filing("Shree Cement Products Limited", "shree cement products")]
        rows = [{"name": "Shree Cement"}, {"name": "Shree Cement Industries Ltd"}]
        self.assertEqual(data.attach(rows, filings), 0)

    def test_single_word_names_need_an_exact_match(self):
        self.assertEqual(data.attach([{"name": "Atom"}], [filing("Atom Berg Limited", "atom berg")]), 0)
        self.assertEqual(data.attach([{"name": "Atom Berg"}], [filing("Atom Berg Limited", "atom berg")]), 1)

    def test_final_rhp_beats_draft_and_parsed_beats_partial(self):
        rhp = filing("Acme Tools Limited", "acme tools", kind="rhp", filed="2026-12-01")
        draft = filing("Acme Tools Limited", "acme tools", kind="draft", filed="2026-12-05")
        partial = filing("Acme Tools Limited", "acme tools", kind="rhp", status="partial", filed="2026-12-07")
        rows = [{"name": "Acme Tools"}]
        data.attach(rows, [draft, rhp])
        self.assertEqual((rows[0]["rhp"]["kind"], rows[0]["rhp"]["filed"]), ("rhp", "2026-12-01"))
        data.attach(rows, [draft, partial, rhp])
        self.assertEqual(rows[0]["rhp"]["status"], "parsed")

    def test_unreadable_pending_and_empty_filings_are_ignored(self):
        for bad in (filing("Acme Tools", "acme tools", status="unreadable"), filing("Acme Tools", "acme tools", status="new"),
                    filing("Acme Tools", "acme tools", fy={}), {"name": "Acme Tools", "status": "parsed", "fy": {"2026": {"revenue": 1}}}):
            rows = [{"name": "Acme Tools"}]
            self.assertEqual(data.attach(rows, [bad]), 0)

    def test_block_is_compact_and_a_stale_block_is_removed(self):
        fy = {str(y): {"revenue": float(y)} for y in range(2021, 2027)}
        f = filing("Acme Tools", "acme tools", fy=fy, stub={"2025-06": {"revenue": 1}, "2026-06": {"revenue": 2}}, derived={"revenue_growth_pct": 5.0},
                   issues=["x"], pdf="https://www.sebi.gov.in/x.pdf", attempts=1)
        rows = [{"name": "Acme Tools", "rhp": {"stale": True}}, {"name": "Gone Co", "rhp": {"stale": True}}]
        data.attach(rows, [f])
        block = rows[0]["rhp"]
        self.assertEqual(sorted(block["fy"]), ["2024", "2025", "2026"])
        self.assertEqual(list(block["stub"]), ["2026-06"])
        self.assertNotIn("issues", block)
        self.assertNotIn("pdf", block)
        self.assertEqual(block["derived"], {"revenue_growth_pct": 5.0})
        self.assertNotIn("rhp", rows[1])

    def test_rows_without_a_name_and_no_rows_are_safe(self):
        self.assertEqual(data.attach([{"name": None}, {}], [filing("A B", "a b")]), 0)
        self.assertEqual(data.attach(None, []), 0)
        self.assertEqual(data.attach([], [filing("A B", "a b")]), 0)


if __name__ == "__main__":
    unittest.main()
