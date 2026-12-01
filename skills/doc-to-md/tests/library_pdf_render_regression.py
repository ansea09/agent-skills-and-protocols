#!/usr/bin/env python3
"""Check rendered GFM evidence for figures, captions and table cells."""

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from library_pdf_render import inspect_markdown


class RenderedEvidence(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="library-pdf-render-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.markdown = self.root / "content.md"
        for name in ("fallback.png", "large.png", "alt.png", "later.png"):
            # The reader checks paths and markup. Pixel evidence is tested in the verifier suite.
            (self.root / name).touch()

    def inspect(self, body, **kwargs):
        self.markdown.write_text('<a id="pdf-1"></a>\n\n' + body, encoding="utf-8")
        return inspect_markdown(self.markdown, **kwargs)

    def test_cell_addresses_follow_nested_tables_and_raw_row_groups(self):
        data = self.inspect(
            '<table><thead><tr><th>Header<tbody><tr><td>Same<td><img src="fallback.png">'
            '<table><tr><td>Same<td colspan="2"><img src="alt.png">Same</table>'
            '<img src="fallback.png">Same</table>\n\n'
            '![outside](large.png)'
        )
        self.assertEqual(data["errors"], [])
        page = data["pages"][1]
        self.assertEqual(page["tables"][0][0], ["Header"])
        self.assertEqual(len(page["tables"][0]), 2)
        self.assertEqual(page["table_spans"], [{"table": 1, "spans": [
            {"row": 0, "cell": 1, "rowspan": "1", "colspan": "2"}]}])
        first, nested, last, outside = page["images"]
        self.assertEqual([img["table_cell"] for img in page["images"]],
                         [[0, 1, 1], [1, 0, 1], [0, 1, 1], None])
        self.assertEqual((first["before"], first["before_cell"]), ("Same", [0, 1, 0]))
        self.assertEqual((nested["after"], nested["after_cell"]), ("Same", [1, 0, 1]))
        self.assertEqual((last["after"], last["after_cell"]), ("Same", [0, 1, 1]))
        self.assertEqual((outside["before"], outside["before_cell"]), ("Same", [0, 1, 1]))

    def test_closed_details_preserve_readable_material_but_flag_its_visibility(self):
        data = self.inspect(
            '<details><summary>First</summary><summary>Second</summary>'
            '<table><tr><td>Closed table</td></tr></table></details>\n\n'
            '<table><tr><td><details><summary>Prompt</summary>Closed revision</details>'
            '</td></tr></table>\n\n'
            '<details open><summary>Shown</summary><img src="fallback.png"></details>'
        )
        self.assertEqual(data["errors"], [])
        page = data["pages"][1]
        self.assertEqual(page["tables"], [[["Closed table"]], [["Prompt Closed revision"]]])
        self.assertEqual(page["visible_text"], "First Prompt Shown")
        self.assertIn("Second Closed table", page["text"])
        self.assertEqual(len(data["limitations"]), 2)
        self.assertTrue(page["images"][0]["visible"])

    def test_hidden_anchors_do_not_move_visible_material_to_another_page(self):
        data = self.inspect(
            '<div hidden><a id="pdf-2"></a></div>\n\n'
            '<details><summary>More</summary><a id="pdf-page-3"></a></details>\n\n'
            '<template><a id="pdf-4"></a><img src="uninstantiated.png"></template>\n\n'
            'Still on one.'
        )
        self.assertEqual(list(data["pages"]), [1])
        self.assertIn("Still on one.", data["pages"][1]["visible_text"])
        self.assertEqual(len(data["errors"]), 2)
        self.assertTrue(all("hidden" in error for error in data["errors"]))

    def test_a_figure_cannot_borrow_another_figures_caption(self):
        data = self.inspect(
            '<figure><img src="fallback.png"><figcaption hidden>Duplicated caption</figcaption></figure>\n\n'
            '<figure><figcaption>Duplicated caption</figcaption><img src="large.png"></figure>'
        )
        first, second = data["pages"][1]["images"]
        self.assertEqual((first["caption"], first["after"], first["after_cell"]), ("", "", None))
        self.assertEqual((second["caption"], second["before"]), ("Duplicated caption", "Duplicated caption"))

    def test_responsive_sources_and_inert_click_targets_are_per_image(self):
        data = self.inspect(
            '<a href="large.png"><picture><source srcset="alt.png 2x, fallback.png 1x">'
            '<img src="fallback.png" srcset="alt.png 2x"><source srcset="later.png">'
            '</picture></a>\n\n'
            '<div inert><a href="large.png"><img srcset="alt.png 1x"></a></div>\n\n'
            '<a href="large.png"><img src="fallback.png"></a>'
        )
        self.assertEqual(data["errors"], [])
        first, inert, ordinary = data["pages"][1]["images"]
        self.assertEqual((first["src"], first["alternatives"], first["href"]),
                         ("fallback.png", ["alt.png"], "large.png"))
        self.assertEqual((inert["src"], inert["alternatives"], inert["href"]), ("", ["alt.png"], None))
        self.assertEqual((ordinary["alternatives"], ordinary["href"]), ([], "large.png"))

    def test_html_base_and_image_map_need_reader_review(self):
        data = self.inspect(
            '<base href="https://example.invalid/alternate/">\n\n'
            '<img src="only-under-the-base.png" usemap="#areas">'
        )
        self.assertEqual(data["errors"], [])
        self.assertEqual(data["base_href"], "https://example.invalid/alternate/")
        self.assertTrue(any("base href" in note for note in data["limitations"]))
        self.assertTrue(any("click targets" in note for note in data["limitations"]))

    def test_context_can_be_requested_unchopped_for_source_verification(self):
        before = "Start " + "before " * 60 + "end."
        after = "Start " + "after " * 70 + "end."
        body = before + '\n\n![alt](fallback.png)\n\n' + after
        limited = self.inspect(body)["pages"][1]["images"][0]
        complete = self.inspect(body, context_chars=None)["pages"][1]["images"][0]
        self.assertEqual((limited["before"], limited["after"]), (before[-320:], after[:320]))
        self.assertEqual((complete["before"], complete["after"]), (before, after))


if __name__ == "__main__":
    unittest.main()
