"""
test_bundle_utils.py — Unit tests for consolidated renewal print bundle generation
"""

import unittest
import os
import io
import tempfile
import pypdf
from datetime import datetime
from bundle_utils import (
    clean_str,
    parse_expiry_date,
    resolve_pdf_path,
    get_bundle_filename,
    generate_print_bundle,
    BASE_DIR,
)


class TestBundleUtils(unittest.TestCase):

    def test_clean_str(self):
        self.assertEqual(clean_str('="1234567890123456"'), "1234567890123456")
        self.assertEqual(clean_str("='9876543210'"), "9876543210")
        self.assertEqual(clean_str('"John Doe"'), "John Doe")
        self.assertEqual(clean_str("'Sample'"), "Sample")
        self.assertEqual(clean_str("  Regular text  "), "Regular text")
        self.assertEqual(clean_str(None), "")

    def test_parse_expiry_date(self):
        self.assertEqual(parse_expiry_date("17-10-2026"), datetime(2026, 10, 17))
        self.assertEqual(parse_expiry_date("05/11/2026"), datetime(2026, 11, 5))
        self.assertEqual(parse_expiry_date("2026-12-01"), datetime(2026, 12, 1))
        self.assertEqual(parse_expiry_date("17-Oct-2026"), datetime(2026, 10, 17))
        self.assertEqual(parse_expiry_date("invalid-date"), datetime.max)
        self.assertEqual(parse_expiry_date(""), datetime.max)

    def test_get_bundle_filename(self):
        rows = [
            {"expiry_date": "17-10-2026"},
            {"expiry_date": "18-10-2026"},
            {"expiry_date": "20-10-2026"},
        ]
        self.assertEqual(get_bundle_filename(rows), "Print_All_Notices_October_2026.pdf")

    def test_generate_print_bundle_with_dummy_pdfs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            # Create 3 dummy PDFs with 3 pages each
            # Customer A (expiry 25-10-2026)
            # Customer B (expiry 10-10-2026)
            # Customer C (expiry 15-10-2026)
            # Expected order in bundle: B (10th), C (15th), A (25th)
            pdf_paths = {}
            for name, pno, pages in [("A", "111111", 3), ("B", "222222", 2), ("C", "333333", 4)]:
                w = pypdf.PdfWriter()
                for i in range(pages):
                    page = w.add_blank_page(width=595, height=842)
                p = os.path.join(temp_dir, f"{name}_{pno}.pdf")
                with open(p, "wb") as f:
                    w.write(f)
                pdf_paths[name] = p

            rows = [
                {"name": "Customer A", "expiry_date": "25-10-2026", "policy_no": "111111", "pdf_path": pdf_paths["A"]},
                {"name": "Customer B", "expiry_date": "10-10-2026", "policy_no": "222222", "pdf_path": pdf_paths["B"]},
                {"name": "Customer C", "expiry_date": "15-10-2026", "policy_no": "333333", "pdf_path": pdf_paths["C"]},
            ]

            out_pdf = os.path.join(temp_dir, "Combined_Bundle.pdf")
            pdf_bytes, count, included = generate_print_bundle(rows=rows, output_path=out_pdf, base_dir=temp_dir)

            self.assertEqual(count, 3)
            self.assertEqual(len(included), 3)
            # Strictly sorted by date: B (10th) -> C (15th) -> A (25th)
            self.assertEqual([r["name"] for r in included], ["Customer B", "Customer C", "Customer A"])
            self.assertTrue(os.path.isfile(out_pdf))
            self.assertEqual(len(pdf_bytes), os.path.getsize(out_pdf))

            # Verify the output PDF has exactly 3 pages (Page 1 of each customer)
            reader = pypdf.PdfReader(out_pdf)
            self.assertEqual(len(reader.pages), 3)

    def test_generate_print_bundle_real_workspace_data(self):
        # Test on the workspace's actual renewals.csv and downloads/
        csv_file = os.path.join(BASE_DIR, "renewals.csv")
        if os.path.isfile(csv_file):
            pdf_bytes, count, included = generate_print_bundle(csv_path=csv_file)
            self.assertGreater(count, 0)
            self.assertEqual(count, len(included))
            self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
            # Verify chronological ordering of included rows
            for i in range(len(included) - 1):
                d1 = parse_expiry_date(included[i]["expiry_date"])
                d2 = parse_expiry_date(included[i + 1]["expiry_date"])
                self.assertLessEqual(d1, d2)

    def test_stamp_mobile_masked_and_email_only_without_mutating_source(self):
        def make_pdf_with_text(path: str, text: str) -> bytes:
            w = pypdf.PdfWriter()
            page = w.add_blank_page(width=595, height=842)
            font_dict = pypdf.generic.DictionaryObject({
                pypdf.generic.NameObject("/Type"): pypdf.generic.NameObject("/Font"),
                pypdf.generic.NameObject("/Subtype"): pypdf.generic.NameObject("/Type1"),
                pypdf.generic.NameObject("/BaseFont"): pypdf.generic.NameObject("/Helvetica"),
            })
            page[pypdf.generic.NameObject("/Resources")] = pypdf.generic.DictionaryObject({
                pypdf.generic.NameObject("/Font"): pypdf.generic.DictionaryObject({
                    pypdf.generic.NameObject("/F1"): font_dict,
                })
            })
            stream = pypdf.generic.StreamObject()
            stream.set_data(f"BT /F1 6.00 Tf 1 0 0 1 61.00 688.30 Tm ({text}) Tj ET".encode("latin-1"))
            page[pypdf.generic.NameObject("/Contents")] = stream
            with open(path, "wb") as f:
                w.write(f)
            with open(path, "rb") as f:
                return f.read()

        with tempfile.TemporaryDirectory() as temp_dir:
            p1 = os.path.join(temp_dir, "masked.pdf")
            p2 = os.path.join(temp_dir, "email_only.pdf")
            p3 = os.path.join(temp_dir, "no_mobile.pdf")
            orig1 = make_pdf_with_text(p1, "98XXXXXX10 nyXXXXX@example.com")
            orig2 = make_pdf_with_text(p2, "  nyXXXXXXXXXXX@example.com")
            orig3 = make_pdf_with_text(p3, "98XXXXXX10 nyXXXXX@example.com")

            rows = [
                {"name": "Masked", "expiry_date": "10-12-2026", "policy_no": "111", "mobile": "9876543210", "pdf_path": p1},
                {"name": "EmailOnly", "expiry_date": "11-12-2026", "policy_no": "222", "mobile": "9876543210", "pdf_path": p2},
                {"name": "NoMobile", "expiry_date": "12-12-2026", "policy_no": "333", "mobile": "", "pdf_path": p3},
            ]

            out_pdf = os.path.join(temp_dir, "Stamped_Bundle.pdf")
            pdf_bytes, count, included = generate_print_bundle(rows=rows, output_path=out_pdf, base_dir=temp_dir)
            self.assertEqual(count, 3)
            self.assertEqual(len(included), 3)

            reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
            self.assertEqual(len(reader.pages), 3)

            text1 = reader.pages[0].extract_text()
            self.assertIn("9876543210", text1)
            self.assertIn("nyXXXXX@example.com", text1)

            text2 = reader.pages[1].extract_text()
            self.assertIn("Mob: 9876543210", text2)
            self.assertIn("nyXXXXXXXXXXX@example.com", text2)

            text3 = reader.pages[2].extract_text()
            self.assertIn("98XXXXXX10", text3)
            self.assertNotIn("9876543210", text3)

            # Original source PDFs on disk (used for WhatsApp) must remain byte-for-byte untouched
            with open(p1, "rb") as f:
                self.assertEqual(f.read(), orig1)
            with open(p2, "rb") as f:
                self.assertEqual(f.read(), orig2)
            with open(p3, "rb") as f:
                self.assertEqual(f.read(), orig3)


if __name__ == "__main__":
    unittest.main()
