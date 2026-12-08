import unittest
from datetime import datetime, timezone

from engine import fetch, ipo_rhp_job as job

NOW = datetime(2026, 12, 8, 6, 0, tzinfo=timezone.utc)

RHP_PAGE = """<table><tbody>
<tr role='row'><td>Dec 07, 2026</td><td><a href="https://www.sebi.gov.in/filings/public-issues/dec-2026/atomberg-technologies-limited-rhp_91873.html" target="_blank" title="Atomberg Technologies Limited � RHP <br><a href= 'https://www.sebi.gov.in/sebi_data/commondocs/dec-2026/Atomberg.pdf' style=color:#000000> Atomberg Technologies Limited � Abridged Prospectus</a>" class="points"> x</a></td></tr>
<tr role='row'><td>Dec 04, 2026</td><td><a href="https://www.sebi.gov.in/filings/public-issues/dec-2026/swara-corrigendum_87659.html" target="_blank" title="Swara Baby Products Limited - Corrigendum to RHP" class="points"> x</a></td></tr>
<tr role='row'><td>Oct 26, 2026</td><td><a href="https://www.sebi.gov.in/filings/public-issues/oct-2026/bls-addendum_1.html" target="_blank" title="BLS Polymers Limited - Addendum to RHP and Price Band" class="points"> x</a></td></tr>
<tr role='row'><td>Oct 22, 2026</td><td><a href="https://www.sebi.gov.in/filings/public-issues/oct-2026/sfc-rhp_2.html" target="_blank" title="SFC Environmental Technologies Ltd.- RHP" class="points"> x</a></td></tr>
<tr role='row'><td>Oct 20, 2026</td><td><a href="https://evil.example/x.html" target="_blank" title="Not Sebi Limited - RHP" class="points"> x</a></td></tr>
</tbody></table>"""

DRAFT_PAGE = """<table><tbody>
<tr role='row'><td>Dec 02, 2026</td><td><a href="https://www.sebi.gov.in/filings/public-issues/dec-2026/meganet-drhp_3.html" target="_blank" title="Meganet Technologies Global Limited � DRHP " class="points"> x</a></td></tr>
<tr role='row'><td>Nov 27, 2026</td><td><a href="https://www.sebi.gov.in/filings/public-issues/nov-2026/swaraj-udrhp_4.html" target="_blank" title="Swaraj Green Power and Fuel Limited - UDRHP-1" class="points"> x</a></td></tr>
</tbody></table>"""

DETAIL = "<a href='https://www.sebi.gov.in/sebi_data/commondocs/dec-2026/Atomberg Technologies Limited-p_p.pdf'>x</a>"

GOOD_TEXT = """(in ₹ million)
Particulars
Fiscal 2026 Fiscal 2025 Fiscal 2024
Revenue from operations 100.00 90.00 80.00
PAT 9.00 8.00 7.00
"""


class Fakes:
    """Stands in for the network: pages and PDFs by URL; records what was asked for."""

    def __init__(self, pages=None, pdfs=None, texts=None):
        self.pages = {job.LISTINGS[0][1]: RHP_PAGE, job.LISTINGS[1][1]: DRAFT_PAGE, **(pages or {})}
        self.pdfs, self.texts, self.asked = pdfs or {}, texts or {}, []

    def text(self, url):
        self.asked.append(url)
        page = self.pages.get(url, DETAIL)
        if isinstance(page, Exception):
            raise page
        return page

    def pdf(self, url):
        self.asked.append(url)
        data = self.pdfs.get(url, b"%PDF fake")
        if isinstance(data, Exception):
            raise data
        return data

    def convert(self, data):
        return self.texts.get(data, GOOD_TEXT)

    def run(self, stored=(), **kw):
        return job.run(NOW, list(stored), self.text, self.pdf, self.convert, sleep=lambda s: None, log=lambda *a: None, **kw)


class NameTests(unittest.TestCase):
    def test_company_key_ignores_suffixes_and_punctuation(self):
        self.assertEqual(job.company_key("Atomberg Technologies Limited"), "atomberg technologies")
        self.assertEqual(job.company_key("SFC Environmental Technologies Ltd."), "sfc environmental technologies")
        self.assertEqual(job.company_key("Tempsens Instruments (India) Limited"), "tempsens instruments")
        self.assertEqual(job.company_key("Oravel Stays Pvt. Ltd"), job.company_key("ORAVEL STAYS LIMITED"))
        self.assertEqual(job.company_key(None), "")

    def test_company_name_drops_filing_type_and_html(self):
        self.assertEqual(job.company_name("Atomberg Technologies Limited � RHP <br><a href='x'>y</a>"), "Atomberg Technologies Limited")
        self.assertEqual(job.company_name("SFC Environmental Technologies Ltd.- RHP"), "SFC Environmental Technologies Ltd")
        self.assertEqual(job.company_name("Swaraj Green Power and Fuel Limited - UDRHP-1"), "Swaraj Green Power and Fuel Limited")
        self.assertEqual(job.company_name("Meganet Technologies Global Limited � DRHP "), "Meganet Technologies Global Limited")


class ListingTests(unittest.TestCase):
    def test_listing_skips_addenda_corrigenda_and_foreign_links(self):
        rows = job.parse_listing(RHP_PAGE)
        self.assertEqual([r["name"] for r in rows], ["Atomberg Technologies Limited", "SFC Environmental Technologies Ltd"])
        self.assertEqual(rows[0]["filed"], "2026-12-07")

    def test_detail_page_gives_the_abridged_pdf_quoted(self):
        self.assertEqual(job.parse_detail(DETAIL), "https://www.sebi.gov.in/sebi_data/commondocs/dec-2026/Atomberg%20Technologies%20Limited-p_p.pdf")
        self.assertEqual(job.parse_detail("<a href='https://www.sebi.gov.in/sebi_data/attachdocs/dec-2026/1.pdf'>full</a>"), None)
        self.assertEqual(job.parse_detail(""), None)
        self.assertEqual(job.parse_detail("<a href='https://www.sebi.gov.in/sebi_data/commondocs/x/Y.PDF'>x</a>"), "https://www.sebi.gov.in/sebi_data/commondocs/x/Y.PDF")


class RunTests(unittest.TestCase):
    def test_new_filings_are_read_and_parsed_newest_first(self):
        filings, summary = Fakes().run()
        self.assertEqual([f["name"] for f in filings][:2], ["Atomberg Technologies Limited", "Meganet Technologies Global Limited"])
        first = filings[0]
        self.assertEqual((first["status"], first["kind"], first["latest_fy"], first["key"]), ("parsed", "rhp", "2026", "atomberg technologies"))
        self.assertAlmostEqual(first["fy"]["2026"]["revenue"], 10.0, 3)
        self.assertEqual(filings[1]["kind"], "draft")
        self.assertEqual((summary["listed"], summary["read"], summary["parsed"]), (4, 4, 4))
        self.assertNotIn("text", first)

    def test_max_new_limits_reads_and_the_rest_wait_for_the_next_run(self):
        fakes = Fakes()
        filings, summary = fakes.run(max_new=1)
        self.assertEqual(summary["read"], 1)
        self.assertEqual(sorted(f["status"] for f in filings), ["new", "new", "new", "parsed"])
        again, _ = fakes.run(stored=filings, max_new=10)
        self.assertEqual({f["status"] for f in again}, {"parsed"})

    def test_parsed_filings_are_not_fetched_again(self):
        fakes = Fakes()
        filings, _ = fakes.run()
        before = len(fakes.asked)
        fakes.run(stored=filings)
        self.assertEqual(len(fakes.asked) - before, 2)           # only the two listing pages

    def test_filing_without_summary_is_retried_then_given_up(self):
        fakes = Fakes(pages={"https://www.sebi.gov.in/filings/public-issues/oct-2026/sfc-rhp_2.html": "<p>no pdf yet</p>"})
        filings = []
        for _ in range(job.MAX_ATTEMPTS + 2):
            filings, _ = fakes.run(stored=filings)
        sfc = next(f for f in filings if f["name"].startswith("SFC"))
        self.assertEqual((sfc["status"], sfc["attempts"]), ("no_summary", job.MAX_ATTEMPTS))

    def test_download_error_is_recorded_and_retried(self):
        page = "https://www.sebi.gov.in/filings/public-issues/dec-2026/atomberg-technologies-limited-rhp_91873.html"
        pdf = "https://www.sebi.gov.in/sebi_data/commondocs/dec-2026/Atomberg-p_p.pdf"
        fakes = Fakes(pages={page: DETAIL.replace("Atomberg Technologies Limited-p_p", "Atomberg-p_p")}, pdfs={pdf: fetch.FetchError("too big")})
        filings, summary = fakes.run()
        atomberg = next(f for f in filings if f["name"].startswith("Atomberg"))
        self.assertEqual((atomberg["status"], atomberg["error"]), ("error", "too big"))
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["parsed"], 3)
        fixed, _ = Fakes().run(stored=filings)
        self.assertEqual(next(f for f in fixed if f["name"].startswith("Atomberg"))["status"], "parsed")

    def test_unreadable_document_is_kept_without_figures(self):
        fakes = Fakes(texts={b"%PDF fake": "just prose, no tables"})
        filings, summary = fakes.run()
        self.assertEqual({f["status"] for f in filings}, {"unreadable"})
        self.assertEqual(filings[0]["fy"], {})
        self.assertEqual(summary["failed"], 4)

    def test_listing_failure_keeps_stored_filings(self):
        stored, _ = Fakes().run()
        broken = Fakes(pages={job.LISTINGS[0][1]: fetch.FetchError("blocked"), job.LISTINGS[1][1]: fetch.FetchError("blocked")})
        filings, summary = broken.run(stored=stored)
        self.assertEqual(len(filings), len(stored))
        self.assertEqual(len(summary["errors"]), 2)

    def test_new_parser_version_rereads_stored_filings(self):
        stored, _ = Fakes().run()
        for f in stored:
            f["parser"] = job.PARSER - 1
        filings, summary = Fakes().run(stored=stored)
        self.assertEqual(summary["read"], 4)
        self.assertEqual({f["parser"] for f in filings}, {job.PARSER})

    def test_old_filings_outside_the_lookback_are_not_started(self):
        page = RHP_PAGE.replace("Oct 22, 2026", "Jan 02, 2026")
        filings, _ = Fakes(pages={job.LISTINGS[0][1]: page}).run()
        sfc = next(f for f in filings if f["name"].startswith("SFC"))
        self.assertEqual(sfc["status"], "new")

    def test_missing_pypdf_stops_the_run_loudly(self):
        def no_pypdf(data):
            raise ImportError("No module named 'pypdf'")
        with self.assertRaises(ImportError):
            job.run(NOW, [], Fakes().text, Fakes().pdf, no_pypdf, sleep=lambda s: None, log=lambda *a: None)


if __name__ == "__main__":
    unittest.main()
