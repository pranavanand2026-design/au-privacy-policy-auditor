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
import ipaddress
import os
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from importlib import resources
from pathlib import PurePath
from typing import Annotated, Any
from urllib.parse import urlsplit

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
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


def _friendly(exc: AssessError) -> str:
    """Turn an SDK failure into a sentence a reviewer can act on."""
    cause = exc.__cause__
    status = getattr(cause, "status", None)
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
        requirements: Annotated[
            str, Form(description="Comma-separated requirement IDs, or 'all'")
        ] = "all",
        sample: Annotated[str | None, Form()] = None,
        url: Annotated[str | None, Form()] = None,
        file: Annotated[UploadFile | None, File()] = None,
        api_key: Annotated[str | None, Form()] = None,
        purpose: Annotated[str, Form()] = "general",
    ) -> dict[str, Any]:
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
        key = (api_key or "").strip() or os.environ.get("MATILDA_API_KEY", "").strip()
        if not key:
            raise HTTPException(
                status_code=400,
                detail="This server has no Matilda API key. Add one under Settings, or set "
                "MATILDA_API_KEY before starting the server.",
            )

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
    import uvicorn

    uvicorn.run(create_app(), host=host, port=port)
