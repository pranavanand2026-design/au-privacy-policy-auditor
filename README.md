# AU Privacy Policy Auditor

Checks Australian privacy policies against the Privacy Act (APP 1.4, and the automated-decision rules in APP 1.7 to 1.9) using [Matilda](https://maincode.com/). Every verdict quotes the policy text it relies on, every quote is checked in code, and anything that can't be verified becomes `unsure` and goes to a person for review.

> Status: working end to end against the live Matilda API for all 8 requirements, in the web interface and the CLI. The audit log, evaluation set and reports are planned (see [Architecture](#architecture)). Not legal advice.

## Run it

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env          # add your Matilda API key (mc_live_... or mc_sa_...)
uv run ppauditor serve        # open http://127.0.0.1:8000
```

Then paste a link to a privacy policy and press **Check policy**, or upload a file, or select one of the three sample policies. Matilda checks all 8 requirements in about 10 to 20 seconds. Each answer is a plain question ("Does it say how to complain?"), a result (Covered, Partly covered, Not covered, or Needs a person to check), a one-line reason, and the quotes it relied on. "Show in policy" jumps to the highlighted text.

With no key in `.env`, the page asks for one under Settings. A key typed there is used for that check only and never stored. The JSON API is documented at `/api/docs`.

To create a key (opens a device login):

```bash
uv run matilda-key create-api-key --name ppauditor-dev --scopes api:chat
```

## The problem

Every organisation covered by the Privacy Act must publish a privacy policy that says specific things (APP 1.4). Since 10 December 2026, policies must also disclose automated decisions that significantly affect people (APPs 1.7 to 1.9). The OAIC is enforcing this: its [2026 privacy sweep](https://www.oaic.gov.au/privacy/privacy-guidance-for-organisations-and-government-agencies/organisations/privacy-sweep-2026) reviewed 60 policies and led to infringement notices.

Checking policies by hand is slow, and a chat model on its own isn't good enough for compliance work. It can state a requirement is met without evidence, and nobody can audit how it decided. This project treats the model as one step in a controlled workflow: its claims must point to the text, the code checks them, and uncertainty goes to a person instead of the report.

## What it checks

| ID | Requirement |
| --- | --- |
| 1.4(a) | Kinds of personal information collected and held |
| 1.4(b) | How it is collected and held |
| 1.4(c) | Purposes of collection, holding, use and disclosure |
| 1.4(d) | How to access and correct personal information |
| 1.4(e) | How to complain, and how complaints are handled |
| 1.4(f) | Whether overseas disclosure is likely |
| 1.4(g) | Which countries, if practicable |
| 1.7 | Automated decisions: information used and kinds of decisions (in force from 10 Dec 2026) |

The wording and the met/partial rules are in [`requirements.py`](src/ppauditor/requirements.py). Sources: [OAIC, the Australian Privacy Principles](https://oaic.gov.au/privacy/australian-privacy-principles/read-the-australian-privacy-principles/) and [OAIC, APP 1.7 to 1.9 fact sheet](https://www.oaic.gov.au/__data/assets/pdf_file/0021/269013/APP-1.7-1.9-Transparency-Obligation-Fact-Sheet.PDF).

## Architecture

The pipeline runs from a policy to a reviewed report. Matilda does only the reading and judging. Everything around it is plain code that can be tested and audited.

```mermaid
flowchart LR
    subgraph IN[Interfaces]
        UI[Web page]
        CLI[CLI]
        API[REST API]
    end

    UI --> API
    API --> ING
    CLI --> ING

    ING["1 Ingest<br/>fetch HTML/PDF, extract text,<br/>SHA-256 snapshot"] --> SEG["2 Segment<br/>numbered passages P1..Pn"]
    SEG --> ASSESS["3 Assess<br/>Matilda, one call per requirement,<br/>schema-constrained JSON"]
    ASSESS --> VER{"4 Verify<br/>every quote in its<br/>cited passage?"}
    VER -- yes --> REP["Report<br/>verdicts, quotes, highlights"]
    VER -- "no, or unsure" --> RQ["Review queue<br/>a person decides"]
    RQ --> REP

    LOG[("5 Audit log<br/>SQLite: hashes, prompt version,<br/>raw output, checks, overrides")]
    ING -.-> LOG
    ASSESS -.-> LOG
    VER -.-> LOG
    RQ -.-> LOG

    EVAL["Eval harness<br/>hand-labelled policies:<br/>accuracy, citation validity,<br/>hallucination rate"] -.-> ASSESS

    classDef planned stroke-dasharray: 5 5
    class LOG,EVAL,RQ planned
```

Dashed boxes are planned and not built yet.

| Stage | Module | What it does | Status |
| --- | --- | --- | --- |
| Ingest | [`ingest.py`](src/ppauditor/ingest.py) | Fetches a URL (respecting `robots.txt`) or reads a file. Extracts text with trafilatura (HTML) or pypdf (PDF), and stores raw bytes, text and SHA-256 hashes. | Built |
| Segment | [`segment.py`](src/ppauditor/segment.py) | Splits text into passages that are exact slices of the snapshot. Headings stay with their paragraph, and lists stay with their lead-in. | Built |
| Assess | [`assess.py`](src/ppauditor/assess.py) | Sends one requirement and all passages to Matilda via `Runner.run_object`, with a pydantic schema sent as `responseSchema`. Uses SDK retries for 429, 5xx and timeouts. Off-schema output becomes `unsure`. | Built |
| Verify | [`verify.py`](src/ppauditor/verify.py) | Checks each quote word for word in the cited passage. Any failure, or `met`/`partial` with no quote, downgrades the verdict to `unsure`. | Built |
| Interfaces | [`web.py`](src/ppauditor/web.py), [`cli.py`](src/ppauditor/cli.py) | FastAPI JSON API and a one-page UI (one box, one button, bundled samples, highlighted quotes), plus `ppauditor ingest / assess / serve`. | Built |
| Audit log | `audit.py` | Stores every run in SQLite: document hash, prompt version, raw response, verification results, and reviewer overrides with name and time. Reports can be reproduced and diffed. | Planned |
| Review queue | `review.py` | Lists `unsure` verdicts for a person to confirm or override, and records the decision. | Planned (the queue is computed in `verify.py` today) |
| Evaluation | `eval/` | Runs 25 to 30 hand-labelled policies and reports per-requirement accuracy, citation validity, unsupported-verdict rate, abstention, run-to-run stability and cost. Compares plain prompting with the full workflow. | Planned |
| Batch and tracking | | Audits a sector, like the OAIC sweep, and re-runs monthly to see which policies added APP 1.7 disclosures. | Stretch |

### Design decisions

- **One requirement per call.** Each prompt stays small and each verdict can be checked on its own. Calls run in parallel, three at a time.
- **Text in the prompt, not file upload.** Matilda API keys cover chat, not file upload. Sending extracted text also keeps exactly what the model saw.
- **Passages are exact slices.** Quote checks and highlights use character offsets into one hashed text, so nothing is matched approximately.
- **The location is part of the claim.** A real quote that cites the wrong passage still fails verification.
- **Abstain rather than guess.** `unsure` is a valid answer. The code also forces it whenever the evidence doesn't check out.
- **Reproducible runs.** Each assessment records the policy hash, prompt version and prompt hash, SDK version, mode and token usage. Matilda doesn't report which model answered, so runs record the date and SDK version instead.

## CLI

```bash
uv run ppauditor ingest https://example.com/privacy --out snapshots/      # passages, saved snapshot
uv run ppauditor assess tests/fixtures/retail_policy.html -r "1.4(e)" --dry-run   # prompt only, no API call
uv run ppauditor assess https://example.com/privacy -r "1.4(e)"            # verified verdict as JSON
```

## Development

```bash
uv run pytest
uv run ruff check .
```

The tests never call the live API. They run the real Matilda SDK against a mocked HTTP layer, and the web API against a fake runner. The sample policies in `tests/fixtures/` are fictional.

Built on Matilda by Maincode. This is an independent project, not affiliated with Maincode.
