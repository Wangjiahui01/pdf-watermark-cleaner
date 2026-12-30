import io
import sys
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

import wm_core
from pdf_watermark_cleaner import (
    _shorten_name,
    collect_pdf_paths,
    parse_drop_data,
    run_cli,
)


class ExtendedWatermarkTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def body_page(self, filename, text="Body text stays in the output."):
        path = self.root / filename
        doc = pymupdf.open()
        page = doc.new_page(width=595, height=842)
        page.insert_text((48, 72), text, fontsize=11)
        return path, doc, page

    def targets_for(self, path):
        reports = wm_core.analyze_document(path)
        return [
            target
            for report in reports
            for candidate in report.candidates
            for target in candidate.targets()
        ]

    @staticmethod
    def pixels(path):
        doc = pymupdf.open(path)
        try:
            return doc[0].get_pixmap(dpi=60).samples
        finally:
            doc.close()

    def test_dark_opaque_diagonal_text_is_removed(self):
        path, doc, page = self.body_page("diagonal.pdf")
        page.insert_text(
            (240, 520), "DARK DIAGONAL", fontsize=48, color=(0.2, 0.2, 0.2),
            morph=(pymupdf.Point(240, 520), pymupdf.Matrix(45)),
        )
        doc.save(path)
        doc.close()

        candidates = wm_core.analyze_document(path)[0].candidates
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].kind, "text")
        self.assertAlmostEqual(abs(candidates[0].rotation), 45.0, delta=1.0)
        self.assertTrue(any("倾斜" in reason for reason in candidates[0].reasons))

        output = self.root / "diagonal-clean.pdf"
        removed, _ = wm_core.remove_watermarks(path, output, self.targets_for(path))
        self.assertEqual(removed, 1)
        with pymupdf.open(output) as result:
            text = result[0].get_text()
            self.assertIn("Body text stays in the output.", text)
            self.assertNotIn("DARK DIAGONAL", text)

    def test_dark_tiled_keyword_text_is_removed(self):
        path, doc, page = self.body_page("dark-tiled.pdf")
        for x in (40, 250):
            for y in (200, 380, 560, 740):
                page.insert_text(
                    (x, y), "内部资料", fontsize=14, fontname="china-s",
                    color=(0.05, 0.05, 0.05),
                )
        doc.save(path)
        doc.close()

        candidates = wm_core.analyze_document(path)[0].candidates
        self.assertEqual(len(candidates), 1)
        self.assertEqual(len(candidates[0].all_blocks()), 8)
        self.assertTrue(any("平铺" in reason for reason in candidates[0].reasons))
        self.assertIn("水印关键词", candidates[0].reasons)

        output = self.root / "dark-tiled-clean.pdf"
        removed, _ = wm_core.remove_watermarks(path, output, self.targets_for(path))
        self.assertEqual(removed, 8)
        with pymupdf.open(output) as result:
            text = result[0].get_text()
            self.assertIn("Body text stays in the output.", text)
            self.assertNotIn("内部资料", text)

    def test_ocg_watermark_layer_is_removed(self):
        path, doc, page = self.body_page("ocg.pdf")
        layer = doc.add_ocg("Watermark", on=True)
        page.insert_text(
            (110, 430), "LAYER WATERMARK", fontsize=50,
            color=(0.75, 0.75, 0.75), oc=layer,
        )
        doc.save(path)
        doc.close()

        candidates = wm_core.analyze_document(path)[0].candidates
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].kind, "ocg")
        self.assertIn("Watermark", candidates[0].text)

        output = self.root / "ocg-clean.pdf"
        removed, _ = wm_core.remove_watermarks(path, output, self.targets_for(path))
        self.assertEqual(removed, 1)
        with pymupdf.open(output) as result:
            text = result[0].get_text()
            self.assertIn("Body text stays in the output.", text)
            self.assertNotIn("LAYER WATERMARK", text)

    def test_nested_form_xobject_watermark_is_removed(self):
        stamp_doc = pymupdf.open()
        stamp_page = stamp_doc.new_page(width=595, height=842)
        stamp_page.insert_text(
            (120, 420), "FORM WATERMARK", fontsize=46,
            color=(0.7, 0.7, 0.75), fill_opacity=0.4,
        )
        stamp_path = self.root / "stamp.pdf"
        stamp_doc.save(stamp_path)
        stamp_doc.close()

        path, doc, page = self.body_page("form.pdf")
        with pymupdf.open(stamp_path) as source:
            page.show_pdf_page(page.rect, source, 0, overlay=True)
        doc.save(path)
        doc.close()

        candidates = wm_core.analyze_document(path)[0].candidates
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].kind, "text")
        self.assertGreater(candidates[0].source_xref, 0)
        self.assertIn("FORM WATERMARK", candidates[0].text)
        targets = candidates[0].targets()
        self.assertTrue(all(target[0] < 0 for target in targets))

        output = self.root / "form-clean.pdf"
        removed, _ = wm_core.remove_watermarks(path, output, targets)
        self.assertGreaterEqual(removed, 1)
        with pymupdf.open(output) as result:
            text = result[0].get_text()
            self.assertIn("Body text stays in the output.", text)
            self.assertNotIn("FORM WATERMARK", text)

    def test_light_vector_path_watermark_is_removed(self):
        path, doc, page = self.body_page("vector.pdf")
        shape = page.new_shape()
        for i in range(6):
            shape.draw_circle(pymupdf.Point(170 + i * 50, 420), 18)
            shape.draw_bezier(
                pymupdf.Point(150 + i * 50, 400),
                pymupdf.Point(180 + i * 50, 390),
                pymupdf.Point(200 + i * 50, 440),
                pymupdf.Point(170 + i * 50, 460),
            )
        shape.finish(color=(0.78, 0.78, 0.78), fill=(0.85, 0.85, 0.85), width=1.2)
        shape.commit()
        doc.save(path)
        doc.close()

        candidates = wm_core.analyze_document(path)[0].candidates
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].kind, "vector")
        before_pixels = self.pixels(path)
        output = self.root / "vector-clean.pdf"
        removed, _ = wm_core.remove_watermarks(path, output, self.targets_for(path))
        self.assertEqual(removed, 1)
        with pymupdf.open(output) as result:
            self.assertIn("Body text stays in the output.", result[0].get_text())
        self.assertNotEqual(before_pixels, self.pixels(output))

    def test_semitransparent_shape_annotation_is_removed(self):
        path, doc, page = self.body_page("annot-shape.pdf")
        annot = page.add_rect_annot(pymupdf.Rect(100, 200, 450, 500))
        annot.set_opacity(0.35)
        annot.set_colors(stroke=(0.8, 0.2, 0.2))
        annot.update()
        doc.save(path)
        doc.close()

        candidates = wm_core.analyze_document(path)[0].candidates
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].kind, "annotation")
        output = self.root / "annot-shape-clean.pdf"
        removed, _ = wm_core.remove_watermarks(path, output, self.targets_for(path))
        self.assertEqual(removed, 1)
        with pymupdf.open(output) as result:
            self.assertEqual(list(result[0].annots() or []), [])
            self.assertIn("Body text stays in the output.", result[0].get_text())

    def test_transparent_image_among_multiple_images_is_removed(self):
        photo = Image.new("RGB", (120, 80), (30, 100, 180))
        photo_io = io.BytesIO()
        photo.save(photo_io, "PNG")
        logo = Image.new("RGBA", (400, 160), (0, 0, 0, 0))
        draw = ImageDraw.Draw(logo)
        draw.rectangle((10, 20, 390, 140), outline=(200, 30, 30, 150), width=8)
        logo_io = io.BytesIO()
        logo.save(logo_io, "PNG")

        path, doc, page = self.body_page("image-mixed.pdf")
        page.insert_image(pymupdf.Rect(60, 150, 300, 290), stream=photo_io.getvalue())
        page.insert_image(pymupdf.Rect(100, 350, 500, 510), stream=logo_io.getvalue())
        doc.save(path)
        doc.close()

        candidates = wm_core.analyze_document(path)[0].candidates
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].kind, "image")
        before_pixels = self.pixels(path)
        output = self.root / "image-mixed-clean.pdf"
        removed, _ = wm_core.remove_watermarks(path, output, self.targets_for(path))
        self.assertEqual(removed, 1)
        with pymupdf.open(output) as result:
            self.assertIn("Body text stays in the output.", result[0].get_text())
        self.assertNotEqual(before_pixels, self.pixels(output))

    def test_tiling_pattern_watermark_is_removed(self):
        doc = pymupdf.open()
        page = doc.new_page(width=595, height=842)
        page.insert_text((48, 72), "Body text stays for pattern case.", fontsize=11)
        kind, val = doc.xref_get_key(page.xref, "Resources")
        self.assertEqual(kind, "xref")
        res_xref = int(val.split()[0])
        pattern_xref = doc.get_new_xref()
        doc.update_object(
            pattern_xref,
            "<< /Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1 "
            "/BBox [0 0 200 120] /XStep 220 /YStep 140 /Matrix [1 0 0 1 0 0] "
            f"/Resources {res_xref} 0 R >>",
        )
        doc.update_stream(
            pattern_xref,
            b"q\nBT\n/helv 36 Tf 0.78 0.78 0.78 rg 1 0 0 1 10 30 Tm "
            b"[<57415445524d41524b>] TJ\nET\nQ\n",
        )
        doc.xref_set_key(res_xref, "Pattern", f"<< /P0 {pattern_xref} 0 R >>")
        content_xref = page.get_contents()[0]
        doc.update_stream(
            content_xref,
            page.read_contents() + b"\nq /Pattern cs /P0 scn 0 0 595 842 re f Q\n",
        )
        path = self.root / "pattern.pdf"
        doc.save(path)
        doc.close()

        candidates = wm_core.analyze_document(path)[0].candidates
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].kind, "text")
        self.assertEqual(candidates[0].source_xref, pattern_xref)
        self.assertIn("平铺图案", candidates[0].reasons)
        before_pixels = self.pixels(path)
        output = self.root / "pattern-clean.pdf"
        removed, _ = wm_core.remove_watermarks(path, output, self.targets_for(path))
        self.assertEqual(removed, 1)
        with pymupdf.open(output) as result:
            self.assertNotIn("WATERMARK", result[0].get_text())
            self.assertIn("Body text stays for pattern case.", result[0].get_text())
        self.assertNotEqual(before_pixels, self.pixels(output))

    def test_scan_page_note_explains_rasterized_limit(self):
        doc = pymupdf.open()
        page = doc.new_page(width=595, height=842)
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 420), False)
        pix.clear_with(240)
        page.insert_image(page.rect, pixmap=pix)
        path = self.root / "scan.pdf"
        doc.save(path)
        doc.close()

        report = wm_core.analyze_document(path)[0]
        self.assertEqual(report.candidates, [])
        self.assertIn("扫描", report.note)

    def test_cli_removes_diagonal_watermark(self):
        path, doc, page = self.body_page("cli-diagonal.pdf")
        page.insert_text(
            (240, 520), "DARK DIAGONAL", fontsize=48, color=(0.2, 0.2, 0.2),
            morph=(pymupdf.Point(240, 520), pymupdf.Matrix(45)),
        )
        doc.save(path)
        doc.close()

        output = self.root / "cli-diagonal-clean.pdf"
        report = self.root / "cli-report.txt"
        code = run_cli(["--cli", str(path), "-o", str(output), "--report", str(report)])
        self.assertEqual(code, 0)
        self.assertTrue(output.is_file())
        with pymupdf.open(output) as result:
            self.assertNotIn("DARK DIAGONAL", result[0].get_text())
            self.assertIn("Body text stays in the output.", result[0].get_text())

    def test_show_matrix_reset_before_et_keeps_diagonal_rotation_and_bbox(self):
        """水印块在 ET 前用单位矩阵重置 Tm 时，应按绘制瞬间矩阵计算角度和位置。"""
        path, doc, page = self.body_page("matrix-reset-base.pdf")
        doc.save(path)
        doc.close()

        doc = pymupdf.open(path)
        page = doc[0]
        raw = (
            b"\nq\nBT\n/helv 40 Tf\n0.90 0.90 0.90 rg\n"
            b"0.70711 0.70711 -0.70711 0.70711 120 320 Tm\n(WATER)Tj\n"
            b"1 0 0 1 0 0 Tm\n"
            b"0.70711 0.70711 -0.70711 0.70711 215 415 Tm\n(MARK)Tj\n"
            b"1 0 0 1 0 0 Tm\nET\nQ\n"
        )
        xref = page.get_contents()[0]
        doc.update_stream(xref, page.read_contents() + raw)
        modified = self.root / "matrix-reset.pdf"
        doc.save(modified)
        doc.close()

        candidates = wm_core.analyze_document(modified)[0].candidates
        self.assertGreaterEqual(len(candidates), 1)
        candidate = next(c for c in candidates if c.size >= 30)
        self.assertAlmostEqual(abs(candidate.rotation), 45.0, delta=1.5)
        self.assertIsNotNone(candidate.bbox)
        width = candidate.bbox[2] - candidate.bbox[0]
        height = candidate.bbox[3] - candidate.bbox[1]
        self.assertGreater(width, 120)
        self.assertGreater(height, 120)

        output = self.root / "matrix-reset-clean.pdf"
        removed, _ = wm_core.remove_watermarks(modified, output, self.targets_for(modified))
        self.assertGreaterEqual(removed, 1)
        with pymupdf.open(output) as result:
            text = result[0].get_text()
            self.assertIn("Body text stays in the output.", text)
            self.assertNotIn("WATER", text)
            self.assertNotIn("MARK", text)

    def test_font_decoder_handles_ucs2_and_tounicode(self):
        sample = "上海机动车检测认证技术研究中心有限公司YUfeng"
        decoder = wm_core._FontDecoder("ucs2")
        self.assertEqual(decoder.decode(sample.encode("utf-16-be")), sample)

        cmap = b"""
        /CIDInit /ProcSet findresource begin
        1 begincodespacerange
        <0000> <FFFF>
        endcodespacerange
        2 beginbfchar
        <0003> <4E0A>
        <0004> <6D77>
        endbfchar
        1 beginbfrange
        <0010> <0012> <673A>
        endbfrange
        end
        """
        mapping = wm_core._parse_tounicode_cmap(cmap)
        self.assertEqual(mapping[0x0003], "上")
        self.assertEqual(mapping[0x0004], "海")
        self.assertEqual(mapping[0x0010], "机")
        # bfrange 的目标码点按偏移连续递增
        self.assertEqual(mapping[0x0011], chr(0x673B))
        self.assertEqual(mapping[0x0012], chr(0x673C))
        cmap_decoder = wm_core._FontDecoder("cmap", mapping, 2)
        self.assertEqual(
            cmap_decoder.decode(bytes.fromhex("00030004001000110012")),
            "上海机" + chr(0x673B) + chr(0x673C),
        )

    def test_repeated_body_phrases_are_not_tiled_watermarks(self):
        path = self.root / "tiled-body-phrases.pdf"
        doc = pymupdf.open()
        page = doc.new_page(width=595, height=842)
        page.insert_text(
            (70, 80), "这是正常的正文内容用于确定正文字号大小并占满一行。",
            fontsize=15.9, fontname="china-s",
        )
        page.insert_text((383, 180), "重点专项", fontsize=22, fontname="china-s")
        page.insert_text((288, 300), "重点专项", fontsize=15.9, fontname="china-s")
        page.insert_text((288, 370), "重点专项", fontsize=15.9, fontname="china-s")
        for x in (70, 250):
            for y in (200, 360, 520, 680):
                page.insert_text((x, y), "仪器仪表", fontsize=15.9, fontname="china-s")
        doc.save(path)
        doc.close()

        candidates = wm_core.analyze_document(path)[0].candidates
        self.assertEqual(candidates, [])

    def test_shorten_name_keeps_extension_and_ellipsis(self):
        name = "“国家质量基础设施体系”重点专项2026年度项目申报指南形式审查条件要求.pdf"
        shortened = _shorten_name(name, 42)
        self.assertIn("…", shortened)
        self.assertTrue(shortened.endswith(".pdf"))
        self.assertLessEqual(len(shortened), len(name))

    def test_trace_pairing_prefers_decoded_text_over_trace_order(self):
        def make_item(text, start, end):
            return wm_core._TextItem(
                page_number=1, start=start, end=end, source_xref=0,
                text=text, bbox=(0.0, 0.0, 10.0, 10.0), size=15.9,
                color=(0.0, 0.0, 0.0), opacity=1.0, rotation=0.0, font="FT8",
            )

        def make_trace(text, box):
            norm = wm_core._PUNCT_RE.sub("", text).casefold()
            return wm_core._Trace(
                text=text, bbox=box, size=15.9, color=(0.0, 0.0, 0.0),
                opacity=1.0, dir=(1.0, 0.0), layer="", angle=0.0,
                norm=norm, has_word=any(ch.isalnum() for ch in text),
            )

        items = [make_item("仪器仪表", 100, 140), make_item("研究内容", 200, 240)]
        traces = [
            make_trace(f"其他内容{index}", (0.0, 0.0, 10.0, 10.0))
            for index in range(20)
        ]
        target_a = make_trace("仪器仪表", (300.0, 100.0, 360.0, 112.0))
        target_b = make_trace("研究内容", (400.0, 100.0, 460.0, 112.0))
        traces.extend([target_a, target_b])

        wm_core._pair_text_traces(items, traces)
        self.assertEqual(items[0].text, "仪器仪表")
        self.assertEqual(items[0].bbox, (300.0, 100.0, 360.0, 112.0))
        self.assertEqual(items[1].text, "研究内容")
        self.assertEqual(items[1].bbox, (400.0, 100.0, 460.0, 112.0))


class DropHelperTests(unittest.TestCase):
    def test_parse_drop_data_handles_spaces_braces_and_windows_paths(self):
        parsed = parse_drop_data("{C:/Users/a b/水印 模板.pdf} C:/y.pdf")
        self.assertEqual(parsed, [Path("C:/Users/a b/水印 模板.pdf"), Path("C:/y.pdf")])
        self.assertEqual(
            parse_drop_data(r"C:\Users\a\水印.pdf"),
            [Path(r"C:\Users\a\水印.pdf")],
        )
        self.assertEqual(parse_drop_data(""), [])

    def test_collect_pdf_paths_expands_folder_and_ignores_other_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "a.pdf").write_bytes(b"%PDF-")
            (root / "B.PDF").write_bytes(b"%PDF-")
            (root / "note.txt").write_text("x", encoding="utf-8")
            (root / "sub").mkdir()
            (root / "sub" / "c.pdf").write_bytes(b"%PDF-")

            found = collect_pdf_paths([root, root / "a.pdf"])
            names = sorted(p.name for p in found)
            self.assertEqual(names, ["B.PDF", "a.pdf"])
            self.assertTrue(all(p.is_absolute() for p in found))


if __name__ == "__main__":
    unittest.main()
