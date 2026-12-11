import json
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ppauditor.assess import Verdict
from ppauditor.web import _check_public_url, create_app

FIXTURES = Path(__file__).parent / "fixtures"

ANSWERS = {
    "1.4(e)": {
        "verdict": "met",
        "citations": [{"passage_id": "P6", "quote": "aim to resolve it within 30 days"}],
        "reason": "Gives a complaints contact and handling timeframe.",
    },
    "1.4(f)": {
        "verdict": "met",
        "citations": [{"passage_id": "P7", "quote": "recipients in Japan and Canada"}],
        "reason": "Invented quote, should be downgraded.",
    },
}


class FakeRunner:
    def __init__(self):
        self.keys = []

    async def run_object(self, agent, prompt, schema, **kwargs):
        req_id = prompt.split("Requirement APP ", 1)[1].split(" ", 1)[0]
        answer = ANSWERS.get(req_id, {"verdict": "missing", "citations": [], "reason": "None."})
        return SimpleNamespace(
            object=Verdict.model_validate(answer),
            final_output=json.dumps(answer),
            usage=SimpleNamespace(output_tokens=10),
        )


@pytest.fixture
def client():
    seen_keys = []

    @asynccontextmanager
    async def factory(key):
        seen_keys.append(key)
        yield FakeRunner()

    app = create_app(runner_factory=factory, url_guard=lambda url: None, load_env=False)
    test_client = TestClient(app)
    test_client.seen_keys = seen_keys
    return test_client


def upload(name="retail_policy.html"):
    path = FIXTURES / name
    return {"file": (path.name, path.read_bytes(), "text/html")}


def test_index_page(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Privacy Policy Checker" in resp.text


def test_requirements(client):
    ids = [r["id"] for r in client.get("/api/requirements").json()]
    assert ids[0] == "1.4(a)" and "1.7" in ids


def test_ingest_upload(client):
    data = client.post("/api/ingest", files=upload()).json()
    assert data["snapshot"]["content_type"] == "html"
    assert data["passages"][5]["id"] == "P6"


def test_ingest_needs_input(client):
    resp = client.post("/api/ingest", data={})
    assert resp.status_code == 422
    assert "link" in resp.json()["detail"]


def test_prompt_preview(client):
    resp = client.post("/api/prompt", data={"requirement": "1.4(e)"}, files=upload())
    assert "APP 1.4(e)" in resp.json()["prompt"]


def test_audit_needs_key(client, monkeypatch):
    monkeypatch.delenv("MATILDA_API_KEY", raising=False)
    resp = client.post("/api/audit", data={"requirements": "1.4(e)"}, files=upload())
    assert resp.status_code == 400


def test_audit_verifies_and_downgrades(client):
    resp = client.post(
        "/api/audit",
        data={"requirements": "1.4(e),1.4(f),1.7", "api_key": "mc_live_x"},
        files=upload(),
    )
    data = resp.json()
    verdicts = {r["assessment"]["requirement_id"]: r["final_verdict"] for r in data["results"]}
    assert verdicts == {"1.4(e)": "met", "1.4(f)": "unsure", "1.7": "missing"}
    assert data["needs_review"] == 1
    assert "prompt" not in data["results"][0]["assessment"]
    assert client.seen_keys == ["mc_live_x"]
    check = data["results"][0]["checks"][0]
    assert data["text"][check["start"] : check["end"]] == "aim to resolve it within 30 days"


def test_audit_rejects_unknown_requirement(client):
    resp = client.post(
        "/api/audit", data={"requirements": "9.9", "api_key": "mc_live_x"}, files=upload()
    )
    assert resp.status_code == 422


def test_url_guard_blocks_local_addresses():
    from ppauditor.ingest import IngestError

    for url in ("http://127.0.0.1/privacy", "http://localhost:8000/", "ftp://example.com"):
        with pytest.raises(IngestError):
            _check_public_url(url)


def test_config_lists_samples(client, monkeypatch):
    monkeypatch.delenv("MATILDA_API_KEY", raising=False)
    cfg = client.get("/api/config").json()
    assert cfg["has_server_key"] is False
    assert {s["id"] for s in cfg["samples"]} == {"retail", "clinic", "gym"}


def test_audit_sample_with_server_key(client, monkeypatch):
    monkeypatch.setenv("MATILDA_API_KEY", "mc_sa_server")
    data = client.post("/api/audit", data={"sample": "retail"}).json()
    assert len(data["results"]) == 8  # all requirements by default
    assert data["snapshot"]["source"] == "sample: retail_policy.html"
    assert client.seen_keys == ["mc_sa_server"]


def test_unknown_sample(client):
    resp = client.post("/api/audit", data={"sample": "nope", "api_key": "mc_live_x"})
    assert resp.status_code == 422


def test_requirements_have_plain_questions(client):
    for r in client.get("/api/requirements").json():
        assert r["question"].endswith("?")


def test_access_code_required_when_set(client, monkeypatch):
    monkeypatch.setenv("ACCESS_CODE", "letmein")
    monkeypatch.setenv("MATILDA_API_KEY", "mc_sa_server")
    assert client.get("/api/config").json()["requires_access_code"] is True
    assert client.post("/api/audit", data={"sample": "retail"}).status_code == 401
    wrong = client.post("/api/audit", data={"sample": "retail", "access_code": "nope"})
    assert wrong.status_code == 401
    ok = client.post("/api/audit", data={"sample": "retail", "access_code": "letmein"})
    assert ok.status_code == 200


def test_rate_limit_on_server_key(monkeypatch):
    monkeypatch.setenv("MATILDA_API_KEY", "mc_sa_server")
    monkeypatch.setenv("AUDITS_PER_HOUR_PER_IP", "2")
    monkeypatch.delenv("ACCESS_CODE", raising=False)

    @asynccontextmanager
    async def factory(key):
        yield FakeRunner()

    c = TestClient(create_app(runner_factory=factory, load_env=False))
    codes = [c.post("/api/audit", data={"sample": "gym"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    # Someone using their own key is not limited by the server's budget.
    own = c.post("/api/audit", data={"sample": "gym", "api_key": "mc_live_own"})
    assert own.status_code == 200


def test_rate_limiter_windows():
    from ppauditor.web import RateLimiter

    now = [0.0]
    limiter = RateLimiter(per_ip_per_hour=1, per_day=2, clock=lambda: now[0])
    assert limiter.check("a") is None
    assert limiter.check("a") is not None
    now[0] = 3601
    assert limiter.check("a") is None
    assert "daily" in limiter.check("b")


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_400_error_shows_matilda_details():
    from matilda_agent_sdk import MatildaAgentRunError

    from ppauditor.assess import AssessError
    from ppauditor.web import _friendly

    body = (
        '{"statusCode":400,"error_details":'
        '["the last message content must be at most 50000 characters"]}'
    )
    try:
        raise AssessError("failed") from MatildaAgentRunError(400, body)
    except AssessError as exc:
        assert "at most 50000 characters" in _friendly(exc)
