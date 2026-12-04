#!/usr/bin/env python3
"""Inventory a trusted local PDF and compare a published raster with its rendered source."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import tempfile

import pymupdf as fitz


def unrotated_bounds(page):
    # Page.rect is in points after /UserUnit is applied. The translation in
    # PyMuPDF's rotation_matrix can still be in unscaled PDF user units.
    box = page.rect
    if page.rotation in (90, 270):
        return fitz.Rect(0, 0, box.height, box.width)
    return fitz.Rect(0, 0, box.width, box.height)


def display_matrix(page):
    rotation = fitz.Matrix(page.rotation)
    rotated = unrotated_bounds(page) * rotation
    rotation.e = page.rect.x0 - rotated.x0
    rotation.f = page.rect.y0 - rotated.y0
    return rotation


def text_evidence(page):
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    textpage = page.get_textpage(flags=flags, clip=unrotated_bounds(page))
    blocks = []
    for block in textpage.extractDICT()["blocks"]:
        lines = [
            {"bbox": line["bbox"], "direction": line["dir"],
             "text": "".join(span["text"] for span in line["spans"])}
            for line in block["lines"]
        ]
        blocks.append({"number": block["number"], "bbox": block["bbox"], "lines": lines})
    return blocks, textpage.extractWORDS()


def column_cues(page, blocks, words):
    """Collect gaps within visual rows. A single gap also matters for isolated examples."""
    directions = {(b["number"], i): line["direction"]
                  for b in blocks for i, line in enumerate(b["lines"])}
    rotation = display_matrix(page)
    inverse = ~rotation
    rows = []
    candidates = []
    for x0, y0, x1, y1, word, block, line, _ in words:
        direction = directions.get((block, line))
        if not direction:
            continue
        dx, dy = direction
        if abs(dx * rotation.b + dy * rotation.d) > 0.25:
            continue
        box = fitz.Rect(x0, y0, x1, y1) * rotation
        if word.strip() and not box.is_empty:
            candidates.append(((box.y0 + box.y1) / 2, box, (block, line)))
    for y, box, key in sorted(candidates, key=lambda item: item[0]):
        if not rows or y - rows[-1][0] > 0.35 * min(rows[-1][1], box.height):
            rows.append((y, box.height, []))
        rows[-1][2].append((box, key))

    gaps = []
    for y, _, entries in rows:
        entries.sort(key=lambda entry: entry[0].x0)
        previous = None
        for box, key in entries:
            if previous is not None:
                prev, prev_key = previous
                gap = box.x0 - prev.x1
                different_lines = prev_key != key
                minimum = (max(3, 0.32 * min(box.height, prev.height)) if different_lines
                           else max(16, 1.65 * min(box.height, prev.height), 0.027 * page.rect.width))
                if gap >= minimum:
                    segment = fitz.Rect(prev.x1, y, box.x0, y) * inverse
                    gaps.append({"bbox": list(segment), "width": gap, "left_line": prev_key,
                                 "right_line": key, "separate_lines": different_lines,
                                 "display_right_start": box.x0, "display_row": y})
            if previous is None or box.x1 > previous[0].x1:
                previous = box, key

    gutters = []
    for g in sorted(gaps, key=lambda g: g["display_right_start"]):
        x = g["display_right_start"]
        if not gutters or x - gutters[-1]["display_x"] > max(4, 0.012 * page.rect.width):
            gutters.append({"display_x": x, "display_rows": []})
        ys = gutters[-1]["display_rows"]
        if g["display_row"] not in ys:
            ys.append(g["display_row"])
    return gaps, [g for g in gutters if len(g["display_rows"]) >= 2]


def page_inventory(page):
    bounds = unrotated_bounds(page)
    blocks, words = text_evidence(page)
    gaps, gutters = column_cues(page, blocks, words)
    raster = []
    for ordinal, info in enumerate(page.get_image_info(hashes=True), 1):
        box = fitz.Rect(info["bbox"])
        raster.append({"id": f"p{page.number + 1}-r{ordinal}", "bbox": list(box),
                       "page_intersection": list(box & bounds) if box.intersects(bounds) else None,
                       "transform": info["transform"], "digest": info["digest"].hex(),
                       "width": info["width"], "height": info["height"],
                       "has_mask": info.get("has-mask")})

    vectors = []
    for path in page.get_cdrawings():
        vectors.append({"seqno": path["seqno"], "bbox": path["rect"], "type": path["type"],
                        "stroke_width": path.get("width"), "commands": path["items"]})
    # Shadings are a separate MuPDF paint operation and do not appear in get_cdrawings().
    paint = page.get_bboxlog()
    shades = [{"seqno": i, "bbox": b} for i, (kind, b) in enumerate(paint)
              if kind == "fill-shade"]
    image_paints = [{"seqno": i, "bbox": b} for i, (kind, b) in enumerate(paint)
                    if kind == "fill-image"]
    has_text = any(line["text"].strip() for b in blocks for line in b["lines"])
    return {"page": page.number + 1, "bounds": list(bounds), "width": bounds.width,
            "height": bounds.height, "rotation": page.rotation, "text_blocks": blocks,
            "raster_occurrences": raster, "vector_paths": vectors,
            "cues": {"no_text": not has_text, "has_vectors": bool(vectors or shades),
                     "parallel_row_gaps": gaps, "possible_gutters": gutters,
                     "image_paints": image_paints, "shading_paints": shades}}


def file_signature(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def write_inventory(source: Path, output: Path):
    if output.resolve() == source.resolve() or (output.exists() and source.samefile(output)):
        raise ValueError("inventory output would overwrite the source PDF")
    if os.path.lexists(output):
        raise FileExistsError(f"inventory output already exists: {output}")
    signature = file_signature(source)
    with source.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    with fitz.open(source) as document:
        if not document.is_pdf or document.needs_pass:
            raise ValueError("expected a readable, unlocked PDF")
        metadata = {"schema_version": 1, "source_sha256": digest, "source_name": source.name,
                    "page_count": len(document),
                    "coordinate_space": "unrotated CropBox-local points; origin at upper left",
                    "raster_digest_algorithm": "MuPDF decoded-image MD5"}
        # Stream one potentially dense page at a time. Keep only occurrence IDs across pages.
        seen = defaultdict(list)
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=output.parent, delete=False,
                                         encoding="utf-8") as handle:
            tmp = Path(handle.name)
        try:
            with tmp.open("w", encoding="utf-8") as stream:
                stream.write("{")
                for key, value in metadata.items():
                    stream.write(json.dumps(key) + ":")
                    json.dump(value, stream, ensure_ascii=False)
                    stream.write(",\n")
                stream.write('"pages":[\n')
                for index, page in enumerate(document):
                    item = page_inventory(page)
                    if index:
                        stream.write(",\n")
                    json.dump(item, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
                    for r in item["raster_occurrences"]:
                        seen[(r["digest"], r["width"], r["height"])].append(r["id"])
                repeats = [{"digest": key[0], "width": key[1], "height": key[2],
                            "count": len(ids), "occurrence_ids": ids}
                           for key, ids in seen.items() if len(ids) > 1]
                stream.write('\n],\n"repeated_rasters":')
                json.dump(repeats, stream)
                stream.write("}\n")
            if file_signature(source) != signature:
                raise ValueError("source PDF changed during inventory")
            # Publish only if the destination is still absent, including after a concurrent writer.
            os.link(tmp, output)
        finally:
            tmp.unlink(missing_ok=True)


def png_orientation(stream, length):
    """Read IFD0 Orientation inside a PNG eXIf chunk without loading its other metadata."""
    start = stream.tell()
    header = stream.read(min(8, length))
    if len(header) != 8 or header[:2] not in (b"II", b"MM"):
        return None
    endian = "<" if header[:2] == b"II" else ">"
    magic, offset = struct.unpack(endian + "HI", header[2:])
    if magic != 42 or not 8 <= offset <= length - 2:
        return None
    stream.seek(start + offset)
    count_bytes = stream.read(2)
    if len(count_bytes) != 2:
        return None
    count, = struct.unpack(endian + "H", count_bytes)
    if offset + 2 + count * 12 > length:
        return None
    for _ in range(count):
        entry = stream.read(12)
        if len(entry) != 12:
            return None
        tag, kind, items = struct.unpack(endian + "HHI", entry[:8])
        if tag == 274:
            if kind != 3 or items != 1:
                return None
            return struct.unpack(endian + "H", entry[8:10])[0]
    return 1


def static_format(path):
    """Check PNG chunks on both sides of IDAT. MuPDF's PNG reader ignores eXIf orientation."""
    with path.open("rb") as stream:
        signature = stream.read(8)
        if signature.startswith(b"\xff\xd8\xff"):
            return "jpeg"
        if signature != b"\x89PNG\r\n\x1a\n":
            return None
        has_image = False
        while header := stream.read(8):
            if len(header) < 8:
                return None
            size, name = struct.unpack(">I4s", header)
            if name == b"acTL":
                return None
            end = stream.tell() + size + 4
            if name == b"eXIf" and png_orientation(stream, size) != 1:
                return "png-uncertain-orientation"
            if name == b"IDAT":
                has_image = True
            if name == b"IEND":
                return "png" if has_image else None
            stream.seek(end)
    return None


PROFILE_EDGE = 160


def profile_pixels(page, area, width, height, render_size=None):
    # Render both documents on white at aligned device coordinates and downsample equally.
    rw, rh = render_size or (3 * width, 3 * height)
    matrix = fitz.Matrix(rw / area.width, rh / area.height)
    matrix.pretranslate(-area.x0, -area.y0)
    pix = page.get_pixmap(matrix=matrix, clip=area, colorspace=fitz.csRGB, alpha=False)
    return fitz.Pixmap(pix, width, height).samples


def contrast(samples):
    # Mean absolute variation about each channel's median, independent of background color.
    total = 0
    for channel in range(3):
        values = samples[channel::3]
        median = sorted(values)[len(values) // 2]
        total += sum(abs(x - median) for x in values)
    return total / len(samples)


def orientation_score(reference, asset, width, height, flip_x, flip_y, variation):
    delta = 0
    tiles = Counter()
    counts = Counter()
    for y in range(height):
        other_y = height - 1 - y if flip_y else y
        for x in range(width):
            pos = 3 * (y * width + x)
            other_x = width - 1 - x if flip_x else x
            other = 3 * (other_y * width + other_x)
            error = (abs(reference[pos] - asset[other]) +
                     abs(reference[pos + 1] - asset[other + 1]) +
                     abs(reference[pos + 2] - asset[other + 2]))
            delta += error
            tile = (y * 6 // height, x * 6 // width)
            tiles[tile] += error
            counts[tile] += 3
    return {"relative_error": round(delta / len(reference) / variation, 4),
            "max_tile_mae": round(max(tiles[t] / counts[t] for t in tiles), 3)}


def local_detail(reference, asset, width, height):
    """Count localized differences that persist within one pixel in both sample grids."""
    evidence = {"sample_size": [width, height], "tile_edge": 12,
                "worst_tile_origin": None, "different_pixels_in_tile": 0}
    if reference == asset:
        return evidence
    tiles = Counter()
    stride = width * 3
    neighbors = (-3, 3, -stride, stride, -stride - 3, -stride + 3, stride - 3, stride + 3)

    def different(left, right, i, j):
        return (abs(left[i] - right[j]) + abs(left[i + 1] - right[j + 1]) +
                abs(left[i + 2] - right[j + 2])) >= 3 * 55

    for y in range(1, height - 1):
        for x in range(1, width - 1):
            i = y * stride + x * 3
            if not different(reference, asset, i, i):
                continue
            # A nearby matching sample can explain edge shifts or JPEG antialiasing.
            if (all(different(reference, asset, i, i + off) for off in neighbors) or
                    all(different(asset, reference, i, i + off) for off in neighbors)):
                # Overlap the windows so a changed glyph straddling a tile boundary
                # contributes to one complete measurement.
                left, top = x // 6 * 6, y // 6 * 6
                for x0 in range(max(0, left - 6), left + 1, 6):
                    for y0 in range(max(0, top - 6), top + 1, 6):
                        tiles[(x0, y0)] += 1
    if tiles:
        tile = max(tiles, key=tiles.get)
        evidence.update(worst_tile_origin=tile, different_pixels_in_tile=tiles[tile])
    return evidence


def compare_image(page, rect, asset_path) -> dict:
    """Compare an unrotated source region with the asset as displayed, including PDF rotation."""
    details = {"profile": "static-rgb-detail-v2"}

    def result(status, reason):
        return {"status": status, "details": dict(details, reason=reason)}

    try:
        if isinstance(rect, (str, bytes, dict)):
            return result("review", "invalid_source_region")
        coords = tuple(float(v) for v in rect)
    except (TypeError, ValueError, OverflowError):
        return result("review", "invalid_source_region")
    if len(coords) != 4 or not all(math.isfinite(v) for v in coords):
        return result("review", "invalid_source_region")
    try:
        area = fitz.Rect(coords)
        if (area.is_empty or area.is_infinite
                or not unrotated_bounds(page).contains(area)):
            return result("review", "invalid_source_region")
        displayed = area * display_matrix(page)
        details.update(page=page.number + 1, rect=list(area), rotation=page.rotation)
        path = Path(asset_path)
        fmt = static_format(path)
        if fmt is None:
            return result("review", "unsupported_asset")
        if fmt == "png-uncertain-orientation":
            return result("review", "unsupported_png_orientation")
        with fitz.open(path) as asset:
            if len(asset) != 1 or asset.metadata.get("format") != "Image":
                return result("review", "unsupported_asset")
            asset_page = asset[0]
            abox = asset_page.rect
            scale = PROFILE_EDGE / max(displayed.width, displayed.height)
            w, h = round(displayed.width * scale), round(displayed.height * scale)
            details.update(format=fmt, sample_size=[w, h], display_bounds=list(displayed),
                           asset_display_size=[abox.width, abox.height])
            if min(w, h) < 4 or abox.is_empty:
                return result("review", "insufficient_resolution")
            # Allow one pixel of rounding at the lower native resolution.
            info = asset_page.get_image_info()
            if len(info) != 1 or info[0]["colorspace"] not in (1, 3):
                return result("review", "unsupported_asset")
            native_width, native_height = info[0]["width"], info[0]["height"]
            # CSS embeds use intrinsic pixel proportions. Image-document dimensions can
            # instead reflect unequal horizontal/vertical printer DPI. Its transform also
            # tells us when MuPDF exchanges the pixel axes for JPEG EXIF orientation.
            if abs(info[0]["transform"][1]) > abs(info[0]["transform"][0]):
                native_width, native_height = native_height, native_width
            details["oriented_pixel_size"] = [native_width, native_height]
            if min(native_width, native_height) < 4:
                return result("review", "insufficient_resolution")
            aspect_error = abs(math.log((displayed.width / displayed.height) /
                                        (native_width / native_height)))
            details["aspect_log_error"] = round(aspect_error, 4)
            reference = profile_pixels(page, displayed, w, h)
            sample = profile_pixels(asset_page, abox, w, h)
            ref_variation, asset_variation = contrast(reference), contrast(sample)
            details["mean_variation"] = [round(ref_variation, 2), round(asset_variation, 2)]
            if min(ref_variation, asset_variation) < 1.5:
                return result("review", "insufficient_visual_evidence")
            if aspect_error > max(0.027, 1.5 / min(info[0]["width"], info[0]["height"])):
                return result("fail", "aspect_mismatch")
            variation = max(ref_variation, asset_variation)
            transforms = {"normal": (False, False), "flip_x": (True, False),
                          "flip_y": (False, True), "rotate_180": (True, True)}
            scores = {k: orientation_score(reference, sample, w, h, *axes, variation)
                      for k, axes in transforms.items()}
            details["scores"] = scores
            best = min(scores, key=lambda k: scores[k]["relative_error"])
            details["best_orientation"] = best
            error = scores[best]["relative_error"]
            worst_tile = scores[best]["max_tile_mae"]
            if error <= 0.17 and worst_tile <= 16:
                if best != "normal" and scores["normal"]["relative_error"] > error + 0.07:
                    return result("fail", "flipped")
                next_score = min(s["relative_error"] for k, s in scores.items() if k != best)
                if best != "normal" or next_score - error < 0.045:
                    return result("review", "orientation_ambiguous")
                # A changed caption or removed axis label may occupy only a few pixels
                # in the thumbnail. Recheck a potential pass at the available resolution.
                edge = min(640, max(native_width, native_height))
                if edge > PROFILE_EDGE:
                    scale = edge / max(displayed.width, displayed.height)
                    dw, dh = round(displayed.width * scale), round(displayed.height * scale)
                    # Sample the source at the publication's native density before reducing
                    # it. Cap the intermediate raster for large photographs.
                    density = min(1, 1280 / max(native_width, native_height))
                    render_size = round(native_width * density), round(native_height * density)
                    fine = local_detail(profile_pixels(page, displayed, dw, dh, render_size),
                                        profile_pixels(asset_page, abox, dw, dh, render_size), dw, dh)
                    details["local_detail"] = fine
                    count = fine["different_pixels_in_tile"]
                    if count >= 72:
                        return result("fail", "local_rendered_mismatch")
                    if count >= 20:
                        return result("review", "local_detail_difference")
                return result("pass", "matches_displayed_region")
            if error > 0.36 or worst_tile > 44:
                return result("fail", "rendered_mismatch")
            return result("review", "inconclusive_match")
    except (OSError, TypeError, ValueError, RuntimeError, AttributeError, IndexError,
            ArithmeticError, fitz.mupdf.FzErrorBase) as exc:
        details["error"] = str(exc)
        return result("review", "could_not_compare")


def main():
    from mdown_book import enforce_roots, reject_remote

    parser = argparse.ArgumentParser(description=__doc__)
    inventory = parser.add_subparsers(dest="command", required=True).add_parser("inventory")
    inventory.add_argument("source")
    inventory.add_argument("-o", "--output", required=True)
    args = parser.parse_args()
    try:
        for p, kind in ((args.source, "input"), (args.output, "output")):
            reject_remote(p)
            enforce_roots(Path(p), f"DOC_TO_MD_{kind.upper()}_ROOTS", kind)
        write_inventory(Path(args.source).expanduser(), Path(args.output).expanduser())
    except (OSError, ValueError, RuntimeError, fitz.mupdf.FzErrorBase) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    main()
