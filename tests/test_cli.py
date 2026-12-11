import json
from pathlib import Path

from ppauditor.cli import main

FIXTURES = Path(__file__).parent / "fixtures"


def test_cli_prints_passages(capsys):
    assert main(["ingest", str(FIXTURES / "clinic_policy.html")]) == 0
    out = capsys.readouterr().out
    assert "[P2] 1. Information we hold" in out


def test_cli_json_and_save(tmp_path, capsys):
    code = main(["ingest", str(FIXTURES / "gym_policy.pdf"), "--json", "--out", str(tmp_path)])
    assert code == 0
    passages = json.loads(capsys.readouterr().out)
    assert passages[0]["id"] == "P1"
    saved = list(tmp_path.glob("*/passages.json"))
    assert len(saved) == 1


def test_cli_missing_file(capsys):
    assert main(["ingest", "nope.html"]) == 1
    assert "No such file" in capsys.readouterr().err


def test_cli_assess_dry_run_needs_no_key(monkeypatch, capsys):
    monkeypatch.delenv("MATILDA_API_KEY", raising=False)
    code = main(["assess", str(FIXTURES / "retail_policy.html"), "--dry-run"])
    assert code == 0
    out = capsys.readouterr().out
    assert "APP 1.4(e) (Complaints)" in out
    assert "[P6] Complaints" in out
