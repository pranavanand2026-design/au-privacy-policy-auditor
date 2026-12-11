# AU Privacy Policy Auditor

A compliance check for Australian privacy policies, built on [Matilda](https://maincode.com/). Paste a link, and in about 15 seconds you see which Privacy Act requirements the policy covers, each backed by the exact sentences that prove it.

**Live demo: [privacy-policy-checker on Cloud Run](https://privacy-policy-checker-kuqoaf5pea-ts.a.run.app)**. Paste any Australian privacy policy link and press Check policy.

## The problem

Every organisation covered by the Privacy Act has to publish a privacy policy that says specific things: what it collects, why, how people can access or correct their data, how to complain, and whether data goes overseas (APP 1.4). Since 10 December 2026 it also has to explain any automated decisions that significantly affect people (APP 1.7). The OAIC is actively checking: its [2026 privacy sweep](https://www.oaic.gov.au/privacy/privacy-guidance-for-organisations-and-government-agencies/organisations/privacy-sweep-2026) reviewed 60 policies and led to infringement notices.

Today that check is done by hand. Someone reads a long policy line by line against a list of rules, and the result is an opinion that's hard to audit later. In compliance, an answer is only useful if you can show where it came from.

## What we built

A workflow that puts Matilda's reading and judgement inside a process a compliance team can trust:

1. **Read the policy.** It takes a link, a PDF or a file, keeps a fingerprinted copy, and numbers every passage.
2. **Ask Matilda one question at a time.** For each requirement, Matilda returns a verdict, a short reason, and the exact quotes it relied on.
3. **Check the evidence.** Code looks for every quote, word for word, in the passage Matilda named.
4. **Show the result.** A plain-English answer per requirement, with the quotes highlighted in the policy. Anything that can't be proven is marked "Needs a person to check".

It checks these 8 requirements:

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

## What it achieves

- **A full check in seconds.** All 8 requirements come back in about 10 to 20 seconds.
- **Every answer is backed by evidence.** Each "Covered" or "Partly covered" points to the sentences in the policy, and one click jumps to them.
- **Nothing unproven is shown as fact.** If a quote can't be found word for word, the answer is flagged for a person to check.
- **Long policies are read in full.** Policies too long for one request are read in parts and the answers combined, so a clause on page 40 still counts. In testing, a 261-passage policy was read in 4 parts and the complaints clause near the end was found and verified.
- **Every run can be retraced.** Each answer carries the policy fingerprint, the exact prompt and its version, and the time, so a result can be explained later.

## What the workflow adds

Matilda does the reading and the judgement. The workflow around it adds the things a regulated business needs before it can rely on an answer:

- **Proof, not just an answer.** Results come with quotes that are checked in code.
- **A clear line between sure and unsure.** "Needs a person to check" is a valid result, so people spend their time on the cases that need them.
- **An audit trail.** The policy, the prompt and the answer travel together, so any result can be checked again.
- **Rules that are easy to update.** Requirements live in one file, so new obligations, like APP 1.7, are added without touching the rest.

The same pattern (read, ask, prove, flag) fits other compliance work, such as checking contracts, grant conditions or product disclosures.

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
