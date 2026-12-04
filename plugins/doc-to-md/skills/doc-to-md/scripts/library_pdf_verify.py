"""Verify the rendered transcript against a page-by-page review of a trusted local PDF."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import unquote, urlsplit

import pymupdf

from library_pdf_render import inspect_markdown
from library_pdf_source import compare_image, file_signature, unrotated_bounds
from mdown_book import enforce_roots


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def normalized(text):
    return " ".join(text.split())


def new_json(path, data):
    encoded = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if path is None:
        sys.stdout.write(encoded)
        return
    # An evidence path can collide with an input, a linked asset or an older decision.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as tmp:
        temporary = Path(tmp.name)
        try:
            tmp.write(encoded)
            tmp.flush()
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def rectangle(page, values):
    if not isinstance(values, list) or len(values) != 4 or any(
        type(v) not in (float, int) or not math.isfinite(v) for v in values
    ):
        raise ValueError("expected four finite PDF coordinates")
    rect = pymupdf.Rect(values)
    if rect.is_empty or not unrotated_bounds(page).contains(rect):
        raise ValueError("rectangle outside the unrotated visible page")
    return rect


def table_errors(page, expected, observed, spans):
    if len(expected) != len(observed):
        yield f"expected {len(expected)} tables, rendered {len(observed)}"
    for i, (table, actual_rows) in enumerate(zip(expected, observed), 1):
        actual_spans = next((item["spans"] for item in spans if item["table"] == i - 1), [])
        if actual_spans != table.get("spans", []):
            yield f"table {i}: merged cell layout differs from the source roster"
        rows = table["rows"]
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"table {i} requires its source rows")
        if len(rows) != len(actual_rows):
            yield f"table {i}: expected {len(rows)} rows, rendered {len(actual_rows)}"
        for j, (row, actual) in enumerate(zip(rows, actual_rows), 1):
            if not isinstance(row, list) or not row:
                raise ValueError(f"table {i} row {j} requires its source cells")
            if len(row) != len(actual):
                yield f"table {i} row {j}: expected {len(row)} cells, rendered {len(actual)}"
            for k, (cell, output) in enumerate(zip(row, actual), 1):
                where = f"table {i} row {j} column {k}"
                rect = rectangle(page, cell["rect"])
                wanted = normalized(cell["text"])
                if normalized(output) != wanted:
                    yield f"{where}: rendered text differs from the expected cell"
                if "visual_reading" in cell:
                    # The source may consist entirely of pixels, or a PDF text layer
                    # may order the lines differently. Keep the reviewer’s evidence.
                    if not isinstance(cell["visual_reading"], str) or not cell["visual_reading"].strip():
                        raise ValueError(f"{where}: describe the visual reading in words")
                elif normalized(page.get_textbox(rect)) != wanted:
                    yield f"{where}: source rectangle text differs; inspect the printed region"


def local_asset(markdown, url):
    parts = urlsplit(url)
    if parts.scheme or parts.netloc or not parts.path or Path(unquote(parts.path)).is_absolute():
        raise ValueError(f"expected a bundle-relative image, got {url!r}")
    path = markdown.parent / unquote(parts.path)
    enforce_roots(path, "DOC_TO_MD_INPUT_ROOTS", "asset")
    return path


def source_has_content(page):
    if page.get_text().strip():
        return True
    # Empty text layers also occur on scans and vector diagrams. Check the
    # displayed page, including its background, only when the transcript is empty.
    scale = min(1.0, 512 / max(page.rect.width, page.rect.height))
    pixels = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY, alpha=False)
    return min(pixels.samples, default=255) < 250


def table_cell_for_figure(page, figure, bounds, observed):
    if "table_cell" in figure:
        address = figure["table_cell"]
        if address is None:
            return None, None
        if (not isinstance(address, list) or len(address) != 3
                or any(type(index) is not int or index < 0 for index in address)
                or tuple(address) not in bounds):
            raise ValueError("figure table_cell must identify a declared table, row and cell")
        return address, None

    region = rectangle(page, figure["rect"])
    matches = [address for address, rect in bounds.items() if rect.contains(region)]
    if len(matches) == 1:
        return list(matches[0]), None
    if matches or observed is not None:
        return None, "specify the source table cell or declare the figure outside the table"
    return None, None


def verify(source, markdown, plan_path, renderer):
    inputs = {path: file_signature(path) for path in (source, markdown, plan_path)}
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    source_hash = digest(source)
    if plan["source_sha256"] != source_hash:
        raise ValueError("review plan belongs to another source PDF")
    markdown = markdown.resolve()  # The renderer resolves bundle links from this directory.
    rendered = inspect_markdown(markdown, renderer=renderer, context_chars=None)
    errors = list(rendered["errors"])
    limitations, comparisons, assets = list(rendered.get("limitations", [])), [], {}
    preamble = rendered["pages"].get(0)
    if preamble and (preamble["images"] or preamble["tables"]):
        limitations.append("Figures or tables before the first page anchor require visual review")
    with pymupdf.open(source) as pdf:
        if not pdf.is_pdf or pdf.needs_pass or not len(pdf):
            raise ValueError("expected a readable, unlocked PDF with at least one page")
        entries = plan["pages"]
        numbers = list(range(1, len(pdf) + 1))
        if (not isinstance(entries, list) or any(type(entry["page"]) is not int for entry in entries)
                or [entry["page"] for entry in entries] != numbers):
            raise ValueError("plan must account for each source page once, in PDF order")
        if [n for n in rendered["pages"] if n != 0] != numbers:
            errors.append("rendered page anchors must cover the source PDF in order")
        for page, entry in zip(pdf, entries):
            n = entry["page"]
            review = entry["review"]
            if review not in ("checked", "limited", "pending"):
                raise ValueError(f"page {n}: unknown review state {review!r}")
            if review != "checked":
                if review == "limited" and not entry.get("note", "").strip():
                    raise ValueError(f"page {n}: describe the limitation")
                limitations.append(f"page {n}: {review}: {entry.get('note', '')}".rstrip())
            if not isinstance(entry["figures"], list) or not isinstance(entry["tables"], list):
                raise ValueError(f"page {n}: figures and tables must be arrays")
            output = rendered["pages"].get(n)
            if output is None or review == "pending":
                continue
            if not (output["text"] or output["images"] or output["tables"]) and source_has_content(page):
                errors.append(f"page {n}: empty transcript for a nonblank source page")
            for message in table_errors(page, entry["tables"], output["tables"], output["table_spans"]):
                errors.append(f"page {n}: {message}")
            expected, actual = entry["figures"], output["images"]
            if [x["src"] for x in expected] != [x["src"] for x in actual]:
                errors.append(f"page {n}: rendered figures differ from source roster or order")
            cell_bounds = {(t, r, c): rectangle(page, cell["rect"])
                           for t, table in enumerate(entry["tables"])
                           for r, row in enumerate(table["rows"])
                           for c, cell in enumerate(row)} if expected else {}
            for ix, (fig, img) in enumerate(zip(expected, actual), 1):
                where = f"page {n} figure {ix}"
                observed_cell = img.get("table_cell")
                wanted_cell, note = table_cell_for_figure(page, fig, cell_bounds, observed_cell)
                if note:
                    limitations.append(f"{where}: {note}")
                elif observed_cell != wanted_cell:
                    errors.append(f"{where}: expected table cell {wanted_cell}, rendered {observed_cell}")
                if img.get("alternatives"):
                    limitations.append(f"{where}: the viewer can choose a different preview from srcset")
                if not img["visible"]:
                    limitations.append(f"{where}: illustration is hidden in the initial view")
                if not (fig.get("text_before") or fig.get("text_after") or fig.get("visual_placement", "").strip()):
                    limitations.append(f"{where}: supply adjacent text or describe an isolated illustration")
                for key, side in (("text_before", "before"), ("text_after", "after")):
                    if key in fig:
                        text = normalized(img[side])
                        anchor = normalized(fig[key])
                        matches = text.endswith(anchor) if side == "before" else text.startswith(anchor)
                        if not anchor or not matches:
                            errors.append(f"{where}: {key} does not match adjacent rendered text")
                        neighbor_cell = img.get(f"{side}_cell")
                        if neighbor_cell is not None and observed_cell is not None and neighbor_cell != observed_cell:
                            limitations.append(f"{where}: {key} belongs to a different table cell; inspect the layout")
                target = fig.get("target")
                if img["href"] != (target["href"] if target else None):
                    errors.append(f"{where}: unexpected full-size link {img['href']!r}")
                if rendered.get("base_href"):
                    # Bundle-relative URLs no longer identify files beside the Markdown.
                    # The renderer records this limitation for the whole document.
                    continue
                checks = [("inline", img["src"], fig["rect"])]
                if target and img["href"] == target["href"]:
                    if "rect" in target:
                        checks.append(("full-size", img["href"], target["rect"]))
                    else:
                        # A local link to the actual source page can serve as enlargement.
                        try:
                            linked = local_asset(markdown, img["href"])
                        except ValueError:
                            linked = None
                        if linked is None or not linked.is_file() or urlsplit(img["href"]).fragment != f"page={n}":
                            errors.append(f"{where}: enlargement must link to page {n} of the source PDF")
                        else:
                            inputs.setdefault(linked, file_signature(linked))
                            if img["href"] not in assets:
                                assets[img["href"]] = source_hash if linked.samefile(source) else digest(linked)
                            if assets[img["href"]] != source_hash:
                                errors.append(f"{where}: enlargement points to a different PDF")
                for role, url, bounds in checks:
                    rectangle(page, bounds)
                    if not url and img.get("alternatives") and role == "inline":
                        continue
                    try:
                        asset = local_asset(markdown, url)
                    except ValueError:
                        limitations.append(f"{where}: {role} does not name a bundle-relative file")
                        continue
                    if not asset.is_file():
                        errors.append(f"{where}: missing {role} asset {url!r}")
                        continue
                    if url not in assets:
                        inputs.setdefault(asset, file_signature(asset))
                        assets[url] = digest(asset)
                    match = compare_image(page, bounds, asset)
                    comparisons.append(dict(page=n, figure=ix, role=role, asset=url, **match))
                    if match["status"] == "fail":
                        errors.append(f"{where}: {role} image differs from its PDF region")
                    elif match["status"] != "pass":
                        limitations.append(f"{where}: {role} image needs visual review")
    markdown_hash, plan_hash = digest(markdown), digest(plan_path)
    if any(file_signature(path) != signature for path, signature in inputs.items()):
        raise ValueError("an input or checked image changed during verification; rerun on a stable bundle")
    status = "fail" if errors else "review" if limitations else "pass"
    return {"status": status, "source_sha256": source_hash, "markdown_sha256": markdown_hash,
            "plan_sha256": plan_hash, "asset_sha256": assets, "source_pages": len(entries),
            "comparisons": comparisons, "errors": errors, "limitations": limitations, "warnings": rendered["warnings"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    init = actions.add_parser("init", help="start a pending review roster from the source PDF")
    check = actions.add_parser("verify", help="compare a reconstructed Markdown bundle with its reviewed roster")
    for command in (init, check):
        command.add_argument("source", type=Path)
        command.add_argument("-o", "--output", type=Path, help="write a new JSON file (default: stdout)")
    check.add_argument("markdown", type=Path)
    check.add_argument("plan", type=Path)
    check.add_argument("--renderer", default="pandoc", help="path to a Pandoc executable")
    args = parser.parse_args()
    try:
        for path in (args.source, getattr(args, "markdown", None), getattr(args, "plan", None)):
            if path is not None:
                enforce_roots(path, "DOC_TO_MD_INPUT_ROOTS", "input")
        if args.output is not None:
            enforce_roots(args.output, "DOC_TO_MD_OUTPUT_ROOTS", "output")
        if args.action == "init":
            with pymupdf.open(args.source) as pdf:
                if not pdf.is_pdf or pdf.needs_pass or not len(pdf):
                    raise ValueError("expected a readable, unlocked PDF with at least one page")
                data = {"source_sha256": digest(args.source), "pages": [
                    {"page": n, "review": "pending", "figures": [], "tables": []}
                    for n in range(1, len(pdf) + 1)]}
        else:
            data = verify(args.source, args.markdown, args.plan, args.renderer)
        new_json(args.output, data)
        return 0 if data.get("status", "pass") == "pass" else 1
    except (OSError, KeyError, TypeError, AttributeError, ValueError, RuntimeError) as exc:
        print(f"library_pdf_verify: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
