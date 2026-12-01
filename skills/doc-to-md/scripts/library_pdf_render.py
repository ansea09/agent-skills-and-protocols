#!/usr/bin/env python3
"""Inspect the rendered GFM of a local, page-anchored PDF transcript."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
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
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        # HTML permits omission of some end tags in raw lists and tables.
        if tag in IMPLIED_END:
            closers, stop = IMPLIED_END[tag]
            for i in range(len(self.stack) - 1, 0, -1):
                if self.stack[i].tag in stop:
                    break
                if self.stack[i].tag in closers:
                    del self.stack[i:]
                    break
        node = Element(tag, {key: value or "" for key, value in attrs})
        self.stack[-1].children.append(node)
        self.anchors.update(anchor_names(node))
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


def element_text(node):
    """Return readable text, including expandable text but never an image's alt."""
    pieces = []

    def collect(item):
        if isinstance(item, str):
            pieces.append(item)
        elif not hidden(item):
            if item.tag in BLOCK:
                pieces.append(" ")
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
                if "rowspan" in cell.attrs or "colspan" in cell.attrs:
                    spans.append({"row": len(rows) - 1, "cell": index, "rowspan": cell.attrs.get("rowspan", "1"),
                                  "colspan": cell.attrs.get("colspan", "1")})

    find_rows(table)
    return rows, spans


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


class PageReader:
    def __init__(self, document, report):
        self.report = report
        self.page = 0
        self.markers = set()
        self.events = {}
        self.walk(document.root)
        self.finish()

    def facts(self):
        return self.report["pages"].setdefault(self.page, new_page())

    def add(self, kind, value="", visible=True):
        self.events.setdefault(self.page, []).append((kind, value, visible))

    def walk(self, node, href=None, caption="", visible=True, accessible=True):
        if isinstance(node, str):
            if accessible:
                self.add("text", node, visible)
            return
        for name in anchor_names(node):
            match = PAGE_ID.fullmatch(name)
            if match:
                self.page = int(match[1])
                if self.page <= 0 or self.page in self.markers:
                    self.report["errors"].append(f"Invalid or repeated PDF page anchor: {name}")
                self.markers.add(self.page)
                self.facts()
                break
        for attr, url in references(node):
            self.report["links"].append({"page": self.page, "tag": node.tag, "attribute": attr, "url": url})
        accessible = accessible and not hidden(node)
        if not accessible:
            for child in node.children:
                if isinstance(child, Element):
                    self.walk(child, accessible=False, visible=False)
            return
        if node.tag == "a":
            href = node.attrs.get("href")
        if node.tag == "figure":
            caption = " ".join(element_text(c) for c in node.children if isinstance(c, Element) and c.tag == "figcaption")
        if node.tag in BLOCK:
            self.add("break")
        if node.tag == "table":
            rows, spans = table_cells(node)
            facts = self.facts()
            facts["tables"].append(rows)
            if spans:
                facts["table_spans"].append({"table": len(facts["tables"]) - 1, "spans": spans})
        if node.tag == "img":
            image = {"src": node.attrs.get("src", ""), "href": href, "alt": node.attrs.get("alt", ""),
                     "caption": caption, "visible": visible, "before": "", "after": ""}
            self.facts()["images"].append(image)
            self.add("image", image, visible)
            if not image["src"] and not node.attrs.get("srcset"):
                self.report["errors"].append(f"Page {self.page}: rendered img has no source")
        collapsed = node.tag == "details" and "open" not in node.attrs
        for child in node.children:
            show = visible and (not collapsed or isinstance(child, Element) and child.tag == "summary")
            self.walk(child, href, caption, show, accessible)
        if node.tag in BLOCK:
            self.add("break")

    def finish(self):
        for page, events in self.events.items():
            all_text, visible_chunks, chunk = [], [], []

            def flush():
                value = normalized("".join(chunk))
                if value:
                    visible_chunks.append(value)
                chunk.clear()

            for kind, value, visible in events:
                if kind == "text":
                    all_text.append(value)
                    if visible:
                        chunk.append(value)
                else:
                    all_text.append(" ")
                    flush()
                    if kind == "image" and visible:
                        visible_chunks.append(value)
            flush()
            text = normalized("".join(all_text))
            if not text and page not in self.report["pages"]:
                continue
            facts = self.report["pages"].setdefault(page, new_page())
            facts["text"] = text
            facts["visible_text"] = " ".join(c for c in visible_chunks if isinstance(c, str))
            for i, item in enumerate(visible_chunks):
                if isinstance(item, dict):
                    if i and isinstance(visible_chunks[i - 1], str):
                        item["before"] = visible_chunks[i - 1][-CONTEXT_CHARS:]
                    if i + 1 < len(visible_chunks) and isinstance(visible_chunks[i + 1], str):
                        item["after"] = visible_chunks[i + 1][:CONTEXT_CHARS]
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


def inspect_markdown(markdown_path, *, renderer="pandoc"):
    """Inspect local GFM. Page keys are integers; zero denotes unanchored content.

    text includes expandable text; visible_text and image neighbors use the
    default (closed) presentation. Neighbors stop at another image or page.
    PDF destination bounds and external resource contents are not inspected.
    """
    report = {"pages": {}, "errors": [], "warnings": [], "links": []}
    try:
        path = Path(markdown_path).resolve()
        enforce_roots(path, "DOC_TO_MD_INPUT_ROOTS", "Markdown input")
        document = render_document(path, renderer)
    except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
        report["errors"].append(str(exc))
        return report
    for name, count in document.anchors.items():
        if count > 1:
            report["errors"].append(f"Duplicate rendered anchor: {name!r}")
    PageReader(document, report)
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
