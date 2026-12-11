"""Tests for the Matilda assessment step. No test calls the real API.

Two levels of fake:
- `FakeRunner` stands in for `Runner.run_object`, for testing our own logic.
- `FakeMatilda` is a real `MatildaClient` and `Runner` whose HTTP layer is
  replaced by an httpx MockTransport that speaks the SDK's SSE wire format
  (stream_init, token, usage, done). The responses are simulated, not recorded
  from the live service.
"""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from matilda_agent_sdk import MatildaClient, MatildaObjectParseError, Runner

from ppauditor.assess import AssessError, Verdict, assess, build_prompt
from ppauditor.ingest import load_file
from ppauditor.requirements import REQUIREMENTS, get_requirement
from ppauditor.segment import segment

FIXTURES = Path(__file__).parent / "fixtures"
COMPLAINTS = get_requirement("1.4(e)")

GOOD = {
    "verdict": "met",
    "citations": [
        {"passage_id": "P6", "quote": "email privacy@wattle.example with details"},
        {"passage_id": "P6", "quote": "aim to resolve it within 30 days"},
    ],
    "reason": "The policy gives a contact for complaints and explains how they are handled.",
}


@pytest.fixture
def retail():
    snap = load_file(FIXTURES / "retail_policy.html")
    return snap, segment(snap)


# --- Prompt ---------------------------------------------------------------------


def test_prompt_contains_requirement_and_every_passage(retail):
    _, passages = retail
    prompt = build_prompt(COMPLAINTS, passages)
    assert "APP 1.4(e) (Complaints)" in prompt
    assert "how the entity will deal with such a complaint" in prompt
    for p in passages:
        assert f"[{p.id}] {p.text}" in prompt


def test_prompt_survives_braces_in_policy_text():
    from ppauditor.ingest import build_snapshot

    snap = build_snapshot(b"Complaints\n\nEmail {privacy} at {example}.", "x.txt", "txt")
    assert "{privacy}" in build_prompt(COMPLAINTS, segment(snap))


def test_every_requirement_builds_a_prompt(retail):
    _, passages = retail
    for req in REQUIREMENTS:
        assert f"APP {req.id}" in build_prompt(req, passages)


# --- Assessment logic with a fake runner -------------------------------------------


class FakeRunner:
    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []

    async def run_object(self, agent, prompt, schema, **kwargs):
        self.calls.append(SimpleNamespace(agent=agent, prompt=prompt, schema=schema, **kwargs))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return SimpleNamespace(
            object=Verdict.model_validate(self.outcome),
            final_output=json.dumps(self.outcome),
            usage=SimpleNamespace(output_tokens=57),
        )


def test_assess_records_run_details(retail):
    snap, passages = retail
    runner = FakeRunner(GOOD)
    result = asyncio.run(assess(runner, snap, passages, COMPLAINTS))

    assert result.verdict.verdict == "met"
    assert result.verdict.citations[0].passage_id == "P6"
    assert result.requirement_id == "1.4(e)"
    assert result.policy_text_sha256 == snap.text_sha256
    assert result.prompt_version == "assess_v1"
    assert len(result.prompt_sha256) == 64
    assert result.passage_count == len(passages)
    assert result.output_tokens == 57
    assert result.schema_error is None

    call = runner.calls[0]
    assert call.schema is Verdict
    assert call.max_retries == 2
    assert call.agent.purpose == "general"


def test_bad_output_becomes_unsure(retail):
    snap, passages = retail
    runner = FakeRunner(MatildaObjectParseError('{"verdict": "yes"}', "bad enum"))
    result = asyncio.run(assess(runner, snap, passages, COMPLAINTS))
    assert result.verdict.verdict == "unsure"
    assert result.verdict.citations == []
    assert result.raw_output == '{"verdict": "yes"}'
    assert "bad enum" in result.schema_error


def test_api_failure_raises(retail):
    snap, passages = retail
    with pytest.raises(AssessError, match="1.4\\(e\\)"):
        asyncio.run(assess(FakeRunner(RuntimeError("quota")), snap, passages, COMPLAINTS))


# --- Through the real SDK, with HTTP mocked -------------------------------------


def sse(*events: tuple[str, dict]) -> bytes:
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()


def stream_of(output: str, tokens: int = 40) -> bytes:
    # Split the JSON across several token events, as a streamed reply would be.
    chunks = [output[i : i + 25] for i in range(0, len(output), 25)]
    return sse(
        ("stream_init", {"stream_id": "test-stream"}),
        *[("token", {"content": c}) for c in chunks],
        ("usage", {"output_tokens": tokens}),
        ("done", {}),
    )


class FakeMatilda(MatildaClient):
    """A real client whose requests are answered by `responses`, one per /chat call."""

    def __init__(self, responses: list[httpx.Response]):
        super().__init__(token="mc_live_test", base_url="https://matilda.test/api")
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def _http(self) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            if not request.url.path.endswith("/chat"):
                return httpx.Response(404)
            self.requests.append(request)
            return self.responses.pop(0)

        return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def ok(body: bytes) -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})


def test_sdk_round_trip(retail):
    snap, passages = retail
    client = FakeMatilda([ok(stream_of(json.dumps(GOOD), tokens=61))])
    result = asyncio.run(assess(Runner(client), snap, passages, COMPLAINTS))

    assert result.verdict == Verdict.model_validate(GOOD)
    assert result.output_tokens == 61

    sent = json.loads(client.requests[0].content)
    assert sent["persist"] is False
    assert sent["responseMode"] == "auto"
    schema = json.loads(sent["responseSchema"])
    assert schema["properties"]["verdict"]["enum"] == ["met", "partial", "missing", "unsure"]
    assert "[P6] Complaints" in sent["messages"][-1]["content"]
    assert client.requests[0].headers["authorization"] == "Bearer mc_live_test"


def test_sdk_analysis_purpose_uses_deep_mode(retail):
    snap, passages = retail
    client = FakeMatilda([ok(stream_of(json.dumps(GOOD)))])
    asyncio.run(assess(Runner(client), snap, passages, COMPLAINTS, purpose="analysis"))
    assert json.loads(client.requests[0].content)["responseMode"] == "deep"


def test_sdk_retries_server_error(retail, monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr("matilda_agent_sdk._runner.asyncio.sleep", no_sleep)
    snap, passages = retail
    client = FakeMatilda([httpx.Response(503, text="busy"), ok(stream_of(json.dumps(GOOD)))])
    result = asyncio.run(assess(Runner(client), snap, passages, COMPLAINTS))
    assert result.verdict.verdict == "met"
    assert len(client.requests) == 2


def test_sdk_invalid_json_becomes_unsure(retail):
    snap, passages = retail
    client = FakeMatilda([ok(stream_of('{"verdict": "met", "citations": ['))])
    result = asyncio.run(assess(Runner(client), snap, passages, COMPLAINTS))
    assert result.verdict.verdict == "unsure"
    assert result.schema_error


def test_sdk_auth_error_raises(retail):
    snap, passages = retail
    client = FakeMatilda([httpx.Response(401, text="bad key")] * 2)
    with pytest.raises(AssessError):
        asyncio.run(assess(Runner(client), snap, passages, COMPLAINTS))


# --- Long policies ------------------------------------------------------------------


def long_policy(sections: int):
    from ppauditor.ingest import build_snapshot

    filler = "We provide our services to customers across Australia and update this page. " * 6
    parts = [f"Section {i}\n\n{filler}" for i in range(sections)]
    parts.insert(sections // 2, "Complaints\n\nTo complain about a breach, email the OAIC team.")
    return segment(build_snapshot("\n\n".join(parts).encode(), "long.txt", "txt"))


def test_short_policy_is_one_part(retail):
    from ppauditor.assess import split_passages

    _, passages = retail
    parts, truncated = split_passages(COMPLAINTS, passages)
    assert parts == [passages] and truncated is False


def test_long_policy_is_split_into_parts_that_fit():
    from ppauditor.assess import MAX_PROMPT_CHARS, split_passages

    passages = long_policy(200)
    parts, truncated = split_passages(COMPLAINTS, passages)
    assert len(parts) > 1 and truncated is False
    assert [p for part in parts for p in part] == passages  # all of it, in order
    assert all(len(build_prompt(COMPLAINTS, part)) <= MAX_PROMPT_CHARS for part in parts)


def test_huge_policy_keeps_relevant_passages_within_max_parts():
    from ppauditor.assess import split_passages

    passages = long_policy(2000)
    parts, truncated = split_passages(COMPLAINTS, passages, max_parts=3)
    assert truncated and len(parts) <= 3
    sent = [p for part in parts for p in part]
    assert any("To complain about a breach" in p.text for p in sent)
    ids = [int(p.id[1:]) for p in sent]
    assert ids == sorted(ids)  # original order and IDs kept


def test_merge_prefers_found():
    from ppauditor.assess import merge_verdicts

    missing = Verdict(verdict="missing", citations=[], reason="Not here.")
    met = Verdict.model_validate(GOOD)
    assert merge_verdicts([missing, met, missing]).verdict == "met"
    assert merge_verdicts([missing, met]).citations == met.citations
    assert merge_verdicts([missing, missing]).verdict == "missing"


def test_assess_reads_long_policy_in_parts():
    from ppauditor.ingest import build_snapshot

    passages = long_policy(200)
    snap = build_snapshot(b"x", "long.txt", "txt")
    runner = FakeRunner(GOOD)
    result = asyncio.run(assess(runner, snap, passages, COMPLAINTS))
    assert result.parts > 1 and result.truncated is False
    assert result.passages_sent == result.passage_count
    assert len(runner.calls) == result.parts
    assert result.verdict.verdict == "met"
    assert len(result.verdict.citations) == 2  # duplicates across parts merged
    for prompt in result.prompt.split("----- next part -----"):
        assert len(prompt.strip()) <= 45_000
