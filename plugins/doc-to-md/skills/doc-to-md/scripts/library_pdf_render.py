#!/usr/bin/env python3
"""Inspect the rendered GFM of a local, page-anchored PDF transcript."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from mdown_book import enforce_roots

PAGE_ID = re.compile(r"pdf-(?:page-)?([0-9]+)\Z")
VOID = set("area base br col embed hr img input link meta param source track wbr".split())
BLOCK = set(
    "address article aside blockquote br caption dd details div dl dt figcaption figure footer "
    "h1 h2 h3 h4 h5 h6 header hr li main ol p pre section summary table td th tr ul".split()
)
OMIT = {"head", "style", "script", "template"}
MARKDOWN = {".md", ".markdown", ".mdown", ".mkd"}
HTML = {".htm", ".html", ".xhtml", ".svg"}
CONTEXT_CHARS = 320
IMPLIED_END = {
    "td": ({"td", "th"}, {"tr", "table"}),
    "th": ({"td", "th"}, {"tr", "table"}),
    "tr": ({"tr"}, {"table"}),
    "li": ({"li"}, {"ul", "ol"}),
}


@dataclass
class Element:
    tag: str
    attrs: dict[str, str]
    children: list[Element | str] = field(default_factory=list)


class Document(HTMLParser):
    """Build a small tree, retaining the order of inline text and images."""

    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self.root = Element("", {})
        self.stack = [self.root]
        self.anchors: Counter[str] = Counter()
        self.base_href = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        # HTML permits omission of some end tags in raw lists and tables.
        if tag in {"thead", "tbody", "tfoot"}:
            for i in range(len(self.stack) - 1, 0, -1):
                if self.stack[i].tag == "table":
                    del self.stack[i + 1:]
                    break
        elif tag in IMPLIED_END:
            closers, stop = IMPLIED_END[tag]
            for i in range(len(self.stack) - 1, 0, -1):
                if self.stack[i].tag in stop:
                    break
                if self.stack[i].tag in closers:
                    del self.stack[i:]
                    break
        node = Element(tag, {key: value or "" for key, value in attrs})
        self.stack[-1].children.append(node)
        if not any(parent.tag == "template" for parent in self.stack):
            self.anchors.update(anchor_names(node))
            if node.tag == "base" and "href" in node.attrs and self.base_href is None:
                self.base_href = node.attrs["href"]
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def anchor_names(node):
    names = [node.attrs.get("id")]
    if node.tag == "a":
        names.append(node.attrs.get("name"))
    return list(dict.fromkeys(value for value in names if value))


def normalized(text):
    return " ".join(text.split())


def hidden(node):
    return (node.tag in OMIT or "hidden" in node.attrs
            or re.search(r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\b",
                         node.attrs.get("style", ""), re.I) is not None)


def first_summary(node):
    return next((c for c in node.children if isinstance(c, Element) and c.tag == "summary"), None)


def element_text(node, *, expanded=True):
    """Read accessible cell text or just its initial presentation; never use alt."""
    pieces = []

    def collect(item):
        if isinstance(item, str):
            pieces.append(item)
        elif not hidden(item):
            if item.tag in BLOCK:
                pieces.append(" ")
            if item.tag == "details" and "open" not in item.attrs and not expanded:
                summary = first_summary(item)
                if summary is not None:
                    collect(summary)
            else:
                for child in item.children:
                    collect(child)
            if item.tag in BLOCK:
                pieces.append(" ")

    collect(node)
    return normalized("".join(pieces))


def table_cells(table):
    """Return the actual cells of each row. A nested table gets its own report."""
    rows = []
    spans = []
    locations = {}
    expandable = []

    def find_rows(parent):
        for item in parent.children:
            if not isinstance(item, Element) or item.tag == "table" or hidden(item):
                continue
            if item.tag != "tr":
                find_rows(item)
                continue
            cells = [c for c in item.children if isinstance(c, Element) and c.tag in {"td", "th"} and not hidden(c)]
            rows.append([element_text(cell) for cell in cells])
            for index, cell in enumerate(cells):
                position = (len(rows) - 1, index)
                locations[id(cell)] = position
                if rows[-1][index] != element_text(cell, expanded=False):
                    expandable.append(position)
                if "rowspan" in cell.attrs or "colspan" in cell.attrs:
                    spans.append({"row": len(rows) - 1, "cell": index, "rowspan": cell.attrs.get("rowspan", "1"),
                                  "colspan": cell.attrs.get("colspan", "1")})

    find_rows(table)
    return rows, spans, locations, expandable


def render_document(path, renderer):
    try:
        source = path.read_text(encoding="utf-8")
        result = subprocess.run(
            [str(renderer), "-f", "gfm", "-t", "html5", "--wrap=none"],
            input=source, capture_output=True, encoding="utf-8", check=False,
        )
    except FileNotFoundError as exc:
        if exc.filename == str(renderer):
            raise ValueError(f"GFM renderer {renderer!s} was not found. Install Pandoc or pass --renderer /path/to/pandoc.") from exc
        raise
    if result.returncode:
        raise ValueError(f"GFM rendering failed for {path} (exit {result.returncode}): {result.stderr.strip()}")
    return Document(result.stdout)


def srcset_urls(value):
    # URL tokens may contain commas (notably data URLs). Descriptors end at a
    # comma. A trailing comma on the URL itself separates bare candidates.
    pos = 0
    for_url = re.compile(r"[^\s]+")
    while pos < len(value):
        if value[pos].isspace() or value[pos] == ",":
            pos += 1
            continue
        token = for_url.match(value, pos)
        url = token[0]
        yield url.rstrip(",")
        pos = token.end()
        if not url.endswith(","):
            comma = value.find(",", pos)
            pos = len(value) if comma < 0 else comma + 1


def references(node):
    for key in ("href", "src", "poster", "xlink:href"):
        if key in node.attrs:
            yield key, node.attrs[key]
    if node.tag == "object" and "data" in node.attrs:
        yield "data", node.attrs["data"]
    if node.tag in {"img", "source", "link"}:
        for attr in ("srcset", "imagesrcset"):
            if attr in node.attrs:
                for url in srcset_urls(node.attrs[attr]):
                    yield attr, url


def new_page():
    return {"images": [], "tables": [], "table_spans": [], "text": "", "visible_text": ""}


@dataclass(frozen=True)
class ReadingContext:
    visible: bool = True
    accessible: bool = True
    href: str | None = None
    inert: bool = False
    table_cell: list[int] | None = None
    figure: int | None = None
    caption_owner: int | None = None
    picture_sources: tuple[str, ...] = ()


class PageReader:
    def __init__(self, document, report, context_chars):
        self.report = report
        self.context_chars = context_chars
        self.page = 0
        self.markers = set()
        self.events = {}
        self.cell_locations = {}
        self.figure_captions = {}
        self.image_figures = {}
        self.walk(document.root, ReadingContext())
        self.finish()

    def facts(self):
        return self.report["pages"].setdefault(self.page, new_page())

    def add(self, kind, value, context):
        self.events.setdefault(self.page, []).append((kind, value, context))

    def record_table(self, node, context):
        rows, spans, locations, expandable = table_cells(node)
        facts = self.facts()
        index = len(facts["tables"])
        for identity, (row, column) in locations.items():
            self.cell_locations[identity] = [index, row, column]
        facts["tables"].append(rows)
        if spans:
            facts["table_spans"].append({"table": index, "spans": spans})
        if not context.visible:
            self.report["limitations"].append(f"Page {self.page} table {index + 1} is inside closed details")
        elif expandable:
            positions = ", ".join(f"({r + 1}, {c + 1})" for r, c in expandable)
            self.report["limitations"].append(f"Page {self.page} table {index + 1}: cells {positions} contain collapsed text")

    def record_image(self, node, context):
        src = node.attrs.get("src", "")
        candidates = [*context.picture_sources, *srcset_urls(node.attrs.get("srcset", ""))]
        image = {"src": src, "href": None if context.inert else context.href, "alt": node.attrs.get("alt", ""),
                 "alternatives": list(dict.fromkeys(url for url in candidates if url and url != src)),
                 "table_cell": context.table_cell, "caption": self.figure_captions.get(context.figure, "") if context.visible else "",
                 "visible": context.visible, "before": "", "before_cell": None, "after": "", "after_cell": None}
        self.facts()["images"].append(image)
        self.image_figures[id(image)] = context.figure
        self.add("image", image, context)
        if not src and not image["alternatives"]:
            self.report["errors"].append(f"Page {self.page}: rendered img has no source")
        if node.attrs.get("usemap") or "ismap" in node.attrs:
            self.report["limitations"].append(f"Page {self.page}: image map on {src!r} requires checking individual click targets")

    def walk(self, node, context):
        if isinstance(node, str):
            if context.accessible:
                self.add("text", node, context)
            return

        if context.accessible and hidden(node):
            context = replace(context, accessible=False, visible=False)
        for name in anchor_names(node):
            match = PAGE_ID.fullmatch(name)
            if match:
                if not context.visible:
                    self.report["errors"].append(f"PDF page anchor {name!r} is hidden in the initial view")
                    break
                self.page = int(match[1])
                if self.page <= 0 or self.page in self.markers:
                    self.report["errors"].append(f"Invalid or repeated PDF page anchor: {name}")
                self.markers.add(self.page)
                self.facts()
                break
        for attr, url in references(node):
            if node.tag != "base":  # An HTML base establishes resolution; it is not a navigation target.
                self.report["links"].append({"page": self.page, "tag": node.tag, "attribute": attr,
                                             "url": url})
        if node.tag == "template":
            return  # Its contents are detached from the rendered document.
        if not context.accessible:
            for child in node.children:
                if isinstance(child, Element):
                    self.walk(child, context)
            return

        if "inert" in node.attrs:
            context = replace(context, inert=True)
        if node.tag == "a":
            context = replace(context, href=node.attrs.get("href"))
        if node.tag == "figure":
            self.figure_captions[id(node)] = " ".join(element_text(c, expanded=False) for c in node.children
                                                       if isinstance(c, Element) and c.tag == "figcaption").strip()
            context = replace(context, figure=id(node), caption_owner=None)
        if node.tag == "figcaption":
            context = replace(context, caption_owner=context.figure)
        if node.tag == "table":
            self.record_table(node, context)
            context = replace(context, table_cell=None)
        if id(node) in self.cell_locations:
            context = replace(context, table_cell=self.cell_locations[id(node)])
        if node.tag in BLOCK:
            self.add("break", "", context)
        if node.tag == "img":
            self.record_image(node, context)

        collapsed = node.tag == "details" and "open" not in node.attrs
        summary = first_summary(node) if collapsed else None
        sources = []
        for child in node.children:
            child_context = context
            if collapsed and child is not summary:
                child_context = replace(context, visible=False)
            if node.tag == "picture" and isinstance(child, Element):
                if child.tag == "source":
                    sources.extend(srcset_urls(child.attrs.get("srcset", "")))
                elif child.tag == "img":
                    child_context = replace(child_context, picture_sources=tuple(sources))
            self.walk(child, child_context)
        if node.tag in BLOCK:
            self.add("break", "", context)

    def finish(self):
        for page, events in self.events.items():
            all_text, visible_chunks, chunk = [], [], []
            chunk_location = (None, None)

            def flush():
                value = normalized("".join(chunk))
                if value:
                    visible_chunks.append((value, *chunk_location))
                chunk.clear()

            for kind, value, context in events:
                if kind == "text":
                    all_text.append(value)
                    if context.visible:
                        location = context.table_cell, context.caption_owner
                        if location != chunk_location:
                            flush()
                            chunk_location = location
                        chunk.append(value)
                else:
                    all_text.append(" ")
                    if context.visible:
                        flush()
                        if kind == "image":
                            visible_chunks.append((value, context.table_cell, context.caption_owner))
            flush()
            text = normalized("".join(all_text))
            if not text and page not in self.report["pages"]:
                continue
            facts = self.report["pages"].setdefault(page, new_page())
            facts["text"] = text
            facts["visible_text"] = " ".join(c for c, _, _ in visible_chunks if isinstance(c, str))
            for i, (item, _, _) in enumerate(visible_chunks):
                if not isinstance(item, dict):
                    continue
                for side, neighbor in (("before", i - 1), ("after", i + 1)):
                    if not 0 <= neighbor < len(visible_chunks):
                        continue
                    adjacent, cell, caption_owner = visible_chunks[neighbor]
                    if not isinstance(adjacent, str) or caption_owner not in (None, self.image_figures[id(item)]):
                        continue
                    if self.context_chars is None:
                        item[side] = adjacent
                    else:
                        limit = self.context_chars
                        item[side] = adjacent[-limit:] if side == "before" else adjacent[:limit]
                    item[side + "_cell"] = cell
        if 0 in self.report["pages"]:
            self.report["warnings"].append("Page 0 contains rendered content outside a PDF page anchor.")
        if not self.markers:
            self.report["warnings"].append("No pdf-N or pdf-page-N anchor was rendered.")


def check_links(report, path, doc, renderer):
    anchor_cache = {path: doc.anchors}
    for ref in report["links"]:
        url = ref["url"].strip()
        label = f"Page {ref['page']}: {ref['tag']} {ref['attribute']}={url!r}"
        try:
            parts = urlsplit(url)
            if doc.base_href and not parts.scheme:
                continue  # The reader has no browsing context for document-level rebasing.
            local_scheme = parts.scheme in {"", "file"}
            local_host = not parts.netloc or (parts.scheme == "file" and parts.netloc.lower() == "localhost")
            if not local_scheme or not local_host:
                continue  # Never fetch network or inline resources.
            target = (path.parent / unquote(parts.path)).resolve() if parts.path else path
            enforce_roots(target, "DOC_TO_MD_INPUT_ROOTS", "linked local target")
            fragment = unquote(parts.fragment).split(":~:", 1)[0]
            if not target.exists():
                report["errors"].append(f"{label}: missing local target {target}")
                continue
            if not url and ref["attribute"] in {"src", "poster", "data"}:
                report["errors"].append(f"{label}: empty resource URL")
                continue
            if target.is_dir() and ref["attribute"] in {"src", "poster", "srcset", "data"}:
                report["errors"].append(f"{label}: expected a file, found a directory")
                continue
            if not fragment:
                continue
            suffix = target.suffix.lower()
            if target == path or suffix in MARKDOWN | HTML:
                if target not in anchor_cache:
                    other = render_document(target, renderer) if suffix in MARKDOWN else Document(target.read_text(encoding="utf-8"))
                    anchor_cache[target] = other.anchors
                if fragment not in anchor_cache[target] and not (fragment.lower() == "top" and suffix != ".svg"):
                    report["errors"].append(f"{label}: anchor {fragment!r} not found in {target}")
                elif target != path and anchor_cache[target][fragment] > 1:
                    report["errors"].append(f"{label}: anchor {fragment!r} is ambiguous in {target}")
            elif suffix == ".pdf" and re.search(r"(?:^|&)page=", fragment, re.I):
                for param in fragment.split("&"):
                    if param.lower().startswith("page=") and not re.fullmatch(r"page=0*[1-9][0-9]*", param, re.I):
                        report["errors"].append(f"{label}: invalid PDF page number")
        except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
            report["errors"].append(f"{label}: {exc}")


def inspect_markdown(markdown_path, *, renderer="pandoc", context_chars=CONTEXT_CHARS):
    """Inspect local GFM. Page keys are integers; zero denotes unanchored content.

    text includes expandable text; visible_text and image neighbors use the
    default (closed) presentation. Neighbors stop at another image or page.
    context_chars=None keeps complete adjacent blocks for exact comparisons.
    PDF destination bounds and external resource contents are not inspected.
    """
    report = {"pages": {}, "errors": [], "warnings": [], "links": [], "limitations": []}
    try:
        if context_chars is not None and (type(context_chars) is not int or context_chars < 1):
            raise ValueError("context_chars must be a positive integer or None")
        path = Path(markdown_path).resolve()
        enforce_roots(path, "DOC_TO_MD_INPUT_ROOTS", "Markdown input")
        document = render_document(path, renderer)
    except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
        report["errors"].append(str(exc))
        return report
    for name, count in document.anchors.items():
        if count > 1:
            report["errors"].append(f"Duplicate rendered anchor: {name!r}")
    if document.base_href:
        report["base_href"] = document.base_href
        report["limitations"].append(f"HTML base href={document.base_href!r} changes relative targets; inspect them in the intended reader")
    PageReader(document, report, context_chars)
    check_links(report, path, document, renderer)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("markdown", type=Path)
    parser.add_argument("-o", "--output", type=Path, help="write a new JSON file (default: stdout)")
    parser.add_argument("--renderer", default="pandoc", help="Pandoc executable")
    args = parser.parse_args()
    report = inspect_markdown(args.markdown, renderer=args.renderer)
    data = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        try:
            enforce_roots(args.output, "DOC_TO_MD_OUTPUT_ROOTS", "output")
            with args.output.open("x", encoding="utf-8") as out:
                out.write(data)
        except OSError as exc:
            parser.exit(2, f"{parser.prog}: {exc}\n")
    else:
        sys.stdout.write(data)
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
