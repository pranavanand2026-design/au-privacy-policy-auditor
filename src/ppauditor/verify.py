"""Check every quote Matilda cites, and decide which verdicts can be trusted.

A citation is valid only if its quote appears in the passage it names. Matching
is word for word and case-sensitive; it only forgives differences in whitespace,
curly versus straight quotes, dash styles, and quote marks or ellipses wrapped
around the whole quote. A quote found in a different passage is still invalid:
the location is part of the claim.

Rules for the final verdict:
- `met` or `partial` with no citations, or with any invalid citation, becomes
  `unsure` and goes to human review. This is the hallucination guard.
- `unsure` from Matilda (or from a schema failure) goes to review as is.
- `missing` that cites passages contradicts itself, so it becomes `unsure`.
- `missing` with no citations is kept: a negative finding has nothing to quote.
  The exception is a long policy that was only partly sent to Matilda: then
  `missing` becomes `unsure`, because the answer may be in a passage left out.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel

from .assess import Assessment, VerdictLabel
from .segment import Passage

MIN_QUOTE_WORDS = 3

CheckStatus = Literal["verified", "wrong_passage", "not_found", "unknown_passage", "too_short"]

# Characters treated as equivalent when matching a quote to the policy text.
_EQUIVALENT = {
    "'": "'‘’",
    "‘": "'‘’",
    "’": "'‘’",
    '"': '"“”',
    "“": '"“”',
    "”": '"“”',
    "-": "-‐‑–—",
    "–": "-‐‑–—",
    "—": "-‐‑–—",
}
_WRAPPERS = "\"'“”‘’ \t\n"


class CitationCheck(BaseModel):
    passage_id: str
    quote: str
    status: CheckStatus
    found_in: str | None = None
    # Offsets of the match in the snapshot text, for highlighting.
    start: int | None = None
    end: int | None = None

    @property
    def valid(self) -> bool:
        return self.status == "verified"


class VerifiedAssessment(BaseModel):
    assessment: Assessment
    checks: list[CitationCheck]
    final_verdict: VerdictLabel
    downgraded: bool
    needs_review: bool
    review_reason: str | None = None


def _clean_quote(quote: str) -> str:
    quote = quote.strip(_WRAPPERS)
    quote = re.sub(r"^(?:\.\.\.|…)\s*", "", quote)
    quote = re.sub(r"\s*(?:\.\.\.|…)$", "", quote)
    return quote.strip(_WRAPPERS)


def _quote_pattern(quote: str) -> re.Pattern[str]:
    parts: list[str] = []
    for word in quote.split():
        chars = []
        for ch in word:
            chars.append(f"[{re.escape(_EQUIVALENT[ch])}]" if ch in _EQUIVALENT else re.escape(ch))
        parts.append("".join(chars))
    return re.compile(r"\s+".join(parts))


def check_citation(passage_id: str, quote: str, passages: list[Passage]) -> CitationCheck:
    cleaned = _clean_quote(quote)
    base = {"passage_id": passage_id, "quote": quote}
    if len(cleaned.split()) < MIN_QUOTE_WORDS:
        return CitationCheck(**base, status="too_short")

    pattern = _quote_pattern(cleaned)
    by_id = {p.id: p for p in passages}
    cited = by_id.get(passage_id.strip().strip("[]"))
    if cited is not None:
        match = pattern.search(cited.text)
        if match:
            return CitationCheck(
                **base,
                status="verified",
                found_in=cited.id,
                start=cited.start + match.start(),
                end=cited.start + match.end(),
            )
    for p in passages:
        match = pattern.search(p.text)
        if match:
            return CitationCheck(
                **base,
                status="wrong_passage",
                found_in=p.id,
                start=p.start + match.start(),
                end=p.start + match.end(),
            )
    return CitationCheck(**base, status="unknown_passage" if cited is None else "not_found")


def verify(assessment: Assessment, passages: list[Passage]) -> VerifiedAssessment:
    verdict = assessment.verdict
    checks = [check_citation(c.passage_id, c.quote, passages) for c in verdict.citations]
    bad = [c for c in checks if not c.valid]

    final: VerdictLabel = verdict.verdict
    reason: str | None = None
    if assessment.schema_error:
        reason = "Matilda's answer did not match the schema."
    elif verdict.verdict == "unsure":
        reason = "Matilda was not sure."
    elif verdict.verdict in ("met", "partial"):
        if not checks:
            final, reason = "unsure", f"'{verdict.verdict}' given with no citations."
        elif bad:
            summary = ", ".join(f"{c.passage_id}: {c.status}" for c in bad)
            final = "unsure"
            reason = f"{len(bad)} of {len(checks)} citations failed verification ({summary})."
    elif verdict.verdict == "missing" and checks:
        final, reason = "unsure", "'missing' given but passages were cited."
    elif verdict.verdict == "missing" and assessment.truncated:
        final = "unsure"
        reason = (
            "The policy was too long to send in full, and the passages sent did not cover "
            "this, so it may be elsewhere in the policy."
        )

    return VerifiedAssessment(
        assessment=assessment,
        checks=checks,
        final_verdict=final,
        downgraded=final != verdict.verdict,
        needs_review=final == "unsure",
        review_reason=reason if final == "unsure" else None,
    )


def review_queue(results: list[VerifiedAssessment]) -> list[VerifiedAssessment]:
    """The verdicts a person must look at before they go in a report."""
    return [r for r in results if r.needs_review]
