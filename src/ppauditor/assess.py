"""Ask Matilda for a structured verdict on one requirement.

The call goes through the SDK's `Runner.run_object`, which sends our pydantic
schema as `responseSchema` so Matilda's output is constrained to it, then
validates the JSON that comes back. Each call returns an `Assessment` that
records what was asked and what came back, ready for the audit log.

Citations are not checked here: step 4 (verify.py) checks every quote against
the passage it names before a verdict is trusted.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from contextlib import nullcontext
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
# A long policy is read in parts, one call per part. Past this many parts, only
# the passages most relevant to the requirement are kept (caps cost per check).
MAX_PARTS = 6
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
    parts: int = 1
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


def _sizes(passages: list[Passage]) -> list[int]:
    return [len(p.text) + len(p.id) + 5 for p in passages]  # "[P1] " + "\n\n"


def _part_budget(requirement: Requirement, max_chars: int) -> int:
    return max_chars - len(build_prompt(requirement, []))


def select_passages(
    requirement: Requirement, passages: list[Passage], budget: int
) -> tuple[list[Passage], bool]:
    """Keep the passages most relevant to the requirement, up to `budget` characters.

    Passages are ranked by how many of the requirement's keywords they (or their
    heading) contain. The best are kept, in their original order and with their
    original IDs. Returns the passages and whether any were left out.
    """
    sizes = _sizes(passages)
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


def split_passages(
    requirement: Requirement,
    passages: list[Passage],
    max_chars: int = MAX_PROMPT_CHARS,
    max_parts: int = MAX_PARTS,
) -> tuple[list[list[Passage]], bool]:
    """Split the passages, in order, into parts whose prompts each fit Matilda's limit.

    A short policy is one part. A long one is several, so all of it is read.
    Only past `max_parts` are passages dropped (least relevant first). Returns the
    parts and whether anything was left out.
    """
    budget = _part_budget(requirement, max_chars)
    kept, truncated = select_passages(requirement, passages, int(budget * max_parts * 0.9))
    parts: list[list[Passage]] = [[]]
    used = 0
    for p, size in zip(kept, _sizes(kept), strict=True):
        if parts[-1] and used + size > budget:
            parts.append([])
            used = 0
        parts[-1].append(p)
        used += size
    if len(parts) > max_parts:
        parts, truncated = parts[:max_parts], True
    return parts, truncated


_RANK = {"met": 0, "partial": 1, "unsure": 2, "missing": 3}


def merge_verdicts(verdicts: list[Verdict]) -> Verdict:
    """Combine the answers for each part into one.

    Found anywhere beats not found: the strongest verdict wins and keeps the
    citations of the parts that gave it. 'missing' only if every part said so.
    """
    if len(verdicts) == 1:
        return verdicts[0]
    best = min(verdicts, key=lambda v: _RANK[v.verdict]).verdict
    same = [v for v in verdicts if v.verdict == best]
    return Verdict(
        verdict=best,
        citations=list({(c.passage_id, c.quote): c for v in same for c in v.citations}.values()),
        reason=" ".join(dict.fromkeys(v.reason for v in same)),
    )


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
    limit: asyncio.Semaphore | None = None,
) -> Assessment:
    """Check one requirement. Output that breaks the schema becomes an 'unsure' verdict.

    A long policy is sent in parts (one call each, at most `limit` at a time when
    a semaphore is given) and the answers are merged.
    """
    parts, truncated = split_passages(requirement, passages)
    prompts = [build_prompt(requirement, part) for part in parts]
    started_at = datetime.now(UTC).isoformat(timespec="seconds")
    t0 = time.monotonic()
    agent = make_agent(purpose)

    async def call(prompt: str) -> tuple[Verdict, str, str | None, int | None]:
        try:
            # max_retries: the SDK retries timeouts, 408/429 and 5xx with backoff,
            # but only before any output has streamed (it defaults to 0).
            async with limit or nullcontext():
                result = await runner.run_object(agent, prompt, Verdict, max_retries=max_retries)
            tokens = result.usage.output_tokens if result.usage else None
            return Verdict.model_validate(result.object), result.final_output, None, tokens
        except MatildaObjectParseError as exc:
            unsure = Verdict(
                verdict="unsure",
                citations=[],
                reason="Matilda's answer did not match the expected format, so it was not used.",
            )
            return unsure, exc.raw, str(exc), None
        except Exception as exc:  # network, auth, quota, safety replacement
            raise AssessError(f"Matilda call failed for {requirement.id}: {exc}") from exc

    answers = await asyncio.gather(*(call(p) for p in prompts))
    verdict = merge_verdicts([a[0] for a in answers])
    errors = [a[2] for a in answers if a[2]]
    # A format error only matters if no part found the requirement.
    schema_error = (
        "; ".join(errors) if errors and verdict.verdict not in ("met", "partial") else None
    )
    raw_output = "\n\n".join(a[1] for a in answers)
    tokens = [a[3] for a in answers if a[3] is not None]
    output_tokens = sum(tokens) if tokens else None
    prompt = "\n\n----- next part -----\n\n".join(prompts)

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
        passages_sent=sum(len(part) for part in parts),
        parts=len(parts),
        truncated=truncated,
        agent_purpose=purpose,
        sdk_version=metadata.version("matilda-agent-sdk"),
        started_at=started_at,
        duration_ms=int((time.monotonic() - t0) * 1000),
        output_tokens=output_tokens,
    )
