"""Fetch a privacy policy (URL or local file), extract clean text, and snapshot it.

The extracted text is split into blocks (headings, paragraphs, list items) and
joined into one canonical string (blank lines between blocks, single newlines
between list items). Every later step, including
passage IDs and quote checks, refers to offsets in that string, so the snapshot
keeps the text, its SHA-256 hash and the raw bytes it came from.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import httpx
import trafilatura
from pydantic import BaseModel, Field
from pypdf import PdfReader

USER_AGENT = "ppauditor/0.1 (privacy policy research tool)"
MAX_BYTES = 10 * 1024 * 1024
BLOCK_SEPARATOR = "\n\n"

BlockKind = Literal["heading", "paragraph", "list_item"]


class IngestError(RuntimeError):
    """Raised when a policy cannot be fetched or yields no usable text."""


class Block(BaseModel):
    kind: BlockKind
    start: int
    end: int


class Snapshot(BaseModel):
    source: str
    fetched_at: str
    content_type: Literal["html", "pdf", "text"]
    raw_sha256: str
    text_sha256: str
    text: str
    blocks: list[Block]
    raw: bytes = Field(default=b"", exclude=True, repr=False)

    def block_text(self, block: Block) -> str:
        return self.text[block.start : block.end]


# --- Extraction ---------------------------------------------------------------

_BULLET_RE = re.compile(r"^\s*(?:[-*+•▪●◦–\u007f]|\d{1,2}[.)])\s+")
_TERMINAL = (".", ":", ";", "!", "?", ")", '"', "”")


def _clean_inline(text: str) -> str:
    text = text.replace("**", "").replace("__", "")
    return re.sub(r"\s+", " ", text).strip()


def _blocks_from_markdown(md: str) -> list[tuple[BlockKind, str]]:
    """Turn trafilatura's markdown output into (kind, text) blocks."""
    out: list[tuple[BlockKind, str]] = []
    table: list[str] = []

    def flush_table() -> None:
        if table:
            out.append(("paragraph", " ".join(table)))
            table.clear()

    for raw_line in md.splitlines():
        line = raw_line.strip()
        if line.startswith("|"):
            if not re.fullmatch(r"[|\s:-]+", line):  # skip |---| separator rows
                table.append(_clean_inline(line))
            continue
        flush_table()
        if not line:
            continue
        if line.startswith("#"):
            out.append(("heading", _clean_inline(line.lstrip("#"))))
        elif _BULLET_RE.match(line):
            out.append(("list_item", "- " + _clean_inline(_BULLET_RE.sub("", line))))
        else:
            out.append(("paragraph", _clean_inline(line)))
    flush_table()
    return [(k, t) for k, t in out if t and t != "-"]


def _blocks_from_lines(text: str) -> list[tuple[BlockKind, str]]:
    """Reflow hard-wrapped lines (PDF or plain text) into blocks.

    A line continues the previous block unless the previous line ended a sentence,
    the line is a bullet, or a blank line came between. A short line with no closing
    punctuation that starts a new block is treated as a heading.
    """
    out: list[list] = []  # [kind, text, open]
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            if out:
                out[-1][2] = False
            continue
        if _BULLET_RE.match(line):
            out.append(["list_item", "- " + _BULLET_RE.sub("", line), True])
        elif (
            out
            and out[-1][2]
            and not out[-1][1].endswith(_TERMINAL)
            and (out[-1][0] != "heading" or line[:1].islower())
        ):
            # A lowercase start after a guessed heading means the guess was a wrapped line.
            if out[-1][0] == "heading":
                out[-1][0] = "paragraph"
            prev = out[-1][1]
            if prev.endswith("-") and line[:1].islower():
                out[-1][1] = prev[:-1] + line
            else:
                out[-1][1] = prev + " " + line
        elif len(line) <= 80 and not line.endswith(_TERMINAL) and line[:1].isupper():
            out.append(["heading", line, True])
        else:
            out.append(["paragraph", line, True])
    return [(k, _clean_inline(t)) for k, t, _ in out if _clean_inline(t)]


def _extract_html(raw: bytes) -> list[tuple[BlockKind, str]]:
    md = trafilatura.extract(
        raw,
        output_format="markdown",
        include_formatting=True,
        include_tables=True,
        include_comments=False,
        favor_recall=True,
    )
    return _blocks_from_markdown(md or "")


def _extract_pdf(raw: bytes) -> list[tuple[BlockKind, str]]:
    reader = PdfReader(io.BytesIO(raw))
    pages = [page.extract_text() or "" for page in reader.pages]
    return _blocks_from_lines("\n\n".join(pages))


def _assemble(blocks: list[tuple[BlockKind, str]]) -> tuple[str, list[Block]]:
    parts: list[str] = []
    spans: list[Block] = []
    pos = 0
    prev_kind: BlockKind | None = None
    for kind, text in blocks:
        if parts:
            sep = "\n" if kind == prev_kind == "list_item" else BLOCK_SEPARATOR
            parts.append(sep)
            pos += len(sep)
        spans.append(Block(kind=kind, start=pos, end=pos + len(text)))
        parts.append(text)
        pos += len(text)
        prev_kind = kind
    return "".join(parts), spans


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _detect_type(raw: bytes, hint: str) -> Literal["html", "pdf", "text"]:
    hint = hint.lower()
    if raw[:5] == b"%PDF-" or "pdf" in hint:
        return "pdf"
    head = raw[:2048].lower()
    if "html" in hint or b"<html" in head or b"<!doctype html" in head:
        return "html"
    return "text"


def build_snapshot(raw: bytes, source: str, type_hint: str = "") -> Snapshot:
    """Extract text from raw bytes and return a hashed snapshot."""
    content_type = _detect_type(raw, type_hint)
    if content_type == "html":
        pairs = _extract_html(raw)
    elif content_type == "pdf":
        pairs = _extract_pdf(raw)
    else:
        pairs = _blocks_from_lines(raw.decode("utf-8", errors="replace"))
    text, blocks = _assemble(pairs)
    if not text.strip():
        raise IngestError(
            f"No text extracted from {source}. The page may need JavaScript or be a scanned PDF."
        )
    return Snapshot(
        source=source,
        fetched_at=datetime.now(UTC).isoformat(timespec="seconds"),
        content_type=content_type,
        raw_sha256=_sha256(raw),
        text_sha256=_sha256(text.encode("utf-8")),
        text=text,
        blocks=blocks,
        raw=raw,
    )


# --- Fetching -----------------------------------------------------------------


def _robots_allows(client: httpx.Client, url: str) -> bool:
    parts = urlsplit(url)
    robots_url = urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))
    try:
        resp = client.get(robots_url)
    except httpx.HTTPError:
        return True  # unreachable robots.txt: no stated rules
    if resp.status_code in (401, 403):
        return False
    if resp.status_code >= 400:
        return True
    parser = RobotFileParser()
    parser.parse(resp.text.splitlines())
    return parser.can_fetch(USER_AGENT, url)


def fetch_url(
    url: str, *, client: httpx.Client | None = None, respect_robots: bool = True
) -> Snapshot:
    """Download a policy page or PDF and return its snapshot."""
    if urlsplit(url).scheme not in ("http", "https"):
        raise IngestError(f"Not an http(s) URL: {url}")
    own_client = client is None
    client = client or httpx.Client(
        headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=30.0
    )
    try:
        if respect_robots and not _robots_allows(client, url):
            raise IngestError(f"robots.txt disallows fetching {url}")
        try:
            resp = client.get(url)
        except httpx.HTTPError as exc:
            raise IngestError(f"Could not fetch {url}: {exc}") from exc
        if resp.status_code >= 400:
            raise IngestError(f"Fetching {url} returned HTTP {resp.status_code}")
        raw = resp.content
        if len(raw) > MAX_BYTES:
            raise IngestError(f"{url} is larger than {MAX_BYTES // (1024 * 1024)} MB")
        return build_snapshot(raw, str(resp.url), resp.headers.get("content-type", ""))
    finally:
        if own_client:
            client.close()


def load_file(path: str | Path) -> Snapshot:
    """Build a snapshot from a local HTML, PDF or text file."""
    path = Path(path)
    raw = path.read_bytes()
    return build_snapshot(raw, str(path), path.suffix.lstrip("."))


def ingest(
    source: str, *, client: httpx.Client | None = None, respect_robots: bool = True
) -> Snapshot:
    """Fetch a URL or read a local file, whichever `source` is."""
    if urlsplit(source).scheme in ("http", "https"):
        return fetch_url(source, client=client, respect_robots=respect_robots)
    path = Path(source)
    if not path.is_file():
        raise IngestError(f"No such file: {source}")
    return load_file(path)


# --- Snapshot storage ---------------------------------------------------------


def save_snapshot(snapshot: Snapshot, root: str | Path) -> Path:
    """Write the snapshot to `root/<text hash prefix>/` and return that folder."""
    folder = Path(root) / snapshot.text_sha256[:16]
    folder.mkdir(parents=True, exist_ok=True)
    ext = {"html": "html", "pdf": "pdf", "text": "txt"}[snapshot.content_type]
    (folder / f"raw.{ext}").write_bytes(snapshot.raw)
    (folder / "text.txt").write_text(snapshot.text, encoding="utf-8")
    (folder / "snapshot.json").write_text(snapshot.model_dump_json(indent=2), encoding="utf-8")
    return folder


def load_snapshot(folder: str | Path) -> Snapshot:
    """Read a saved snapshot and check its text still matches the recorded hash."""
    data = json.loads((Path(folder) / "snapshot.json").read_text(encoding="utf-8"))
    snapshot = Snapshot.model_validate(data)
    raw_files = sorted(Path(folder).glob("raw.*"))
    if raw_files:
        snapshot.raw = raw_files[0].read_bytes()
    if _sha256(snapshot.text.encode("utf-8")) != snapshot.text_sha256:
        raise IngestError(f"Snapshot in {folder} does not match its recorded hash")
    return snapshot
