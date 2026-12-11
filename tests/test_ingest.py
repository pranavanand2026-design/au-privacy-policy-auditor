from pathlib import Path

import httpx
import pytest

from ppauditor.ingest import (
    IngestError,
    build_snapshot,
    fetch_url,
    ingest,
    load_file,
    load_snapshot,
    save_snapshot,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_html_drops_navigation_and_footer():
    snap = load_file(FIXTURES / "retail_policy.html")
    assert snap.content_type == "html"
    assert "Cart" not in snap.text
    assert "All rights reserved" not in snap.text
    assert "We collect the following kinds of personal information:" in snap.text


def test_html_blocks_have_kinds():
    snap = load_file(FIXTURES / "retail_policy.html")
    kinds = {snap.block_text(b): b.kind for b in snap.blocks}
    assert kinds["Complaints"] == "heading"
    assert kinds["- your order history and product preferences."] == "list_item"


def test_pdf_reflows_wrapped_lines():
    snap = load_file(FIXTURES / "gym_policy.pdf")
    assert snap.content_type == "pdf"
    # The PDF wraps this sentence across two lines; extraction joins it back up.
    assert "at any time by speaking to staff at any club" in snap.text
    kinds = {snap.block_text(b): b.kind for b in snap.blocks}
    assert kinds["Access and correction"] == "heading"
    assert kinds["- bank account or card details for membership fees;"] == "list_item"


def test_block_offsets_match_text():
    for name in ("retail_policy.html", "clinic_policy.html", "gym_policy.pdf"):
        snap = load_file(FIXTURES / name)
        for block in snap.blocks:
            piece = snap.block_text(block)
            assert piece and piece == piece.strip()


def test_hash_is_stable_across_runs():
    a = load_file(FIXTURES / "clinic_policy.html")
    b = load_file(FIXTURES / "clinic_policy.html")
    assert a.text_sha256 == b.text_sha256
    assert a.raw_sha256 == b.raw_sha256
    assert len(a.text_sha256) == 64


def test_plain_text_reflow():
    raw = b"Contact us\nEmail privacy@example.com if you\nwant to complain.\n\nWe reply in 30 days."
    snap = build_snapshot(raw, "inline.txt", "txt")
    assert snap.content_type == "text"
    assert [snap.block_text(b) for b in snap.blocks] == [
        "Contact us",
        "Email privacy@example.com if you want to complain.",
        "We reply in 30 days.",
    ]


def test_empty_page_raises():
    with pytest.raises(IngestError):
        build_snapshot(b"<html><body><script>app()</script></body></html>", "x", "text/html")


def test_snapshot_round_trip(tmp_path):
    snap = load_file(FIXTURES / "gym_policy.pdf")
    folder = save_snapshot(snap, tmp_path)
    assert (folder / "raw.pdf").read_bytes() == snap.raw
    loaded = load_snapshot(folder)
    assert loaded.text == snap.text
    assert loaded.raw == snap.raw


def test_tampered_snapshot_is_rejected(tmp_path):
    folder = save_snapshot(load_file(FIXTURES / "clinic_policy.html"), tmp_path)
    path = folder / "snapshot.json"
    path.write_text(path.read_text().replace("Medicare", "Medicaid"))
    with pytest.raises(IngestError):
        load_snapshot(folder)


def _client(routes: dict[str, httpx.Response]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return routes.get(str(request.url), httpx.Response(404))

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_fetch_url_html():
    html = (FIXTURES / "retail_policy.html").read_bytes()
    client = _client(
        {
            "https://shop.example/privacy": httpx.Response(
                200, content=html, headers={"content-type": "text/html; charset=utf-8"}
            )
        }
    )
    snap = fetch_url("https://shop.example/privacy", client=client)
    assert snap.source == "https://shop.example/privacy"
    assert snap.content_type == "html"
    assert "Office of the Australian Information Commissioner" in snap.text


def test_fetch_url_pdf_by_content_type():
    pdf = (FIXTURES / "gym_policy.pdf").read_bytes()
    client = _client(
        {
            "https://gym.example/privacy": httpx.Response(
                200, content=pdf, headers={"content-type": "application/pdf"}
            )
        }
    )
    assert fetch_url("https://gym.example/privacy", client=client).content_type == "pdf"


def test_fetch_respects_robots():
    client = _client(
        {
            "https://shop.example/robots.txt": httpx.Response(
                200, text="User-agent: *\nDisallow: /privacy\n"
            ),
            "https://shop.example/privacy": httpx.Response(200, text="<html>hi</html>"),
        }
    )
    with pytest.raises(IngestError, match="robots.txt"):
        fetch_url("https://shop.example/privacy", client=client)


def test_fetch_http_error():
    with pytest.raises(IngestError, match="404"):
        fetch_url("https://shop.example/missing", client=_client({}))


def test_ingest_rejects_missing_file():
    with pytest.raises(IngestError):
        ingest("does/not/exist.html")
