"""Text out of documents, and text cut into passages the model can embed.

Office formats are read straight from their zip containers with the standard
library, so there is no office suite behind this. Every reader returns a list
of `Part`s: a stretch of text with the place it came from (a page, a slide, a
sheet), which later becomes the location a search result opens at.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import subprocess
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from xml.etree import ElementTree

from .rules import extension

PASSAGE_CHARS = 1600      # about 400 tokens of prose
PASSAGE_OVERLAP = 200
CODE_STRETCH_CHARS = 1800
LONGEST_LINE = 4000
MAX_MEMBER_BYTES = 64 << 20   # one XML part of an office file, uncompressed
MAX_TEXT_CHARS = 8_000_000    # a document's text past this is machine-made bulk
MAX_SHEET_ROWS = 5000


class ExtractError(Exception):
    """A file that could not be read; the message is shown to the user."""


@dataclass
class Part:
    text: str
    loc: float | None = None      # page, slide or sheet number, from 1
    label: str | None = None      # "page", "slide", "sheet"


@dataclass
class Document:
    parts: list[Part]
    title: str | None = None
    info: dict | None = None


# ── Passages ────────────────────────────────────────────────────────────────

_SPACES = re.compile(r"[ \t\f\v ]+")
_BLANK_LINES = re.compile(r"\n\s*\n+")
_SENTENCE_END = re.compile(r"(?<=[.!?。؟])\s+")


def clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _SPACES.sub(" ", text)
    return "\n".join(line.strip() for line in text.split("\n")).strip()


def _split_long(paragraph: str, limit: int) -> list[str]:
    pieces, current = [], ""
    for sentence in _SENTENCE_END.split(paragraph):
        while len(sentence) > limit:   # no sentence breaks: cut at a space
            cut = sentence.rfind(" ", limit // 2, limit)
            cut = cut if cut > 0 else limit
            if current:
                pieces.append(current)
                current = ""
            pieces.append(sentence[:cut])
            sentence = sentence[cut:].lstrip()
        if current and len(current) + 1 + len(sentence) > limit:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)
    return pieces


def passages(text: str, limit: int = PASSAGE_CHARS, overlap: int = PASSAGE_OVERLAP) -> list[str]:
    """Cuts prose into overlapping passages at paragraph, then sentence, boundaries."""
    text = clean(text)
    if not text:
        return []
    units: list[str] = []
    for paragraph in _BLANK_LINES.split(text):
        paragraph = paragraph.strip()
        if paragraph:
            units.extend(_split_long(paragraph, limit) if len(paragraph) > limit else [paragraph])
    out: list[str] = []
    current = ""
    for unit in units:
        if current and len(current) + 2 + len(unit) > limit:
            out.append(current)
            tail = current[-overlap:]
            # Start the overlap at a word, so no passage opens mid-word.
            space = tail.find(" ")
            tail = tail[space + 1:] if 0 <= space < len(tail) - 1 else ""
            current = f"{tail}\n\n{unit}" if tail and len(tail) + 2 + len(unit) <= limit else unit
        else:
            current = f"{current}\n\n{unit}" if current else unit
    if current:
        out.append(current)
    return out


def code_stretches(text: str, limit: int = CODE_STRETCH_CHARS) -> list[tuple[int, int, str]]:
    """Cuts source into stretches of whole lines: (first line, last line, text), lines from 1.

    A stretch ends where a new top-level definition is likely to begin (an
    unindented line after a blank one) once it is at least half full, so
    functions tend to stay in one piece.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    out: list[tuple[int, int, str]] = []
    start = 0
    size = 0
    boundary = None   # index of a line that would start a new stretch well
    index = 0
    while index < len(lines):
        line = lines[index][:LONGEST_LINE]
        lines[index] = line
        if size and size + len(line) + 1 > limit:
            cut = boundary if boundary is not None and boundary > start else index
            out.append((start + 1, cut, "\n".join(lines[start:cut])))
            start, boundary = cut, None
            size = sum(len(lines[i]) + 1 for i in range(start, index))
            continue
        size += len(line) + 1
        if (index > start and size > limit // 2 and line[:1] not in ("", " ", "\t", "}", ")", "]")
                and lines[index - 1].strip() == ""):
            boundary = index
        index += 1
    if start < len(lines):
        out.append((start + 1, len(lines), "\n".join(lines[start:])))
    return [(first, last, body) for first, last, body in out if body.strip()]


# ── Plain text and HTML ─────────────────────────────────────────────────────

def decode(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")


class _HTMLText(HTMLParser):
    BLOCKS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
              "blockquote", "pre", "table", "ul", "ol", "dt", "dd", "figcaption"}
    HIDDEN = {"script", "style", "noscript", "template", "svg", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.title: list[str] = []
        self.hidden = 0
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        elif tag in self.HIDDEN:
            self.hidden += 1
        if tag in self.BLOCKS:
            self.out.append("\n\n" if tag != "br" else "\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag in self.HIDDEN and self.hidden:
            self.hidden -= 1
        if tag in self.BLOCKS:
            self.out.append("\n\n")

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        elif not self.hidden:
            self.out.append(data)


def html_text(markup: str) -> tuple[str, str | None]:
    parser = _HTMLText()
    try:
        parser.feed(markup)
        parser.close()
    except Exception:   # malformed markup: keep what was read
        pass
    title = " ".join("".join(parser.title).split()) or None
    return "".join(parser.out), title


# ── Zip-based office formats ────────────────────────────────────────────────

def _member(archive: zipfile.ZipFile, name: str) -> bytes | None:
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_MEMBER_BYTES:
        raise ExtractError(f"{name} is too large to read ({info.file_size >> 20} MB)")
    return archive.read(info)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml(data: bytes) -> ElementTree.Element:
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise ExtractError(f"damaged XML: {error}") from None


def _numbered(names: list[str], pattern: str) -> list[str]:
    found = []
    for name in names:
        match = re.fullmatch(pattern, name)
        if match:
            found.append((int(match.group(1)), name))
    return [name for _, name in sorted(found)]


def _ooxml_paragraphs(root: ElementTree.Element, paragraph: str, text: str) -> str:
    out = []
    for node in root.iter():
        if _local(node.tag) != paragraph:
            continue
        pieces = []
        for child in node.iter():
            tag = _local(child.tag)
            if tag == text and child.text:
                pieces.append(child.text)
            elif tag in ("tab",):
                pieces.append("\t")
            elif tag in ("br", "cr"):
                pieces.append("\n")
        line = "".join(pieces).strip()
        if line:
            out.append(line)
    return "\n\n".join(out)


def _core_title(archive: zipfile.ZipFile) -> str | None:
    data = _member(archive, "docProps/core.xml")
    if not data:
        return None
    for node in _xml(data).iter():
        if _local(node.tag) == "title" and node.text and node.text.strip():
            return node.text.strip()
    return None


def read_docx(archive: zipfile.ZipFile) -> Document:
    data = _member(archive, "word/document.xml")
    if data is None:
        raise ExtractError("not a Word document (no word/document.xml)")
    return Document([Part(_ooxml_paragraphs(_xml(data), "p", "t"))], _core_title(archive))


def read_pptx(archive: zipfile.ZipFile) -> Document:
    names = archive.namelist()
    parts = []
    for number, name in enumerate(_numbered(names, r"ppt/slides/slide(\d+)\.xml"), 1):
        text = _ooxml_paragraphs(_xml(_member(archive, name) or b"<x/>"), "p", "t")
        slide_number = re.search(r"(\d+)\.xml$", name).group(1)
        notes = _member(archive, f"ppt/notesSlides/notesSlide{slide_number}.xml")
        if notes:
            note_text = _ooxml_paragraphs(_xml(notes), "p", "t")
            if note_text:
                text = f"{text}\n\nNotes: {note_text}"
        if text.strip():
            parts.append(Part(text, number, "slide"))
    return Document(parts, _core_title(archive))


def read_xlsx(archive: zipfile.ZipFile) -> Document:
    shared: list[str] = []
    data = _member(archive, "xl/sharedStrings.xml")
    if data:
        for item in _xml(data):
            shared.append("".join(node.text or "" for node in item.iter() if _local(node.tag) == "t"))
    sheet_names: list[str] = []
    workbook = _member(archive, "xl/workbook.xml")
    if workbook:
        sheet_names = [node.get("name") or "" for node in _xml(workbook).iter() if _local(node.tag) == "sheet"]
    parts = []
    for number, name in enumerate(_numbered(archive.namelist(), r"xl/worksheets/sheet(\d+)\.xml"), 1):
        rows = []
        for row in _xml(_member(archive, name) or b"<x/>").iter():
            if _local(row.tag) != "row":
                continue
            cells = []
            for cell in row:
                if _local(cell.tag) != "c":
                    continue
                kind = cell.get("t")
                value = next((node for node in cell if _local(node.tag) == "v"), None)
                if kind == "s" and value is not None and value.text:
                    try:
                        cells.append(shared[int(value.text)])
                    except (ValueError, IndexError):
                        pass
                elif kind == "inlineStr":
                    cells.append("".join(node.text or "" for node in cell.iter() if _local(node.tag) == "t"))
                elif value is not None and value.text:
                    cells.append(value.text)
            line = " | ".join(cell.strip() for cell in cells if cell and cell.strip())
            if line:
                rows.append(line)
            if len(rows) >= MAX_SHEET_ROWS:
                break
        if rows:
            title = sheet_names[number - 1] if number <= len(sheet_names) else f"Sheet {number}"
            parts.append(Part(f"{title}\n\n" + "\n".join(rows), number, "sheet"))
    return Document(parts, _core_title(archive))


def _odf_text(node: ElementTree.Element) -> str:
    """Text of an OpenDocument element, a paragraph or heading per line."""
    out: list[str] = []

    def paragraph(element: ElementTree.Element) -> str:
        pieces = [element.text or ""]
        for child in element:
            tag = _local(child.tag)
            if tag == "s":
                pieces.append(" " * int(child.get(next((k for k in child.attrib if k.endswith("}c")), ""), "1") or 1))
            elif tag == "tab":
                pieces.append("\t")
            elif tag == "line-break":
                pieces.append("\n")
            elif tag not in ("note", "annotation"):
                pieces.append(paragraph(child))
            pieces.append(child.tail or "")
        return "".join(pieces)

    def visit(element: ElementTree.Element) -> None:
        for child in element:
            if _local(child.tag) in ("p", "h"):
                line = paragraph(child).strip()
                if line:
                    out.append(line)
            else:
                visit(child)

    visit(node)
    return "\n\n".join(out)


def read_odf(archive: zipfile.ZipFile, ext: str) -> Document:
    data = _member(archive, "content.xml")
    if data is None:
        raise ExtractError("not an OpenDocument file (no content.xml)")
    root = _xml(data)
    title = None
    meta = _member(archive, "meta.xml")
    if meta:
        for node in _xml(meta).iter():
            if _local(node.tag) == "title" and node.text and node.text.strip():
                title = node.text.strip()
    if ext == "odp":
        pages = [node for node in root.iter() if _local(node.tag) == "page"]
        parts = [Part(_odf_text(page), number, "slide") for number, page in enumerate(pages, 1)]
        return Document([part for part in parts if part.text.strip()], title)
    if ext == "ods":
        parts = []
        tables = [node for node in root.iter() if _local(node.tag) == "table"]
        for number, table in enumerate(tables, 1):
            name = next((v for k, v in table.attrib.items() if k.endswith("}name")), f"Sheet {number}")
            rows = []
            for row in table.iter():
                if _local(row.tag) != "table-row":
                    continue
                # Empty cells may be "repeated" thousands of times; only text counts.
                cells = [_odf_text(cell).replace("\n\n", " ") for cell in row if _local(cell.tag) == "table-cell"]
                line = " | ".join(cell for cell in cells if cell)
                if line:
                    rows.append(line)
                if len(rows) >= MAX_SHEET_ROWS:
                    break
            if rows:
                parts.append(Part(f"{name}\n\n" + "\n".join(rows), number, "sheet"))
        return Document(parts, title)
    return Document([Part(_odf_text(root))], title)


def read_epub(archive: zipfile.ZipFile) -> Document:
    container = _member(archive, "META-INF/container.xml")
    if container is None:
        raise ExtractError("not an EPUB (no META-INF/container.xml)")
    package_path = next((node.get("full-path") for node in _xml(container).iter()
                         if _local(node.tag) == "rootfile" and node.get("full-path")), None)
    package = _member(archive, package_path) if package_path else None
    if package is None:
        raise ExtractError("EPUB has no package document")
    root = _xml(package)
    base = os.path.dirname(package_path)
    items = {node.get("id"): node.get("href") for node in root.iter() if _local(node.tag) == "item"}
    title = next((node.text.strip() for node in root.iter()
                  if _local(node.tag) == "title" and node.text and node.text.strip()), None)
    texts, total = [], 0
    for node in root.iter():
        if _local(node.tag) != "itemref":
            continue
        href = items.get(node.get("idref"))
        if not href:
            continue
        data = _member(archive, os.path.normpath(os.path.join(base, href.split("#")[0])).replace("\\", "/"))
        if data:
            text, _ = html_text(decode(data))
            texts.append(text)
            total += len(text)
            if total > MAX_TEXT_CHARS:
                break
    return Document([Part("\n\n".join(texts))], title)


# ── External tools ──────────────────────────────────────────────────────────

def run_tool(arguments: list[str], timeout: float = 300, limit: int = 256 << 20) -> bytes:
    """Runs a reader, returning its stdout. Raises ExtractError with its last words when it fails."""
    try:
        done = subprocess.run(arguments, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise ExtractError(f"{os.path.basename(arguments[0])} is not installed") from None
    except subprocess.TimeoutExpired:
        raise ExtractError(f"{os.path.basename(arguments[0])} took longer than {int(timeout)} s") from None
    if done.returncode != 0:
        words = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ExtractError(f"{os.path.basename(arguments[0])} failed: {words[-1][:300] if words else done.returncode}")
    return done.stdout[:limit]


def read_pdf(path: str, max_pages: int) -> Document:
    """A PDF's text, one part per page (poppler). Pages without text come back empty."""
    info = {}
    try:
        for line in run_tool(["pdfinfo", path], timeout=60).decode("utf-8", "replace").splitlines():
            key, _, value = line.partition(":")
            info[key.strip().lower()] = value.strip()
    except ExtractError as error:
        raise ExtractError(str(error).replace("pdfinfo failed: ", "")) from None
    pages = int(info.get("pages", "0") or 0)
    if pages <= 0:
        raise ExtractError("PDF has no pages")
    last = min(pages, max_pages)
    raw = run_tool(["pdftotext", "-enc", "UTF-8", "-f", "1", "-l", str(last), path, "-"], timeout=600)
    texts = raw.decode("utf-8", "replace").split("\f")
    parts = [Part(clean(texts[index]) if index < len(texts) else "", index + 1, "page") for index in range(last)]
    title = info.get("title") or None
    return Document(parts, title, {"pages": pages, **({"read_pages": last} if last < pages else {})})


def read_legacy(path: str, ext: str) -> Document:
    tool = {"doc": ["catdoc", "-w", "-d", "utf-8"], "ppt": ["catppt", "-d", "utf-8"],
            "xls": ["xls2csv", "-d", "utf-8"]}[ext]
    return Document([Part(run_tool([*tool, path]).decode("utf-8", "replace"))])


# ── Entry points ────────────────────────────────────────────────────────────

def read_document(path: str) -> Document:
    """Any document that is not a PDF."""
    ext = extension(os.path.basename(path))
    if ext in ("doc", "ppt", "xls"):
        return _trim(read_legacy(path, ext))
    if ext in ("docx", "pptx", "xlsx", "odt", "ods", "odp", "epub"):
        try:
            with zipfile.ZipFile(path) as archive:
                if ext == "docx":
                    return _trim(read_docx(archive))
                if ext == "pptx":
                    return _trim(read_pptx(archive))
                if ext == "xlsx":
                    return _trim(read_xlsx(archive))
                if ext == "epub":
                    return _trim(read_epub(archive))
                return _trim(read_odf(archive, ext))
        except zipfile.BadZipFile:
            raise ExtractError(f"damaged or encrypted .{ext} file") from None
    with open(path, "rb") as source:
        data = source.read()
    if ext == "rtf":
        from striprtf.striprtf import rtf_to_text
        return _trim(Document([Part(rtf_to_text(data.decode("latin-1"), errors="ignore"))]))
    text = decode(data)
    if ext in ("html", "htm", "xhtml"):
        body, title = html_text(text)
        return _trim(Document([Part(body)], title))
    if ext in ("csv", "tsv"):
        rows = []
        try:
            for row in csv.reader(io.StringIO(text), delimiter="\t" if ext == "tsv" else ","):
                line = " | ".join(cell.strip() for cell in row if cell.strip())
                if line:
                    rows.append(line)
                if len(rows) >= MAX_SHEET_ROWS:
                    break
        except csv.Error:
            rows = text.splitlines()[:MAX_SHEET_ROWS]
        return _trim(Document([Part("\n".join(rows))]))
    return _trim(Document([Part(text)]))


def _trim(document: Document) -> Document:
    total = 0
    kept = []
    for part in document.parts:
        if total >= MAX_TEXT_CHARS:
            break
        part.text = part.text[:MAX_TEXT_CHARS - total]
        total += len(part.text)
        kept.append(part)
    document.parts = kept
    return document


def read_notebook(text: str) -> str:
    """A Jupyter notebook's cells without their outputs."""
    try:
        notebook = json.loads(text)
    except ValueError:
        raise ExtractError("notebook is not valid JSON") from None
    out = []
    for cell in notebook.get("cells", []) if isinstance(notebook, dict) else []:
        source = cell.get("source", "")
        source = "".join(source) if isinstance(source, list) else str(source)
        if source.strip():
            out.append(source if cell.get("cell_type") == "code" else "\n".join(f"# {line}" for line in source.splitlines()))
    return "\n\n".join(out)
