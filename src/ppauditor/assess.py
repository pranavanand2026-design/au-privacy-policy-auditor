"""Ask Matilda for a structured verdict on one requirement.

The call goes through the SDK's `Runner.run_object`, which sends our pydantic
schema as `responseSchema` so Matilda's output is constrained to it, then
validates the JSON that comes back. Each call returns an `Assessment` that
records what was asked and what came back, ready for the audit log.

Citations are not checked here: step 4 (verify.py) checks every quote against
the passage it names before a verdict is trusted.
"""

from __future__ import annotations

import hashlib
import time
from datetime import UTC, datetime
from importlib import metadata, resources
from typing import Any, Literal, Protocol

from matilda_agent_sdk import Agent, AgentPurpose, MatildaObjectParseError
from pydantic import BaseModel, Field

from .ingest import Snapshot
from .requirements import Requirement
from .segment import Passage, format_passages

PROMPT_VERSION = "assess_v1"
# Matilda rejects a message over 50,000 characters (HTTP 400). Leave room for the
# agent instructions the SDK wraps around the prompt.
MAX_PROMPT_CHARS = 45_000
DEFAULT_PURPOSE: AgentPurpose = "general"
DEFAULT_MAX_RETRIES = 2

AGENT_INSTRUCTIONS = (
    "You audit Australian privacy policies against the Australian Privacy Principles. "
    "You only rely on the policy text you are given, you quote it exactly, and you answer "
    "'unsure' when the text does not let you decide."
)

VerdictLabel = Literal["met", "partial", "missing", "unsure"]


class Citation(BaseModel):
    passage_id: str = Field(description="ID of the passage quoted, e.g. 'P3'")
    quote: str = Field(description="Words copied exactly from that passage")


class Verdict(BaseModel):
    verdict: VerdictLabel
    citations: list[Citation] = Field(
        description="Passages relied on, each with an exact quote. Empty for 'missing'."
    )
    reason: str = Field(description="One plain-English sentence explaining the verdict")


class Assessment(BaseModel):
    """One requirement checked once, with everything needed to reproduce it."""

    requirement_id: str
    verdict: Verdict
    schema_error: str | None = None
    raw_output: str
    prompt: str
    prompt_version: str
    prompt_sha256: str
    policy_source: str
    policy_text_sha256: str
    passage_count: int
    passages_sent: int | None = None
    truncated: bool = False
    agent_purpose: str
    sdk_version: str
    started_at: str
    duration_ms: int
    output_tokens: int | None = None


class ObjectRunner(Protocol):
    """The part of `matilda_agent_sdk.Runner` this module uses (lets tests fake it)."""

    async def run_object(self, agent: Any, prompt: str, schema: Any, **kwargs: Any) -> Any: ...


class AssessError(RuntimeError):
    """Matilda could not be reached or refused the request."""


def load_prompt_template(version: str = PROMPT_VERSION) -> str:
    return resources.files("ppauditor.prompts").joinpath(f"{version}.txt").read_text("utf-8")


def build_prompt(
    requirement: Requirement, passages: list[Passage], version: str = PROMPT_VERSION
) -> str:
    return load_prompt_template(version).format(
        requirement_id=requirement.id,
        requirement_title=requirement.title,
        requirement_text=requirement.text[:1].lower() + requirement.text[1:],
        requirement_guidance=requirement.guidance,
        passages=format_passages(passages),
    )


def select_passages(
    requirement: Requirement, passages: list[Passage], max_chars: int = MAX_PROMPT_CHARS
) -> tuple[list[Passage], bool]:
    """Fit the passages into the prompt budget.

    Short policies go in whole. For long ones, passages are ranked by how many of
    the requirement's keywords they (or their heading) contain, and the best are
    kept, in their original order and with their original IDs, until the budget
    is used. Returns the passages and whether any were left out.
    """
    budget = max_chars - len(build_prompt(requirement, []))
    sizes = [len(p.text) + len(p.id) + 5 for p in passages]  # "[P1] " + "\n\n"
    if sum(sizes) <= budget:
        return passages, False

    def score(p: Passage) -> int:
        hay = f" {p.heading or ''} {p.text} ".lower()
        return sum(hay.count(k) for k in requirement.keywords)

    ranked = sorted(range(len(passages)), key=lambda i: (-score(passages[i]), i))
    keep: set[int] = set()
    used = 0
    for i in ranked:
        if used + sizes[i] <= budget:
            keep.add(i)
            used += sizes[i]
    return [p for i, p in enumerate(passages) if i in keep], True


def make_agent(purpose: AgentPurpose = DEFAULT_PURPOSE) -> Agent:
    return Agent(name="ppauditor", instructions=AGENT_INSTRUCTIONS, purpose=purpose)


async def assess(
    runner: ObjectRunner,
    snapshot: Snapshot,
    passages: list[Passage],
    requirement: Requirement,
    *,
    purpose: AgentPurpose = DEFAULT_PURPOSE,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> Assessment:
    """Check one requirement. Output that breaks the schema becomes an 'unsure' verdict."""
    sent, truncated = select_passages(requirement, passages)
    prompt = build_prompt(requirement, sent)
    started_at = datetime.now(UTC).isoformat(timespec="seconds")
    t0 = time.monotonic()

    schema_error: str | None = None
    output_tokens: int | None = None
    try:
        # max_retries: the SDK retries timeouts, 408/429 and 5xx with backoff,
        # but only before any output has streamed (it defaults to 0).
        result = await runner.run_object(
            make_agent(purpose), prompt, Verdict, max_retries=max_retries
        )
        verdict = Verdict.model_validate(result.object)
        raw_output = result.final_output
        output_tokens = result.usage.output_tokens if result.usage else None
    except MatildaObjectParseError as exc:
        raw_output = exc.raw
        schema_error = str(exc)
        verdict = Verdict(
            verdict="unsure",
            citations=[],
            reason="Matilda's answer did not match the expected format, so it was not used.",
        )
    except Exception as exc:  # network, auth, quota, safety replacement
        raise AssessError(f"Matilda call failed for {requirement.id}: {exc}") from exc

    return Assessment(
        requirement_id=requirement.id,
        verdict=verdict,
        schema_error=schema_error,
        raw_output=raw_output,
        prompt=prompt,
        prompt_version=PROMPT_VERSION,
        prompt_sha256=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        policy_source=snapshot.source,
        policy_text_sha256=snapshot.text_sha256,
        passage_count=len(passages),
        passages_sent=len(sent),
        truncated=truncated,
        agent_purpose=purpose,
        sdk_version=metadata.version("matilda-agent-sdk"),
        started_at=started_at,
        duration_ms=int((time.monotonic() - t0) * 1000),
        output_tokens=output_tokens,
    )
