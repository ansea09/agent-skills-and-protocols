# Workflow Profiles

This reference explains how to choose the `doc-to-md` conversion path for common public scenarios.

Workflow profiles are public method-selection guidance. They are not private
defaults. A user's private local policy may prefer one profile for their own
materials, but the public skill should still select the profile from the source
file, user request, and quality risk.

## Standard Local Document Profile

Use this profile when the input is a trusted local file and ordinary text extraction is expected to be sufficient.

Typical inputs:

- DOCX, PPTX, XLS, XLSX;
- simple EPUB files where reading-order text extraction is sufficient;
- HTML, CSV, JSON, XML, text-like files;
- ZIP archives containing supported local files;
- born-digital PDFs without scanned-page, image-heavy, or link-traceability concerns.

Not this profile:

- speech recordings, interviews, meetings, podcasts, voice notes, or other
  audio that requires ASR. Use the separate `speech-to-md` skill.

Command shape:

```bash
mdown input-file -o output-file.md
```

Verification:

```bash
wc -l output-file.md
du -h output-file.md
sed -n '1,80p' output-file.md
```

Run `mdown-doctor --output output-file.md` when the output is empty, tiny, malformed, or otherwise questionable.

## Multiple Copies of One Work

Use this profile when the user wants one transcript from two or more files of the same work. Keep separate extractions while comparing the copies. If the user requests separate transcripts, preserve that choice.

1. Match the title, edition or revision where available, then compare a passage shared by the copies. If the wording or chapter numbering points to different editions, preserve the distinction and identify which edition the transcript follows.
2. For each copy, check which chapters have body text. Compare the contents list with actual chapter openings, the last substantive passage and any requested back matter. Record the last printed page when visible, with its PDF page index or other locator if they differ. If an extraction ends early, inspect the source at that point to distinguish a truncated extraction from a truncated copy.
3. Compare the figures alongside the text. Check that numbered captions have their corresponding images, diagrams or tables and verify what is legible in them. One copy can supply cleaner prose while another supplies illustrations or reliable page boundaries.
4. Choose the base by verified coverage and reading quality. Align passages by headings and overlapping text, then fill specific gaps from a matching copy. Check both sides of each join for omissions or repetition. When a passage is present only as an image, first check the other copy for readable text. Use the [OCR profile](#textbook-audit--ocr-profile) for material that still needs recognition and check the result against the image. A passage absent from every copy remains a documented gap.
5. In the transcript, include a short source note identifying the base file, the chapters, page ranges or figures supplied by another copy, the source of the printed page numbers, and any OCR or unresolved gaps. Before delivery, reconcile the assembled chapters, ending and figures with the coverage found in the sources.

## EPUB LLM Textbook Bundle Profile

Use this profile when the input is a trusted local EPUB textbook and the output
will be used for LLM analysis rather than simple reading.

Typical triggers:

- image-heavy or diagram-heavy EPUB textbooks;
- important footnotes or endnotes;
- important internal links and table of contents;
- MathML, SVG, media, or formula images;
- complex tables;
- need for a portable bundle that works across Codex, Claude Code, and other
  local agent runtimes.

Command shape:

```bash
mdown-epub source.epub -o source-epub-bundle
```

Default reading route:

- start with `source-epub-bundle/LLM_README.md`;
- read `source-epub-bundle/content.md`;
- use `source-epub-bundle/toc.md` and `chapters/` for focused context;
- use `assets-index.md` and `audit.md` before answering visual, formula,
  MathML, SVG, media, or table-layout-sensitive questions.

This profile improves discoverability and traceability. It does not run OCR,
vision, remote fetches, JavaScript, DRM removal, or publication-quality layout
reconstruction.

This is a core runtime workflow because it uses the core pinned Python
environment. It remains a separate command and output contract, not the default
`mdown` path and not a separate hash-profile component.

## Illustrated PDF for a Library

For a reading copy of an illustrated book, preserve which example belongs to which revision, figure or caption. Use the [illustrated library PDF workflow](illustrated-library-pdf.md) after the source audit. The ordinary extraction and audit routes remain available for requests for plain text or an asset index.

## Textbook Audit + OCR Profile

Use this profile when the user is converting trusted local textbook-like PDFs or any PDF where silent quality loss would be costly.

Typical triggers:

- scanned PDFs;
- low-text pages;
- formula-heavy or diagram-heavy pages;
- embedded raster images;
- important links;
- mixed language OCR;
- uncertain extraction quality;
- need to report image, link, page, and warning evidence.

When the user has not specified whether OCR is needed and quality risk is
material, prefer audit-first: create the audit bundle, inspect warnings, then
run OCR only when evidence supports it. If the user already knows the PDF is
scanned and explicitly asks for OCR, the OCR step may come first, but preserve
the derived OCR PDF and report that the output is not source truth.

Default command sequence:

```bash
mdown-book source.pdf -o source-audit-bundle
```

Inspect:

- `source-audit-bundle/content.md`;
- `source-audit-bundle/audit.md`;
- `source-audit-bundle/conversion-report.md`;
- `source-audit-bundle/manifest.json`.

If OCR is needed, write an OCR PDF separately, then rerun the audit bundle:

```bash
mdown-ocrpdf scanned.pdf -o scanned-ocr.pdf
mdown-book scanned-ocr.pdf -o scanned-ocr-audit-bundle
```

For mixed-language OCR, choose a Tesseract language string that matches the detected or declared languages. For English/Russian material:

```bash
mdown-ocrpdf scanned.pdf -o scanned-ocr.pdf -l eng+rus
```

Use `-l eng+rus` only when English/Russian content is declared, detected, or plausible and the language packs are installed. Do not treat it as a universal default for all mixed-language documents.

## Preservation Rule

Do not delete failed conversions, OCR PDFs, audit bundles, extracted assets, or comparison artifacts unless the user explicitly asks to clean them.

Preserving these outputs supports:

- quality comparison before and after OCR;
- diagnosis of low-text or image-heavy pages;
- reproducibility of the conversion path;
- user review before destructive cleanup.

## Reporting Rule

For textbook/audit/OCR conversions, report:

- output paths;
- whether OCR was used;
- low-text page warnings;
- extracted image count;
- link count;
- major warnings from `conversion-report.md`;
- any missing OCR language packs or doctor failures.

For EPUB LLM textbook bundles, report:

- bundle path;
- `LLM_README.md` and `content.md` entrypoints;
- extracted asset count;
- link count;
- warnings from `audit.md` or `conversion-report.md`;
- whether visual/manual inspection is needed for images, MathML, SVG, media, or
  complex tables.
