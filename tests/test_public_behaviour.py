import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

import wm_core
from pdf_watermark_cleaner import run_cli


class PublicBehaviourTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def save_page(self, filename, width=595, height=842, with_body=True):
        path = self.root / filename
        doc = pymupdf.open()
        page = doc.new_page(width=width, height=height)
        if with_body:
            page.insert_text((48, 72), "Body text stays in the output.", fontsize=11)
        doc.save(path)
        doc.close()
        return path

    def targets_for(self, path):
        reports = wm_core.analyze_document(path)
        return [
            (candidate.page_number, start, end)
            for report in reports
            for candidate in report.candidates
            for start, end in candidate.all_blocks()
        ]

    def test_transparent_text_watermark_is_detected_and_removed(self):
        source = self.save_page("transparent.pdf")
        doc = pymupdf.open(source)
        doc[0].insert_text(
            (70, 350), "CONFIDENTIAL", fontsize=52,
            color=(0.72, 0.72, 0.85), fill_opacity=0.35,
        )
        doc.save(source.with_name("transparent-source.pdf"))
        doc.close()
        source = source.with_name("transparent-source.pdf")

        report = wm_core.analyze_document(source)[0]
        self.assertEqual(len(report.candidates), 1)
        self.assertAlmostEqual(report.candidates[0].opacity, 0.35, places=2)

        output = self.root / "transparent-clean.pdf"
        removed, _ = wm_core.remove_watermarks(source, output, self.targets_for(source))
        self.assertEqual(removed, 1)
        result = pymupdf.open(output)
        text = result[0].get_text()
        self.assertIn("Body text stays in the output.", text)
        self.assertNotIn("CONFIDENTIAL", text)
        result.close()

    def test_tiled_text_is_one_candidate_and_all_tiles_are_removed(self):
        source = self.save_page("tiles.pdf")
        doc = pymupdf.open(source)
        for y in (180, 310, 440, 570):
            doc[0].insert_text((36, y), "INTERNAL ONLY", fontsize=26,
                               color=(0.6, 0.6, 0.6))
        tiled = self.root / "tiles-source.pdf"
        doc.save(tiled)
        doc.close()

        candidates = wm_core.analyze_document(tiled)[0].candidates
        self.assertEqual(len(candidates), 1)
        self.assertEqual(len(candidates[0].all_blocks()), 4)

        output = self.root / "tiles-clean.pdf"
        removed, _ = wm_core.remove_watermarks(tiled, output, self.targets_for(tiled))
        self.assertEqual(removed, 4)
        result = pymupdf.open(output)
        text = result[0].get_text()
        self.assertIn("Body text stays in the output.", text)
        self.assertNotIn("INTERNAL ONLY", text)
        result.close()

    def test_freetext_annotation_is_removed(self):
        source = self.save_page("annotation-base.pdf")
        doc = pymupdf.open(source)
        annot = doc[0].add_freetext_annot(
            pymupdf.Rect(100, 300, 480, 520), "DRAFT",
            fontsize=42, text_color=(0.8, 0.8, 0.8),
        )
        annot.set_opacity(0.5)
        annot.update()
        annotated = self.root / "annotation-source.pdf"
        doc.save(annotated)
        doc.close()

        candidates = wm_core.analyze_document(annotated)[0].candidates
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].font, "annotation")

        output = self.root / "annotation-clean.pdf"
        removed, _ = wm_core.remove_watermarks(annotated, output, self.targets_for(annotated))
        self.assertEqual(removed, 1)
        result = pymupdf.open(output)
        self.assertEqual(list(result[0].annots() or []), [])
        self.assertIn("Body text stays in the output.", result[0].get_text())
        result.close()

    def test_selected_annotation_does_not_remove_other_annotations(self):
        source = self.save_page("two-annotations-base.pdf")
        doc = pymupdf.open(source)
        for rect, label in (
            (pymupdf.Rect(80, 250, 260, 420), "DRAFT"),
            (pymupdf.Rect(300, 250, 500, 420), "REVIEW"),
        ):
            annot = doc[0].add_freetext_annot(
                rect, label, fontsize=42, text_color=(0.8, 0.8, 0.8)
            )
            annot.set_opacity(0.5)
            annot.update()
        annotated = self.root / "two-annotations.pdf"
        doc.save(annotated)
        doc.close()

        candidates = wm_core.analyze_document(annotated)[0].candidates
        self.assertEqual(len(candidates), 2)
        selected = next(candidate for candidate in candidates if candidate.text == "DRAFT")
        targets = [(selected.page_number, start, end)
                   for start, end in selected.all_blocks()]
        output = self.root / "one-annotation-removed.pdf"
        removed, _ = wm_core.remove_watermarks(annotated, output, targets)

        self.assertEqual(removed, 1)
        result = pymupdf.open(output)
        remaining = list(result[0].annots() or [])
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0].info.get("content"), "REVIEW")
        result.close()

    def test_unique_overlay_image_on_text_page_is_removed(self):
        source = self.save_page("image-base.pdf", width=1200, height=800)
        doc = pymupdf.open(source)
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 240, 120), False)
        pix.clear_with(220)
        doc[0].insert_image(pymupdf.Rect(100, 300, 400, 450), pixmap=pix)
        image_source = self.root / "image-source.pdf"
        doc.save(image_source)
        doc.close()

        candidates = wm_core.analyze_document(image_source)[0].candidates
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].font, "image")

        output = self.root / "image-clean.pdf"
        removed, _ = wm_core.remove_watermarks(image_source, output, self.targets_for(image_source))
        self.assertEqual(removed, 1)
        before = pymupdf.open(image_source)
        after = pymupdf.open(output)
        self.assertIn("Body text stays in the output.", after[0].get_text())
        self.assertNotEqual(before[0].get_pixmap().samples, after[0].get_pixmap().samples)
        before.close()
        after.close()

    def test_full_page_scan_image_is_not_treated_as_watermark(self):
        source = self.save_page("scan-base.pdf", width=595, height=842, with_body=False)
        doc = pymupdf.open(source)
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 600, 850), False)
        pix.clear_with(245)
        doc[0].insert_image(doc[0].rect, pixmap=pix)
        scanned = self.root / "scan.pdf"
        doc.save(scanned)
        doc.close()

        self.assertEqual(wm_core.analyze_document(scanned)[0].candidates, [])

    def test_cli_copies_no_watermark_input_and_returns_success(self):
        source = self.save_page("plain.pdf")
        output = self.root / "plain-copy.pdf"
        report = self.root / "report.txt"

        code = run_cli([
            "--cli", str(source), "-o", str(output), "--report", str(report)
        ])

        self.assertEqual(code, 0)
        self.assertTrue(output.is_file())
        self.assertIn("未检测到水印", report.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
