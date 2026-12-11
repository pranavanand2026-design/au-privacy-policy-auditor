from pathlib import Path

from ppauditor.ingest import build_snapshot, load_file
from ppauditor.segment import format_passages, segment

FIXTURES = Path(__file__).parent / "fixtures"
ALL = ("retail_policy.html", "clinic_policy.html", "gym_policy.pdf")


def test_passages_are_exact_slices():
    for name in ALL:
        snap = load_file(FIXTURES / name)
        for p in segment(snap):
            assert snap.text[p.start : p.end] == p.text


def test_ids_are_sequential():
    passages = segment(load_file(FIXTURES / "retail_policy.html"))
    assert [p.id for p in passages] == [f"P{i}" for i in range(1, len(passages) + 1)]


def test_heading_stays_with_its_paragraph():
    passages = segment(load_file(FIXTURES / "retail_policy.html"))
    complaints = next(p for p in passages if p.heading == "Complaints")
    assert complaints.text.startswith("Complaints\n\nIf you believe")


def test_list_stays_with_lead_in():
    for name in ("retail_policy.html", "gym_policy.pdf"):
        passages = segment(load_file(FIXTURES / name))
        lists = [p for p in passages if "\n- " in p.text]
        assert len(lists) == 1
        assert lists[0].text.count("\n- ") == 3


def test_expected_passage_counts():
    counts = {name: len(segment(load_file(FIXTURES / name))) for name in ALL}
    assert counts == {"retail_policy.html": 7, "clinic_policy.html": 4, "gym_policy.pdf": 4}


def test_heading_is_inherited_by_later_passages():
    raw = b"Complaints\n\nEmail us.\n\nWe reply in 30 days."
    passages = segment(build_snapshot(raw, "x.txt", "txt"))
    assert [p.heading for p in passages] == ["Complaints", "Complaints"]


def test_long_paragraph_is_split_at_sentences():
    sentence = "We collect your name and email address for bookings. "
    raw = (sentence * 60).strip().encode()
    snap = build_snapshot(raw, "long.txt", "txt")
    passages = segment(snap, max_chars=400)
    assert len(passages) > 1
    for p in passages:
        assert len(p.text) <= 400
        assert p.text.endswith(".")
        assert snap.text[p.start : p.end] == p.text
    assert " ".join(p.text for p in passages) == snap.text


def test_format_passages():
    passages = segment(load_file(FIXTURES / "clinic_policy.html"))
    rendered = format_passages(passages)
    assert rendered.startswith("[P1] Banksia Health Clinic Privacy Policy")
    assert "[P3] 2. Automated decisions" in rendered
