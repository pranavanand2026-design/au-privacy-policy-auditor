"""Web interface: a small FastAPI app that serves one page and a JSON API.

    uv run ppauditor serve            # then open http://127.0.0.1:8000

Endpoints:
- GET  /api/config        whether the server has a key, and the bundled sample policies
- GET  /api/requirements  the checks the auditor knows
- POST /api/ingest        policy in (URL, file or sample), numbered passages out; no Matilda call
- POST /api/prompt        the exact prompt one requirement would send; free
- POST /api/audit         run the chosen requirements through Matilda, verify every citation

The Matilda key comes from MATILDA_API_KEY (or .env), or from the Settings field on the page.
A key sent from the page is used for that request only: it is never logged or stored.
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import os
import socket
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from importlib import resources
from pathlib import PurePath
from typing import Annotated, Any
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse

from .assess import AssessError, ObjectRunner, assess, build_prompt
from .ingest import MAX_BYTES, IngestError, Snapshot, build_snapshot, fetch_url
from .requirements import REQUIREMENTS, get_requirement
from .segment import Passage, segment
from .verify import verify

MAX_PARALLEL_CALLS = 3

# Fictional policies bundled with the app so anyone can try it in one click.
SAMPLES = {
    "retail": ("retail_policy.html", "Online shop (fictional)", "Covers most of APP 1.4"),
    "clinic": ("clinic_policy.html", "Health clinic (fictional)", "Gaps, plus automated decisions"),
    "gym": ("gym_policy.pdf", "Gym chain, PDF (fictional)", "Short policy with gaps"),
}

RunnerFactory = Callable[[str], AbstractAsyncContextManager[ObjectRunner]]


@asynccontextmanager
async def matilda_runner(api_key: str) -> AsyncIterator[ObjectRunner]:
    from matilda_agent_sdk import Runner

    from .client import make_client
    from .config import Settings

    base_url = os.environ.get("MATILDA_API_BASE_URL", "").strip() or None
    async with make_client(Settings(api_key=api_key, base_url=base_url)) as client:
        yield Runner(client)


def _check_public_url(url: str) -> None:
    """Refuse URLs that point at this machine or a private network."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise IngestError("Enter a full http(s) URL.")
    try:
        infos = socket.getaddrinfo(parts.hostname, None)
    except socket.gaierror as exc:
        raise IngestError(f"Could not resolve {parts.hostname}.") from exc
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved:
            raise IngestError("That URL points to a private or local address.")


class RateLimiter:
    """In-memory limits on audits paid for with the server's key.

    One process only, which is all a small demo host runs. Counters reset when
    the server restarts.
    """

    def __init__(self, per_ip_per_hour: int, per_day: int, clock=time.monotonic) -> None:
        self.per_ip_per_hour = per_ip_per_hour
        self.per_day = per_day
        self.clock = clock
        self._by_ip: dict[str, deque[float]] = {}
        self._all: deque[float] = deque()

    def check(self, ip: str) -> str | None:
        """Record one audit for `ip`, or return why it is refused."""
        now = self.clock()
        hits = self._by_ip.setdefault(ip, deque())
        while hits and now - hits[0] > 3600:
            hits.popleft()
        while self._all and now - self._all[0] > 86400:
            self._all.popleft()
        if len(self._all) >= self.per_day:
            return "This demo has reached its daily limit. Please try again tomorrow."
        if len(hits) >= self.per_ip_per_hour:
            return "You've run a lot of checks in the last hour. Please try again later."
        hits.append(now)
        self._all.append(now)
        return None


def _client_ip(request: Request) -> str:
    # Hosts such as Render put the visitor's address first in X-Forwarded-For.
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _error_details(response_text: str) -> str:
    try:
        body = json.loads(response_text)
    except ValueError:
        return response_text[:300] or "no details given."
    details = body.get("error_details") or body.get("message") or body.get("error")
    if isinstance(details, list):
        details = "; ".join(str(d) for d in details)
    return str(details)[:300]


def _friendly(exc: AssessError) -> str:
    """Turn an SDK failure into a sentence a reviewer can act on."""
    cause = exc.__cause__
    status = getattr(cause, "status", None)
    if status == 400:
        detail = _error_details(getattr(cause, "response_text", ""))
        return f"Matilda rejected the request: {detail}"
    if status in (401, 403):
        return "Matilda did not accept the API key. Check it and try again."
    if status == 429 or type(cause).__name__ == "QuotaExceededError":
        return "Matilda's usage limit was reached. Wait a moment, or check the key's quota."
    return f"Matilda could not be reached or returned an error ({exc})."


def _passages_json(passages: list[Passage]) -> list[dict[str, Any]]:
    return [p.model_dump() for p in passages]


def _snapshot_json(snapshot: Snapshot) -> dict[str, Any]:
    return snapshot.model_dump(include={"source", "fetched_at", "content_type", "text_sha256"})


def create_app(
    runner_factory: RunnerFactory = matilda_runner,
    url_guard: Callable[[str], None] = _check_public_url,
    load_env: bool = True,
) -> FastAPI:
    if load_env:
        load_dotenv()
    app = FastAPI(title="AU Privacy Policy Auditor", docs_url="/api/docs", redoc_url=None)
    limiter = RateLimiter(
        per_ip_per_hour=_env_int("AUDITS_PER_HOUR_PER_IP", 10),
        per_day=_env_int("AUDITS_PER_DAY", 200),
    )

    def access_code() -> str:
        return os.environ.get("ACCESS_CODE", "").strip()

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    async def load(
        url: str | None, file: UploadFile | None, sample: str | None = None
    ) -> tuple[Snapshot, list[Passage]]:
        try:
            if sample:
                if sample not in SAMPLES:
                    raise IngestError(f"Unknown sample {sample!r}.")
                name = SAMPLES[sample][0]
                raw = resources.files("ppauditor.static").joinpath("samples", name).read_bytes()
                snapshot = build_snapshot(raw, f"sample: {name}", PurePath(name).suffix)
            elif file is not None and file.filename:
                raw = await file.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    raise IngestError("File is larger than 10 MB.")
                hint = f"{PurePath(file.filename).suffix} {file.content_type or ''}"
                snapshot = build_snapshot(raw, file.filename, hint)
            elif url and url.strip():
                url_guard(url.strip())
                snapshot = await asyncio.to_thread(fetch_url, url.strip())
            else:
                raise IngestError("Paste a link to a privacy policy, or upload a file.")
        except IngestError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return snapshot, segment(snapshot)

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return resources.files("ppauditor.static").joinpath("index.html").read_text("utf-8")

    @app.get("/api/config")
    def config() -> dict[str, Any]:
        return {
            "has_server_key": bool(os.environ.get("MATILDA_API_KEY", "").strip()),
            "requires_access_code": bool(access_code()),
            "samples": [{"id": k, "name": v[1], "note": v[2]} for k, v in SAMPLES.items()],
        }

    @app.get("/api/requirements")
    def requirements() -> list[dict[str, str]]:
        return [
            {
                "id": r.id,
                "title": r.title,
                "question": r.question,
                "text": r.text,
                "source": r.source,
            }
            for r in REQUIREMENTS
        ]

    @app.post("/api/ingest")
    async def ingest_policy(
        url: Annotated[str | None, Form()] = None,
        file: Annotated[UploadFile | None, File()] = None,
        sample: Annotated[str | None, Form()] = None,
    ) -> dict[str, Any]:
        snapshot, passages = await load(url, file, sample)
        return {
            "snapshot": _snapshot_json(snapshot),
            "text": snapshot.text,
            "passages": _passages_json(passages),
        }

    @app.post("/api/prompt")
    async def prompt_preview(
        requirement: Annotated[str, Form()],
        url: Annotated[str | None, Form()] = None,
        file: Annotated[UploadFile | None, File()] = None,
        sample: Annotated[str | None, Form()] = None,
    ) -> dict[str, str]:
        try:
            req = get_requirement(requirement)
        except KeyError as exc:
            raise HTTPException(status_code=422, detail=exc.args[0]) from exc
        _, passages = await load(url, file, sample)
        return {"requirement": req.id, "prompt": build_prompt(req, passages)}

    @app.post("/api/audit")
    async def audit(
        request: Request,
        requirements: Annotated[
            str, Form(description="Comma-separated requirement IDs, or 'all'")
        ] = "all",
        sample: Annotated[str | None, Form()] = None,
        url: Annotated[str | None, Form()] = None,
        file: Annotated[UploadFile | None, File()] = None,
        api_key: Annotated[str | None, Form()] = None,
        purpose: Annotated[str, Form()] = "general",
        code: Annotated[str | None, Form(alias="access_code")] = None,
    ) -> dict[str, Any]:
        expected = access_code()
        if expected and not hmac.compare_digest((code or "").strip(), expected):
            raise HTTPException(status_code=401, detail="Enter the access code you were given.")
        try:
            if requirements.strip().lower() in ("", "all"):
                reqs = list(REQUIREMENTS)
            else:
                reqs = [get_requirement(r.strip()) for r in requirements.split(",") if r.strip()]
        except KeyError as exc:
            raise HTTPException(status_code=422, detail=exc.args[0]) from exc
        if not reqs:
            raise HTTPException(status_code=422, detail="Choose at least one requirement.")
        if purpose not in ("general", "analysis"):
            raise HTTPException(status_code=422, detail="purpose must be general or analysis")
        own_key = (api_key or "").strip()
        key = own_key or os.environ.get("MATILDA_API_KEY", "").strip()
        if not key:
            raise HTTPException(
                status_code=400,
                detail="This server has no Matilda API key. Add one under Settings, or set "
                "MATILDA_API_KEY before starting the server.",
            )

        if not own_key:
            refusal = limiter.check(_client_ip(request))
            if refusal:
                raise HTTPException(status_code=429, detail=refusal)

        snapshot, passages = await load(url, file, sample)
        limit = asyncio.Semaphore(MAX_PARALLEL_CALLS)

        async with runner_factory(key) as runner:

            async def one(req):
                async with limit:
                    result = await assess(runner, snapshot, passages, req, purpose=purpose)
                return verify(result, passages)

            try:
                results = await asyncio.gather(*(one(r) for r in reqs))
            except AssessError as exc:
                raise HTTPException(status_code=502, detail=_friendly(exc)) from exc

        return {
            "snapshot": _snapshot_json(snapshot),
            "text": snapshot.text,
            "passages": _passages_json(passages),
            "results": [r.model_dump(exclude={"assessment": {"prompt"}}) for r in results],
            "needs_review": sum(r.needs_review for r in results),
        }

    return app


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Start the server. HOST and PORT env vars override the defaults (hosts set PORT)."""
    host = os.environ.get("HOST", host)
    port = _env_int("PORT", port)
    import uvicorn

    uvicorn.run(create_app(), host=host, port=port)
