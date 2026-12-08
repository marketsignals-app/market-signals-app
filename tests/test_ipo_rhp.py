import unittest

from engine import ipo_rhp

MILLION = """
(₹ in million, unless otherwise stated)
Particulars Six months ended
September 30, 2026*
Fiscal 2026 Fiscal 2025 Fiscal 2024
Equity Share capital 95.40 95.40 95.40 9.54
Net Worth (1) 1,622.62 1,198.54 813.29 507.66
Revenue (2)  12,250.51 4,471.20 3,683.05 3,117.80
Revenue Growth (2) (%) N.A. 21.40% 18.13% 17.54%
Revenue from operations 12,250.51 4,471.20 3,683.05 3,117.80
EBITDA (3) 615.48 524.75 398.52 345.78
PAT (4) 425.74 379.43 302.16 252.86
Total borrowings(8) 652.85  47.02 13.49 61.45
"""

LAKH_THREE_COLUMNS = """
(₹ in lakhs unless otherwise stated)
Key Performance Indicators
Fiscal
2026 2025 2024^
Revenue from Operations (1) 1,39,662.61 1,31,331.37 1,02,057.47
EBITDA (5) 7,563.77 5,864.26 7,157.58
EBITDA Margin (%) (6) 5.42% 4.47% 7.01%
PAT (9) 4,546.65 4,166.64 5,013.04
"""

WRAPPED_LABELS = """
(in ₹ million, unless otherwise indicated)
Particulars As at and for the three months periods ended   As at and for the Financial Years ended
June 30, 2026 June 30, 2025 March 31, 2026 March 31, 2025 March 31, 2024
Equity Share
capital 576.13 576.13 576.13 576.13 576.13
Revenue from
operations 30,137.26 25,471.67 87,087.90 89,064.95 79,424.91
Restated
profit for the
period/year
1,582.31 1,646.33 5,345.07 4,379.43 3,210.25
"""

BARE_YEAR_HEADER_LOSS = """
(in ₹ million, unless otherwise stated)
Metric As at and for the Fiscal/ period
June 30, 2026 2026 2025 2024
Revenue from operations (9) 2,333.48 9,681.22 7,163.48 5,477.69
PAT (Profit After Tax) (12) 29.70 431.58 (62.71) (1,140.74)
"""

FINANCIAL_YEAR_HEADER = """
Particulars As at and for the three months ended June 30, 2026 June 30, 2025# As at and for the
Financial
Year ended
2026
As at and for
the Financial
Year 2025
As at and for
the Financial
Year  2024
Net worth(1) ₹ in million 26,933.99 29,815.03 28,062.02 31,791.31 43,374.10
Revenue from
operations (7)
₹ in million 24,079.65 21,929.36 44,007.33 37,637.30 22,961.88
Restated (loss) after
tax
₹ in million (1,699.14) (2,248.12) (3,919.42) (12,252.50) (11,409.73)
"""

UNIT_IN_LABEL = """
Particulars
Three months ended June 30, 2026 Fiscal 2026 Fiscal 2025 Fiscal 2024
EBITDA (in ₹ lakhs)*(1)  13,192.06   32,107.46   16,276.53   7,142.29
Revenue from operations(1) (in ₹ lakh) 98,484.76 3,26,846.83 2,19,373.34 1,24,040.71
"""


def table(revenue, pat="9.00 8.00 7.00", unit="(in ₹ million)"):
    return (f"{unit}\nParticulars\nFiscal 2026 Fiscal 2025 Fiscal 2024\n"
            f"Revenue from operations {revenue}\nPAT {pat}\n")


class CellTests(unittest.TestCase):
    def test_values_and_marks(self):
        self.assertEqual(ipo_rhp._value("(0.31)%"), -0.31)
        self.assertEqual(ipo_rhp._value("(1,140.74)"), -1140.74)
        self.assertEqual(ipo_rhp._value("3.48*"), 3.48)
        self.assertEqual(ipo_rhp._value("12.5%"), 12.5)
        self.assertIsNone(ipo_rhp._value("NA6"))
        self.assertIsNone(ipo_rhp._value("N.A."))
        self.assertIsNone(ipo_rhp._value("-"))


class ParseTests(unittest.TestCase):
    def test_million_with_stub_footnote_and_na_rows(self):
        r = ipo_rhp.parse(MILLION)
        fy = r["fy"]["2026"]
        self.assertTrue(r["ok"])
        self.assertEqual(r["latest_fy"], "2026")
        self.assertAlmostEqual(fy["revenue"], 447.12, 3)
        self.assertAlmostEqual(fy["ebitda"], 52.475, 3)
        self.assertAlmostEqual(fy["pat"], 37.943, 3)
        self.assertAlmostEqual(fy["networth"], 119.854, 3)
        self.assertAlmostEqual(fy["borrowings"], 4.702, 3)
        self.assertAlmostEqual(r["fy"]["2024"]["revenue"], 311.78, 3)
        self.assertAlmostEqual(r["stub"]["2026-09"]["revenue"], 1225.051, 3)
        self.assertEqual(r["derived"]["revenue_growth_pct"], 21.4)

    def test_lakh_with_indian_grouping_and_three_columns(self):
        r = ipo_rhp.parse(LAKH_THREE_COLUMNS)
        fy = r["fy"]["2026"]
        self.assertAlmostEqual(fy["revenue"], 1396.6261, 3)
        self.assertAlmostEqual(fy["ebitda"], 75.6377, 3)
        self.assertAlmostEqual(fy["pat"], 45.4665, 3)
        self.assertEqual(sorted(r["fy"]), ["2024", "2025", "2026"])
        self.assertEqual(r["derived"]["profit_margin_pct"], 3.3)
        self.assertNotIn("ebitda_margin", fy)

    def test_labels_wrapped_over_lines_and_prior_year_stub(self):
        r = ipo_rhp.parse(WRAPPED_LABELS)
        self.assertAlmostEqual(r["fy"]["2026"]["revenue"], 8708.79, 2)
        self.assertAlmostEqual(r["fy"]["2026"]["pat"], 534.507, 3)
        self.assertAlmostEqual(r["stub"]["2026-06"]["revenue"], 3013.726, 3)
        self.assertAlmostEqual(r["stub"]["2025-06"]["revenue"], 2547.167, 3)

    def test_bare_year_header_footnote_cell_and_losses(self):
        r = ipo_rhp.parse(BARE_YEAR_HEADER_LOSS)
        self.assertAlmostEqual(r["fy"]["2025"]["pat"], -6.271, 3)
        self.assertAlmostEqual(r["fy"]["2024"]["pat"], -114.074, 3)
        self.assertAlmostEqual(r["fy"]["2026"]["revenue"], 968.122, 3)
        self.assertAlmostEqual(r["stub"]["2026-06"]["pat"], 2.97, 3)
        self.assertNotIn("profit_growth_pct", r["derived"])

    def test_financial_year_header_without_a_date_and_unit_after_wrapped_label(self):
        r = ipo_rhp.parse(FINANCIAL_YEAR_HEADER)
        self.assertAlmostEqual(r["fy"]["2026"]["revenue"], 4400.733, 3)
        self.assertAlmostEqual(r["fy"]["2026"]["pat"], -391.942, 3)
        self.assertAlmostEqual(r["fy"]["2024"]["revenue"], 2296.188, 3)
        self.assertAlmostEqual(r["stub"]["2026-06"]["revenue"], 2407.965, 3)
        self.assertTrue(r["ok"])

    def test_unit_written_inside_the_row_label(self):
        r = ipo_rhp.parse(UNIT_IN_LABEL)
        self.assertAlmostEqual(r["fy"]["2026"]["ebitda"], 321.0746, 3)
        self.assertAlmostEqual(r["fy"]["2026"]["revenue"], 3268.4683, 3)

    def test_plain_revenue_only_used_when_revenue_from_operations_is_missing(self):
        text = "(in ₹ million)\nParticulars\nFiscal 2026 Fiscal 2025 Fiscal 2024\nRevenue 100.00 90.00 80.00\nPAT 9.00 8.00 7.00\n"
        self.assertAlmostEqual(ipo_rhp.parse(text)["fy"]["2026"]["revenue"], 10.0, 3)
        both = text + "Revenue from operations 120.00 90.00 80.00\n"
        self.assertAlmostEqual(ipo_rhp.parse(both)["fy"]["2026"]["revenue"], 12.0, 3)

    def test_adjusted_and_operating_ebitda_are_not_taken_as_ebitda(self):
        text = table("100.00 90.00 80.00") + "Adjusted EBITDA 30.00 20.00 10.00\nOperating EBITDA 31.00 21.00 11.00\n"
        self.assertNotIn("ebitda", ipo_rhp.parse(text)["fy"]["2026"])

    def test_copies_that_disagree_are_dropped_not_averaged(self):
        text = table("100.00 90.00 80.00") + "\n" + table("105.00 90.00 80.00")
        r = ipo_rhp.parse(text)
        self.assertNotIn("revenue", r["fy"]["2026"])
        self.assertAlmostEqual(r["fy"]["2025"]["revenue"], 9.0, 3)
        self.assertFalse(r["ok"])
        self.assertIn("revenue FY2026: copies disagree", r["issues"])

    def test_copies_that_agree_are_kept(self):
        text = table("100.00 90.00 80.00") + "\n" + table("100.00 90.00 80.00")
        self.assertAlmostEqual(ipo_rhp.parse(text)["fy"]["2026"]["revenue"], 10.0, 3)

    def test_profit_larger_than_revenue_is_dropped(self):
        r = ipo_rhp.parse(table("100.00 90.00 80.00", pat="500.00 9.00 8.00"))
        self.assertNotIn("pat", r["fy"]["2026"])
        self.assertFalse(r["ok"])
        self.assertIn("FY2026: profit outside revenue", r["issues"])

    def test_non_positive_revenue_is_dropped(self):
        r = ipo_rhp.parse(table("0.00 90.00 80.00"))
        self.assertNotIn("revenue", r["fy"]["2026"])

    def test_no_unit_means_no_money_figures(self):
        text = "Particulars\nFiscal 2026 Fiscal 2025 Fiscal 2024\nRevenue from operations 100.00 90.00 80.00\n"
        r = ipo_rhp.parse(text)
        self.assertEqual(r["fy"], {})
        self.assertIn("revenue: unit not found", r["issues"])

    def test_row_without_matching_header_is_dropped(self):
        text = "(in ₹ million)\nRevenue from operations 100.00 90.00 80.00\n"
        r = ipo_rhp.parse(text)
        self.assertFalse(r["ok"])
        self.assertIn("revenue: columns not matched to the header", r["issues"])

    def test_header_with_repeated_period_is_rejected(self):
        text = ("(in ₹ million)\nParticulars\nMarch 31, 2026 March 31, 2026 March 31, 2025\n"
                "Revenue from operations 100.00 90.00 80.00\n")
        self.assertFalse(ipo_rhp.parse(text)["ok"])

    def test_two_column_tables_are_ignored(self):
        text = ("(in ₹ million)\nParticulars\nFiscal 2026 Fiscal 2025\n"
                "Revenue from operations 100.00 90.00\nPAT 9.00 8.00\n")
        self.assertEqual(ipo_rhp.parse(text)["fy"], {})

    def test_pro_forma_tables_are_ignored(self):
        text = "Financial KPIs based on Unaudited Pro Forma Consolidated Financial Information\n" + table("100.00 90.00 80.00")
        self.assertEqual(ipo_rhp.parse(text)["fy"], {})

    def test_ratios_are_kept_as_printed(self):
        text = MILLION + "Basic EPS (₹) 2.27 5.99 4.69 1.67\nRoNW(3) (%) 9.73% 28.45% 31.11% NA6\n"
        r = ipo_rhp.parse(text)
        self.assertEqual(r["fy"]["2026"]["eps"], 5.99)
        self.assertEqual(r["fy"]["2026"]["ronw"], 28.45)
        self.assertNotIn("ronw", r["fy"]["2024"])

    def test_empty_and_prose_text(self):
        for text in ("", "This is only a paragraph about our business and 2026 plans."):
            r = ipo_rhp.parse(text)
            self.assertFalse(r["ok"])
            self.assertEqual(r["fy"], {})
            self.assertIsNone(r["latest_fy"])


if __name__ == "__main__":
    unittest.main()
