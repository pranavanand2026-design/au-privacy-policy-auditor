# AU Privacy Policy Auditor

Checks Australian privacy policies against the Privacy Act (APP 1.4, and the automated-decision rules in APP 1.7 to 1.9) using [Matilda](https://maincode.com/). Every verdict quotes the policy text it relies on, every quote is checked in code, and anything that can't be verified becomes `unsure` and goes to a person for review.

> Status: working end to end against the live Matilda API for all 8 requirements, in the web interface and the CLI. A run log, review screen and evaluation set are next (see [Architecture](#architecture)). Not legal advice.

## Run it

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env          # add your Matilda API key (mc_live_... or mc_sa_...)
uv run ppauditor serve        # open http://127.0.0.1:8000
```

Then paste a link to a privacy policy and press **Check policy**, or upload a file. Matilda checks all 8 requirements in about 10 to 20 seconds. Each answer is a plain question ("Does it say how to complain?"), a result (Covered, Partly covered, Not covered, or Needs a person to check), a one-line reason, and the quotes it relied on. "Show in policy" jumps to the highlighted text.

With no key in `.env`, the page asks for one under Settings. A key typed there is used for that check only and never stored. The JSON API is documented at `/api/docs`.

To create a key (opens a device login):

```bash
uv run matilda-key create-api-key --name ppauditor-dev --scopes api:chat
```

## Host it on Google Cloud Run

The repo includes a `Dockerfile` and a deploy script, [`deploy/cloud-run.sh`](deploy/cloud-run.sh). It deploys to Sydney (`australia-southeast1`), so the demo runs in Australia.

1. Open [Cloud Shell](https://shell.cloud.google.com) in your Google Cloud project. Billing must be turned on.
2. Clone the repo and run the script:

   ```bash
   git clone https://github.com/pranavanand2026-design/au-privacy-policy-auditor.git
   cd au-privacy-policy-auditor
   bash deploy/cloud-run.sh <your-project-id>
   ```

3. When asked, paste your Matilda API key. It goes into Secret Manager, and is never written to disk or committed.
4. After about 5 minutes the script prints the live URL (`https://privacy-policy-checker-....run.app`).

To ship new code later, pull and run the script again. It keeps the stored key.

The script also gives the build service account the Cloud Run Builder role (`roles/run.builder`). New projects don't grant it by default, and without it the build fails with `storage.objects.get` denied.

To protect your Matilda credits, checks are capped at 10 per hour per visitor and 100 a day (`AUDITS_PER_HOUR_PER_IP`, `AUDITS_PER_DAY`). To also require an access code, set an `ACCESS_CODE` environment variable on the service; the page will then ask for it. The service scales to zero when idle, so it costs nothing between visits. The first visit after a quiet spell takes a few seconds while it starts. Cloud Run's free tier covers 2 million requests and 180,000 vCPU-seconds a month ([pricing](https://cloud.google.com/run/pricing)), far more than a demo uses.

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

```mermaid
%%{init: {"theme": "base", "themeVariables": {"primaryColor": "#ffffff", "primaryBorderColor": "#c9ccd1", "primaryTextColor": "#1c1e21", "lineColor": "#8a8f98"}}}%%
flowchart LR
    A["Privacy policy<br/>link, PDF or file"] --> B["Split into<br/>numbered passages"]
    B --> C["Matilda checks<br/>each requirement"]
    C --> D{"Quotes found<br/>in the policy?"}
    D -- yes --> E["Result<br/>with highlighted quotes"]
    D -- no --> F["Flag for a<br/>person to check"]

    classDef matilda fill:#e8f0f6,stroke:#1f5f8b,color:#1c1e21
    classDef ok fill:#e4f3e9,stroke:#1e7a46,color:#1c1e21
    classDef flag fill:#e9e9f6,stroke:#4b4f8a,color:#1c1e21
    class C matilda
    class E ok
    class F flag
```

Matilda only reads and judges. Everything around it is plain code that can be tested.

| Step | Code | What it does |
| --- | --- | --- |
| Split | [`ingest.py`](src/ppauditor/ingest.py), [`segment.py`](src/ppauditor/segment.py) | Fetches the policy, extracts the text, saves a hashed copy, and numbers each passage (P1, P2, ...). |
| Check | [`assess.py`](src/ppauditor/assess.py) | Asks Matilda about one requirement at a time. The answer must be a verdict, a reason, and quotes with passage numbers. |
| Verify | [`verify.py`](src/ppauditor/verify.py) | Looks for every quote, word for word, in the passage it names. If any quote is missing, the answer is flagged instead of shown as fact. |
| Show | [`web.py`](src/ppauditor/web.py) | The web page and JSON API. |

**Next:** a log of every run, a review screen for flagged answers, and a hand-labelled test set to measure accuracy.

### Design decisions

- **One requirement per call.** Each prompt stays small and each verdict can be checked on its own. Calls run in parallel, three at a time.
- **Long policies are read in parts.** Matilda takes at most 50,000 characters per message, so a long policy is split, in order, into parts that fit. Each part is checked and the answers merged: found in any part wins, and "not covered" needs every part to agree. Past 6 parts (about 250,000 characters), only the passages most relevant to the requirement are kept, and a "not covered" becomes "needs a person to check".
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
