# AU Privacy Policy Auditor

Audits Australian privacy policies against the Privacy Act (APP 1.4 and the new automated-decision rules in APP 1.7 to 1.9) using [Matilda](https://maincode.com/). Every verdict quotes the policy text it relies on, unverified claims are flagged as `unsure`, and every run is logged for audit.

> Status: ingest and segmentation working; Matilda assessment next. Not legal advice.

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

Sources: [OAIC, the Australian Privacy Principles](https://oaic.gov.au/privacy/australian-privacy-principles/read-the-australian-privacy-principles/) and [OAIC, APP 1.7 to 1.9 fact sheet](https://www.oaic.gov.au/__data/assets/pdf_file/0021/269013/APP-1.7-1.9-Transparency-Obligation-Fact-Sheet.PDF).

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env          # then add your Matilda API key
uv run python scripts/smoke_test.py
```

To create an API key (opens a device login):

```bash
uv run matilda-key create-api-key --name ppauditor-dev --scopes api:chat
```

## Ingest a policy

Fetch a policy (web page or PDF, or a local file) and split it into numbered passages. Every later verdict cites these IDs.

```bash
uv run ppauditor ingest https://example.com/privacy --out snapshots/
uv run ppauditor ingest tests/fixtures/gym_policy.pdf --json
```

Each snapshot stores the raw file, the extracted text and its SHA-256 hash, so an audit can be re-run on exactly the same text. Fetching respects `robots.txt` unless you pass `--ignore-robots`.

## Development

```bash
uv run pytest
uv run ruff check .
```

Built on Matilda by Maincode. This is an independent project, not affiliated with Maincode.
