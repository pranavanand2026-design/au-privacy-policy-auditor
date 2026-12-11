"""Setup check: one structured call to Matilda.

Asks Matilda whether a tiny sample privacy policy explains how to complain
(APP 1.4(e)) and prints the structured verdict. Run with:

    uv run python scripts/smoke_test.py
"""

from __future__ import annotations

import asyncio
import json
from typing import Literal

from matilda_agent_sdk import Agent, Runner
from pydantic import BaseModel, Field

from ppauditor.client import make_client
from ppauditor.config import load_settings

SAMPLE_POLICY = """\
[P1] We collect your name, email address and phone number when you book with us.
[P2] To complain about how we handle your personal information, email privacy@example.com.
We will respond within 30 days. If you are not satisfied, you can contact the OAIC.
"""


class Verdict(BaseModel):
    requirement: str = Field(description="The APP requirement ID, e.g. '1.4(e)'")
    verdict: Literal["met", "partial", "missing", "unsure"]
    passage_ids: list[str] = Field(description="Passage IDs relied on, e.g. ['P2']")
    quotes: list[str] = Field(description="Exact quotes copied word for word from the policy")
    reason: str = Field(description="One plain-English sentence explaining the verdict")


AGENT = Agent(
    name="ppauditor-smoke",
    purpose="general",
    instructions=(
        "You audit Australian privacy policies against the Australian Privacy Principles. "
        "Only rely on the policy text provided. Quote it exactly. "
        "If the text does not let you decide, answer 'unsure'."
    ),
)


async def main() -> None:
    settings = load_settings()
    async with make_client(settings) as client:
        runner = Runner(client)
        prompt = (
            "Requirement APP 1.4(e): the policy must explain how an individual may complain "
            "about a breach of the APPs, and how the entity will deal with the complaint.\n\n"
            f"Policy text:\n{SAMPLE_POLICY}"
        )
        result = await runner.run_object(AGENT, prompt, schema=Verdict)
        verdict = Verdict.model_validate(result.object)
        print(json.dumps(verdict.model_dump(), indent=2))
        print(f"\nUsage: {result.usage}")


if __name__ == "__main__":
    asyncio.run(main())
