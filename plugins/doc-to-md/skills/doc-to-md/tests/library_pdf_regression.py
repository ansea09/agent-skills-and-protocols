#!/usr/bin/env python3
"""End-to-end regressions for the illustrated PDF profile. Run in the book venv."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import pymupdf


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SOURCE_TOOL = SCRIPTS / "library_pdf_source.py"
VERIFY_TOOL = SCRIPTS / "library_pdf_verify.py"
FIGURE = [40, 65, 200, 165]
PREVIEW = "assets/preview.png"
ENLARGEMENT = "assets/enlargement.png"
BEFORE = "Look at the top left."
CAPTION = "Figure 1. The dark corner marks the start."
DISCUSSION = "The second example uses a different scale."
TABLE = """<table>
<tr><th>Draft</th><th>Revisions</th></tr>
<tr><td>Keep it short.</td><td>Write one sentence.<br>Use a heading.</td></tr>
</table>"""
PAGE_ONE = '<a id="pdf-1"></a>\n\n' + TABLE
PAGE_TWO = "\n\n".join([
    '<a id="pdf-page-2"></a>', BEFORE,
    f"[![Pattern]({PREVIEW})]({ENLARGEMENT})",
    CAPTION, DISCUSSION,
])


def run_cli(script, *arguments, exit_code=0):
    command = [sys.executable, "-B", str(script), *map(str, arguments)]
    proc = subprocess.run(command, capture_output=True, text=True, check=False)
    if proc.returncode != exit_code:
        raise AssertionError(
            f"{script.name} {arguments[0]} exited {proc.returncode}, expected {exit_code}\n"
            f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
        )
    return proc


def make_fixture(root):
    source = root / "source.pdf"
    bundle = root / "pristine"
    (bundle / "assets").mkdir(parents=True)
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=320, height=240)
        for x, y, text in [(25, 45, "Draft"), (160, 45, "Revisions"),
                           (25, 82, "Keep it short."), (160, 82, "Write one sentence."),
                           (160, 106, "Use a heading.")]:
            page.insert_text((x, y), text)

        page = pdf.new_page(width=320, height=240)
        page.insert_text((25, 42), BEFORE)
        # The dark top-left and light lower band make both axes identifiable.
        raster = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 160, 100), False)
        raster.set_rect(raster.irect, (60, 140, 200))
        raster.set_rect(pymupdf.IRect(0, 0, 61, 45), (10, 15, 20))
        raster.set_rect(pymupdf.IRect(0, 55, 160, 100), (245, 225, 112))
        page.insert_image(pymupdf.Rect(FIGURE), stream=raster.tobytes("png"))
        page.draw_circle((164, 143), 13, color=(0.1, 0.2, 0.5), fill=(0.8, 0.2, 0.2))
        page.insert_text((25, 188), CAPTION)
        page.insert_text((25, 213), DISCUSSION)
        pdf.save(source)

    with pymupdf.open(source) as pdf:
        for filename, scale in [(PREVIEW, 1), (ENLARGEMENT, 2)]:
            picture = pdf[1].get_pixmap(clip=pymupdf.Rect(FIGURE), matrix=pymupdf.Matrix(scale, scale))
            picture.save(bundle / filename)
    return source, bundle


def reviewed_plan(pending):
    # This source roster describes the printed layout independently of Pandoc's output.
    pending["pages"][0].update(review="checked", tables=[{"rows": [
        [{"text": "Draft", "rect": [20, 27, 140, 53]},
         {"text": "Revisions", "rect": [155, 27, 312, 53]}],
        [{"text": "Keep it short.", "rect": [20, 65, 140, 119]},
         {"text": "Write one sentence. Use a heading.", "rect": [155, 65, 312, 119]}],
    ]}])
    pending["pages"][1].update(review="checked", figures=[{
        "src": PREVIEW, "rect": FIGURE, "text_before": BEFORE, "text_after": CAPTION,
        "target": {"href": ENLARGEMENT, "rect": FIGURE},
    }])
    return pending


class IllustratedPDFRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory(prefix="illustrated-pdf-regression-")
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        cls.source, cls.pristine = make_fixture(cls.root)
        cls.inventory = cls.root / "inventory.json"
        cls.pending = cls.root / "pending.json"
        run_cli(SOURCE_TOOL, "inventory", cls.source, "-o", cls.inventory)
        run_cli(VERIFY_TOOL, "init", cls.source, "-o", cls.pending)
        cls.checked = cls.root / "review.json"
        cls.checked.write_text(json.dumps(reviewed_plan(json.loads(cls.pending.read_text()))), encoding="utf-8")

    def setUp(self):
        self.bundle = self.root / self._testMethodName
        shutil.copytree(self.pristine, self.bundle)
        self.markdown = self.bundle / "content.md"
        self.write_pages(PAGE_ONE, PAGE_TWO)

    def write_pages(self, *pages):
        self.markdown.write_text("\n\n".join(pages) + "\n", encoding="utf-8")

    def verify(self, *, exit_code=0, plan=None):
        result = run_cli(VERIFY_TOOL, "verify", self.source, self.markdown,
                         self.checked if plan is None else plan, exit_code=exit_code)
        return json.loads(result.stdout)

    def assert_failure(self, issue):
        report = self.verify(exit_code=1)
        self.assertEqual(report["status"], "fail", report)
        self.assertTrue(any(issue in error for error in report["errors"]), report)
        return report

    def test_source_inventory_and_rendered_copy(self):
        inventory = json.loads(self.inventory.read_text())
        self.assertEqual([page["page"] for page in inventory["pages"]], [1, 2])
        illustration = inventory["pages"][1]
        self.assertEqual(illustration["raster_occurrences"][0]["bbox"], FIGURE)
        self.assertTrue(illustration["vector_paths"])
        report = self.verify()
        self.assertEqual(report["status"], "pass", report)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["source_sha256"], inventory["source_sha256"])
        self.assertEqual({entry["role"]: entry["status"] for entry in report["comparisons"]},
                         {"inline": "pass", "full-size": "pass"})

    def test_revision_in_wrong_column(self):
        wrong = PAGE_ONE.replace("Keep it short.</td>", "Keep it short.<br>Use a heading.</td>")
        wrong = wrong.replace("Write one sentence.<br>Use a heading.", "Write one sentence.")
        self.write_pages(wrong, PAGE_TWO)
        report = self.assert_failure("row 2 column 1")
        self.assertTrue(any("row 2 column 2" in error for error in report["errors"]), report)

    def test_flattened_table_keeps_every_word(self):
        plain = "Draft Revisions Keep it short. Write one sentence. Use a heading."
        self.write_pages(PAGE_ONE.replace(TABLE, plain), PAGE_TWO)
        self.assert_failure("expected 1 tables, rendered 0")

    def test_caption_below_an_unrelated_paragraph(self):
        reordered = PAGE_TWO.replace(CAPTION + "\n\n" + DISCUSSION, DISCUSSION + "\n\n" + CAPTION)
        self.write_pages(PAGE_ONE, reordered)
        self.assert_failure("text_after")

    def test_only_click_target_is_upside_down(self):
        path = self.bundle / ENLARGEMENT
        image = pymupdf.Pixmap(str(path))
        pixels = image.samples
        stride = image.stride
        flipped = b"".join(pixels[y * stride:(y + 1) * stride] for y in reversed(range(image.height)))
        pymupdf.Pixmap(pymupdf.csRGB, image.width, image.height, flipped, False).save(path)
        report = self.assert_failure("full-size image differs")
        self.assertEqual({entry["role"]: entry["status"] for entry in report["comparisons"]},
                         {"inline": "pass", "full-size": "fail"})

    def test_pending_review_is_not_a_pass(self):
        plan = json.loads(self.pending.read_text())
        self.assertEqual([entry["review"] for entry in plan["pages"]], ["pending", "pending"])
        report = self.verify(exit_code=1, plan=self.pending)
        self.assertEqual(report["status"], "review", report)
        self.assertEqual(report["errors"], [])
        self.assertTrue(all(any(f"page {n}: pending" in s for s in report["limitations"]) for n in (1, 2)))

    def test_existing_report_survives_another_verify(self):
        existing = self.bundle / "result.json"
        existing.write_bytes(b"previous evidence\n")
        run_cli(VERIFY_TOOL, "verify", self.source, self.markdown, self.checked, "-o", existing, exit_code=2)
        self.assertEqual(existing.read_bytes(), b"previous evidence\n")

    def store_plan(self, data):
        plan = self.bundle / "review.json"
        plan.write_text(json.dumps(data), encoding="utf-8")
        return plan

    def test_image_wrong_column_with_unchanged_neighbors(self):
        with pymupdf.open(self.source) as pdf:
            page = pdf[1]
            page.draw_rect((30, 58, 310, 174))
            page.draw_line((204, 58), (204, 174))
            self.source = self.bundle / "table.pdf"
            pdf.save(self.source)
        plan = json.loads(self.checked.read_text())
        plan["source_sha256"] = hashlib.sha256(self.source.read_bytes()).hexdigest()
        page_plan = plan["pages"][1]
        page_plan["tables"] = [{"rows": [[{"text": "", "rect": [30, 58, 204, 174]},
                                          {"text": "", "rect": [204, 58, 310, 174]}]]}]
        figure = '<a href="' + ENLARGEMENT + '"><img src="' + PREVIEW + '"></a>'
        template = "<table><tr><td>{left}</td><td>{right}</td></tr></table>"
        md_figure = f"[![Pattern]({PREVIEW})]({ENLARGEMENT})"
        self.write_pages(PAGE_ONE, PAGE_TWO.replace(md_figure, template.format(left=figure, right="")))
        page_plan["figures"][0]["table_cell"] = [0, 0, 0]
        self.assertEqual(self.verify(plan=self.store_plan(plan))["status"], "pass")
        self.write_pages(PAGE_ONE, PAGE_TWO.replace(md_figure, template.format(left="", right=figure)))
        for declared in (True, False):
            if not declared:
                del page_plan["figures"][0]["table_cell"]
            with self.subTest(declared=declared):
                report = self.verify(exit_code=1, plan=self.store_plan(plan))
                self.assertTrue(any("table cell" in e for e in report["errors"]), report)

    def test_empty_transcript_for_scanned_page(self):
        self.source = self.bundle / "scan.pdf"
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            page.insert_image(pymupdf.Rect(FIGURE), filename=self.bundle / PREVIEW)
            pdf.new_page()  # Intentionally blank in the source and transcript.
            pdf.save(self.source)
        self.write_pages('<a id="pdf-1"></a>', '<a id="pdf-2"></a>')
        data = {"source_sha256": hashlib.sha256(self.source.read_bytes()).hexdigest(),
                "pages": [{"page": n, "review": "checked", "tables": [], "figures": []} for n in (1, 2)]}
        report = self.verify(exit_code=1, plan=self.store_plan(data))
        self.assertEqual(len(report["errors"]), 1, report)
        self.assertIn("page 1: empty transcript", report["errors"][0])

    def test_html_base_does_not_compare_the_wrong_local_assets(self):
        actual = self.bundle / "elsewhere"
        actual.mkdir()
        (self.bundle / "assets").rename(actual / "assets")
        self.write_pages('<base href="elsewhere/">', PAGE_ONE, PAGE_TWO)
        report = self.verify(exit_code=1)
        self.assertEqual(report["status"], "review", report)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["comparisons"], [])
        self.assertTrue(any("base" in item for item in report["limitations"]))

    def test_markdown_symlink_uses_the_same_assets_as_the_renderer(self):
        alias = self.bundle / "alias" / "book.md"
        alias.parent.mkdir()
        alias.symlink_to(self.markdown)
        self.markdown = alias
        self.assertEqual(self.verify()["status"], "pass")

    def test_whitespace_cannot_certify_a_visual_reading(self):
        plan = json.loads(self.checked.read_text())
        cell = plan["pages"][0]["tables"][0]["rows"][1][1]
        cell["text"] = "Invented second revision."
        cell["visual_reading"] = "  "
        self.write_pages(PAGE_ONE.replace("Write one sentence.<br>Use a heading.", cell["text"]), PAGE_TWO)
        result = run_cli(VERIFY_TOOL, "verify", self.source, self.markdown, self.store_plan(plan), exit_code=2)
        self.assertIn("visual reading", result.stderr)

    def test_reordered_page_anchors(self):
        # Move complete page sections so each figure and table still has the correct numeric anchor.
        self.write_pages(PAGE_TWO, PAGE_ONE)
        self.assert_failure("anchor")


if __name__ == "__main__":
    unittest.main()
