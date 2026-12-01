#!/usr/bin/env python3
"""Source geometry and visible-asset comparisons in the book runtime."""

from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from library_pdf_source import compare_image, page_inventory


def orientation_ifd(value):
    return struct.pack("<2sHIHHHIH2xI", b"II", 42, 8, 1, 274, 3, 1, value, 0)


class LibraryPdfSourceRegression(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pdf = fitz.open()
        self.addCleanup(self.pdf.close)

    def pattern(self):
        p = self.pdf.new_page(width=240, height=80)
        p.draw_rect((4, 2, 45, 45), color=None, fill=(1, 0, 0))
        p.draw_rect((120, 29, 220, 76), color=None, fill=(0, 0, 1))
        return p

    def test_user_unit_and_rotation_keep_evidence_in_cropbox_points(self):
        p = self.pdf.new_page(width=300, height=135)
        p.set_cropbox(fitz.Rect(15, 20, 215, 115))
        p.insert_text((35, 55), "Visible")
        p.draw_rect((90, 30, 110, 65), fill=(1, 0, 0))
        self.pdf.xref_set_key(p.xref, "UserUnit", "4")
        area = fitz.Rect(100, 65, 465, 300)
        path = self.root / "figure.png"
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                p.set_rotation(rotation)
                p = self.pdf.reload_page(p)
                item = page_inventory(p)
                self.assertEqual(item["bounds"], [0, 0, 800, 380])
                self.assertEqual(item["text_blocks"][0]["lines"][0]["text"], "Visible")
                # The physical CropBox is 800 by 380 pt before rotation.
                displayed = {
                    0: area, 90: (380-300, 100, 380-65, 465),
                    180: (800-465, 380-300, 800-100, 380-65),
                    270: (65, 800-465, 300, 800-100),
                }[rotation]
                p.get_pixmap(clip=fitz.Rect(displayed)).save(path)
                verdict = compare_image(p, area, path)
                self.assertEqual(verdict["status"], "pass", verdict)

    def test_jpeg_uses_pixel_proportions_and_exif_orientation(self):
        p = self.pattern()
        pix = p.get_pixmap()
        pix.set_dpi(144, 72)
        data = pix.tobytes("jpeg")
        path = self.root / "figure.jpg"
        path.write_bytes(data)
        self.assertEqual(compare_image(p, p.rect, path)["status"], "pass")
        exif = b"Exif\0\0" + orientation_ifd(6)
        path.write_bytes(data[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + data[2:])
        area = p.rect
        self.assertEqual(compare_image(p, area, path)["status"], "fail")
        p.set_rotation(90)
        result = compare_image(p, area, path)
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["details"]["oriented_pixel_size"], [80, 240])

    def test_png_exif_after_idat_requires_orientation_review(self):
        p = self.pattern()
        png = p.get_pixmap().tobytes("png")
        path = self.root / "figure.png"
        for orientation, expected in ((1, "pass"), (2, "review")):
            with self.subTest(orientation=orientation):
                payload = orientation_ifd(orientation)
                chunk = b"eXIf" + payload
                path.write_bytes(png[:-12] + struct.pack(">I", len(payload)) + chunk +
                                 struct.pack(">I", zlib.crc32(chunk)) + png[-12:])
                verdict = compare_image(p, p.rect, path)
                self.assertEqual(verdict["status"], expected, verdict)

    def test_chart_with_replaced_revenue_label_cannot_pass(self):
        p = self.pdf.new_page(width=500, height=330)
        p.draw_rect((25, 25, 470, 280), fill=(0.82, 0.90, 1))
        for x, top, color in ((70, 95, (0.3, 0.5, 0.7)), (155, 122, (0.35, 0.65, 0.17)),
                              (255, 72, (0.9, 0.74, 0.16)), (345, 158, (0.68, 0.5, 0.39))):
            p.draw_rect((x, top, x + 45, 280), fill=color)
        p.insert_text((33, 48), "Orders and conversion rate", fontsize=14)
        self.pdf.fullcopy_page(0)
        original, changed = self.pdf[0], self.pdf[1]
        original.insert_text((30, 312), "Gross revenue: $1,000", fontsize=13)
        changed.insert_text((30, 312), "Gross revenue: $9,900", fontsize=13)
        path = self.root / "published.png"
        original.get_pixmap(matrix=fitz.Matrix(2, 2)).save(path)
        self.assertEqual(compare_image(original, original.rect, path)["status"], "pass")
        changed.get_pixmap(matrix=fitz.Matrix(2, 2)).save(path)
        result = compare_image(original, original.rect, path)
        self.assertIn(result["status"], ("review", "fail"), result)
        self.assertIn("local", result["details"]["reason"])


if __name__ == "__main__":
    unittest.main()
