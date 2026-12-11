"""Split a snapshot's text into numbered passages (P1, P2, ...).

Each passage is an exact slice of the snapshot text, so a quote that Matilda
cites can be checked against `snapshot.text[start:end]` character for character.

Rules:
- A heading starts a new passage and stays with the block that follows it.
- A lead-in line ending in ':' keeps the list items that follow it.
- Other paragraphs are passages of their own.
- A paragraph longer than `max_chars` is cut at sentence ends.
"""

from __future__ import annotations

import re

from pydantic import BaseModel

from .ingest import Block, Snapshot

DEFAULT_MAX_CHARS = 1200

# A sentence ends with . ! or ? (optionally followed by a closing quote or bracket)
# and is followed by whitespace and an uppercase letter, digit or opening quote.
_SENTENCE_END = re.compile(r"(?<=[.!?])[\"')”]?\s+(?=[A-Z0-9\"'(“])")


class Passage(BaseModel):
    id: str
    start: int
    end: int
    text: str
    heading: str | None = None


def _split_long(block: Block, text: str, max_chars: int) -> list[Block]:
    """Cut one long paragraph into sentence-aligned pieces of at most max_chars where possible."""
    body = text[block.start : block.end]
    cuts = [m.end() for m in _SENTENCE_END.finditer(body)]
    pieces: list[Block] = []
    piece_start = 0
    last_cut = None
    for cut in [*cuts, len(body)]:
        if cut - piece_start > max_chars and last_cut is not None:
            pieces.append(_piece(block, body, piece_start, last_cut))
            piece_start = last_cut
        last_cut = cut
    pieces.append(_piece(block, body, piece_start, len(body)))
    return pieces


def _piece(block: Block, body: str, start: int, end: int) -> Block:
    chunk = body[start:end]
    lead = len(chunk) - len(chunk.lstrip())
    trail = len(chunk) - len(chunk.rstrip())
    return Block(kind=block.kind, start=block.start + start + lead, end=block.start + end - trail)


def segment(snapshot: Snapshot, max_chars: int = DEFAULT_MAX_CHARS) -> list[Passage]:
    text = snapshot.text

    blocks: list[Block] = []
    for block in snapshot.blocks:
        if block.kind == "paragraph" and block.end - block.start > max_chars:
            blocks.extend(_split_long(block, text, max_chars))
        else:
            blocks.append(block)

    groups: list[list[Block]] = []
    current: list[Block] = []

    def size_with(block: Block) -> int:
        return block.end - (current[0].start if current else block.start)

    for block in blocks:
        only_headings = bool(current) and all(b.kind == "heading" for b in current)
        if block.kind == "heading":
            joins = only_headings
        elif block.kind == "list_item":
            last = current[-1] if current else None
            joins = last is not None and (
                only_headings
                or last.kind == "list_item"
                or text[last.start : last.end].endswith(":")
            )
            joins = joins and size_with(block) <= max_chars
        else:
            joins = only_headings
        if current and not joins:
            groups.append(current)
            current = []
        current.append(block)
    if current:
        groups.append(current)

    passages: list[Passage] = []
    heading: str | None = None
    for i, group in enumerate(groups, start=1):
        for b in group:
            if b.kind == "heading":
                heading = text[b.start : b.end]
        start, end = group[0].start, group[-1].end
        passages.append(
            Passage(id=f"P{i}", start=start, end=end, text=text[start:end], heading=heading)
        )
    return passages


def format_passages(passages: list[Passage]) -> str:
    """Render passages as '[P1] text' lines, the form sent to Matilda."""
    return "\n\n".join(f"[{p.id}] {p.text}" for p in passages)
