"""The checks: APP 1.4(a) to (g) and the automated-decision disclosure in APP 1.7.

`text` follows the wording of the Privacy Act 1988 (Cth), Schedule 1. `guidance`
says what a policy needs for `met` versus `partial`; it is the auditor's reading,
written so labels and prompts use the same rules.
"""

from __future__ import annotations

from dataclasses import dataclass

APPS_URL = (
    "https://oaic.gov.au/privacy/australian-privacy-principles/"
    "read-the-australian-privacy-principles/"
)
ADM_URL = (
    "https://www.oaic.gov.au/__data/assets/pdf_file/0021/269013/"
    "APP-1.7-1.9-Transparency-Obligation-Fact-Sheet.PDF"
)


@dataclass(frozen=True)
class Requirement:
    id: str
    title: str
    question: str
    text: str
    guidance: str
    source: str
    # Words that mark a passage as likely relevant. Used to pick passages when a
    # policy is too long to send to Matilda in full.
    keywords: tuple[str, ...] = ()


REQUIREMENTS: tuple[Requirement, ...] = (
    Requirement(
        id="1.4(a)",
        title="Kinds of personal information",
        question="Does it say what personal information is collected?",
        text="The kinds of personal information that the entity collects and holds.",
        guidance=(
            "met: names the kinds of information (e.g. contact details, payment details). "
            "partial: only vague wording such as 'information about you'."
        ),
        source=APPS_URL,
        keywords=(
            "collect",
            "personal information",
            "kinds",
            "types",
            "name",
            "email",
            "address",
            "phone",
            "date of birth",
            "payment",
            "sensitive",
            "health",
            "cookies",
            "device",
            "location",
        ),
    ),
    Requirement(
        id="1.4(b)",
        title="How it is collected and held",
        question="Does it say how information is collected and stored?",
        text="How the entity collects and holds personal information.",
        guidance=(
            "met: says how information is collected (e.g. forms, cookies, third parties) "
            "and how it is held or stored. partial: covers only one of the two."
        ),
        source=APPS_URL,
        keywords=(
            "collect",
            "hold",
            "store",
            "stored",
            "storage",
            "secure",
            "security",
            "directly from you",
            "third part",
            "cookies",
            "forms",
            "electronic",
            "paper",
            "retain",
        ),
    ),
    Requirement(
        id="1.4(c)",
        title="Purposes",
        question="Does it say why information is collected, used and shared?",
        text=(
            "The purposes for which the entity collects, holds, uses and discloses "
            "personal information."
        ),
        guidance=(
            "met: states the purposes for collecting and using information and for "
            "disclosing it. partial: purposes are given for use but not disclosure, "
            "or only in very general terms."
        ),
        source=APPS_URL,
        keywords=(
            "purpose",
            "use your",
            "we use",
            "disclose",
            "share",
            "marketing",
            "provide",
            "why we",
            "service",
            "third part",
        ),
    ),
    Requirement(
        id="1.4(d)",
        title="Access and correction",
        question="Does it say how to see or correct your information?",
        text=(
            "How an individual may access personal information about the individual that "
            "is held by the entity and seek the correction of such information."
        ),
        guidance=(
            "met: explains how to request access and how to seek correction. "
            "partial: covers only one, or gives no way to make the request."
        ),
        source=APPS_URL,
        keywords=(
            "access",
            "correct",
            "correction",
            "update",
            "request",
            "inaccurate",
            "out of date",
            "privacy officer",
            "contact us",
        ),
    ),
    Requirement(
        id="1.4(e)",
        title="Complaints",
        question="Does it say how to complain, and how complaints are handled?",
        text=(
            "How an individual may complain about a breach of the Australian Privacy "
            "Principles, or a registered APP code (if any) that binds the entity, and how "
            "the entity will deal with such a complaint."
        ),
        guidance=(
            "met: explains how to make a complaint (e.g. a contact point) AND how the "
            "entity will handle it (e.g. steps, timeframes, escalation to the OAIC). "
            "partial: gives a way to complain but says nothing about how complaints are "
            "handled, or the reverse. A general 'contact us' with no mention of complaints "
            "is at most partial."
        ),
        source=APPS_URL,
        keywords=(
            "complain",
            "complaint",
            "breach",
            "oaic",
            "information commissioner",
            "privacy officer",
            "dispute",
            "resolve",
            "contact us",
        ),
    ),
    Requirement(
        id="1.4(f)",
        title="Overseas disclosure",
        question="Does it say whether information is sent overseas?",
        text=(
            "Whether the entity is likely to disclose personal information to overseas recipients."
        ),
        guidance=(
            "met: clearly says whether overseas disclosure is likely (either yes or no). "
            "partial: mentions overseas storage or providers without saying whether "
            "disclosure is likely."
        ),
        source=APPS_URL,
        keywords=(
            "overseas",
            "outside australia",
            "offshore",
            "international",
            "other countries",
            "cross-border",
            "cloud",
        ),
    ),
    Requirement(
        id="1.4(g)",
        title="Countries",
        question="Does it name the countries information goes to?",
        text=(
            "If the entity is likely to disclose personal information to overseas "
            "recipients, the countries in which such recipients are likely to be located, "
            "if it is practicable to specify those countries in the policy."
        ),
        guidance=(
            "met: names the countries, or says no overseas disclosure is likely. "
            "partial: names regions only (e.g. 'Asia') or says countries vary. "
            "Use unsure if it is unclear whether overseas disclosure happens at all."
        ),
        source=APPS_URL,
        keywords=(
            "overseas",
            "outside australia",
            "countries",
            "country",
            "united states",
            "usa",
            "new zealand",
            "singapore",
            "india",
            "philippines",
            "europe",
            "united kingdom",
        ),
    ),
    Requirement(
        id="1.7",
        title="Automated decisions",
        question="Does it explain automated decisions about people?",
        text=(
            "If the entity uses computer programs to make, or substantially and directly "
            "assist, decisions that could reasonably be expected to significantly affect an "
            "individual's rights or interests: the kinds of personal information used, the "
            "kinds of decisions made solely by computer programs, and the kinds of decisions "
            "for which a substantially and directly related thing is done by computer "
            "programs. In force from 10 December 2026."
        ),
        guidance=(
            "met: covers all three items, or clearly says no such automated decisions are "
            "made. partial: mentions automated decisions but leaves out an item. missing: "
            "no mention. Use unsure if the policy text cannot show whether such decisions "
            "are made."
        ),
        source=ADM_URL,
        keywords=(
            "automated",
            "automatically",
            "computer program",
            "algorithm",
            "artificial intelligence",
            "machine learning",
            " ai ",
            "profiling",
            "decision",
        ),
    ),
)

_BY_ID = {r.id: r for r in REQUIREMENTS}


def get_requirement(requirement_id: str) -> Requirement:
    try:
        return _BY_ID[requirement_id]
    except KeyError:
        known = ", ".join(_BY_ID)
        raise KeyError(f"Unknown requirement {requirement_id!r}. Known: {known}") from None
