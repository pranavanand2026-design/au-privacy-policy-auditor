from pathlib import Path

import pytest

from ppauditor.assess import Assessment, Citation, Verdict
from ppauditor.ingest import build_snapshot, load_file
from ppauditor.segment import segment
from ppauditor.verify import check_citation, review_queue, verify

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def retail():
    snap = load_file(FIXTURES / "retail_policy.html")
    return snap, segment(snap)


def make(verdict: str, citations: list[tuple[str, str]], schema_error: str | None = None):
    return Assessment(
        requirement_id="1.4(e)",
        verdict=Verdict(
            verdict=verdict,
            citations=[Citation(passage_id=p, quote=q) for p, q in citations],
            reason="test",
        ),
        schema_error=schema_error,
        raw_output="{}",
        prompt="",
        prompt_version="assess_v1",
        prompt_sha256="0" * 64,
        policy_source="test",
        policy_text_sha256="0" * 64,
        passage_count=7,
        agent_purpose="general",
        sdk_version="1.0.0",
        started_at="2026-12-11T00:00:00+00:00",
        duration_ms=1,
    )


# --- Quote matching ----------------------------------------------------------------


def test_exact_quote_verifies_with_offsets(retail):
    snap, passages = retail
    quote = "aim to resolve it within 30 days"
    check = check_citation("P6", quote, passages)
    assert check.status == "verified"
    assert snap.text[check.start : check.end] == quote


def test_whitespace_and_typography_are_forgiven(retail):
    _, passages = retail
    quote = "“we  have breached the Australian\nPrivacy Principles”"
    assert check_citation("P6", quote, passages).status == "verified"


def test_ellipsis_wrappers_are_forgiven(retail):
    _, passages = retail
    quote = "...you may complain to the Office of the Australian Information Commissioner..."
    assert check_citation("P6", quote, passages).status == "verified"


def test_quote_across_list_items(retail):
    snap, passages = retail
    quote = "phone number; - payment details"
    check = check_citation("P2", quote, passages)
    assert check.status == "verified"
    assert "\n" in snap.text[check.start : check.end]


def test_changed_word_fails(retail):
    _, passages = retail
    assert check_citation("P6", "aim to resolve it within 14 days", passages).status == "not_found"


def test_case_matters(retail):
    _, passages = retail
    assert check_citation("P6", "AIM TO RESOLVE IT within 30 days", passages).status == "not_found"


def test_wrong_passage_is_invalid_but_located(retail):
    _, passages = retail
    check = check_citation("P5", "aim to resolve it within 30 days", passages)
    assert check.status == "wrong_passage"
    assert check.found_in == "P6"
    assert not check.valid


def test_unknown_passage(retail):
    _, passages = retail
    assert check_citation("P99", "a quote that is not there", passages).status == "unknown_passage"


def test_bracketed_id_is_accepted(retail):
    _, passages = retail
    assert check_citation("[P6]", "aim to resolve it", passages).status == "verified"


def test_too_short(retail):
    _, passages = retail
    assert check_citation("P6", "email", passages).status == "too_short"


# --- Verdict rules -------------------------------------------------------------------

GOOD_QUOTES = [
    ("P6", "email privacy@wattle.example with details"),
    ("P6", "aim to resolve it within 30 days"),
]


def test_met_with_valid_citations_is_kept(retail):
    _, passages = retail
    result = verify(make("met", GOOD_QUOTES), passages)
    assert result.final_verdict == "met"
    assert not result.downgraded and not result.needs_review


def test_one_bad_quote_downgrades_to_unsure(retail):
    _, passages = retail
    quotes = [*GOOD_QUOTES, ("P6", "we will respond within 10 business days")]
    result = verify(make("met", quotes), passages)
    assert result.final_verdict == "unsure"
    assert result.downgraded and result.needs_review
    assert "1 of 3 citations failed" in result.review_reason


def test_partial_without_citations_downgrades(retail):
    _, passages = retail
    result = verify(make("partial", []), passages)
    assert result.final_verdict == "unsure"
    assert "no citations" in result.review_reason


def test_missing_without_citations_is_kept(retail):
    _, passages = retail
    result = verify(make("missing", []), passages)
    assert result.final_verdict == "missing"
    assert not result.needs_review


def test_missing_with_citations_is_contradictory(retail):
    _, passages = retail
    result = verify(make("missing", GOOD_QUOTES[:1]), passages)
    assert result.final_verdict == "unsure"


def test_model_unsure_goes_to_review(retail):
    _, passages = retail
    result = verify(make("unsure", []), passages)
    assert result.needs_review and not result.downgraded


def test_schema_error_goes_to_review(retail):
    _, passages = retail
    result = verify(make("unsure", [], schema_error="bad json"), passages)
    assert "schema" in result.review_reason


def test_review_queue(retail):
    _, passages = retail
    results = [
        verify(make("met", GOOD_QUOTES), passages),
        verify(make("met", [("P1", "invented sentence about complaints")]), passages),
        verify(make("missing", []), passages),
    ]
    queue = review_queue(results)
    assert len(queue) == 1
    assert queue[0].checks[0].status == "not_found"


def test_quote_with_regex_characters():
    snap = build_snapshot(b"Fees\n\nWe charge $5 (plus GST) per request [if any].", "x.txt", "txt")
    passages = segment(snap)
    pid = passages[-1].id
    assert check_citation(pid, "$5 (plus GST) per request [if any].", passages).status == "verified"


def test_missing_on_truncated_policy_needs_review(retail):
    _, passages = retail
    assessment = make("missing", []).model_copy(update={"truncated": True})
    result = verify(assessment, passages)
    assert result.final_verdict == "unsure"
    assert "too long" in result.review_reason
