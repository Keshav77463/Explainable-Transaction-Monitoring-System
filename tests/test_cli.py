import json
import io
from pathlib import Path

import pytest

from structuring.cli import main
from structuring import cli
from test_explainer import Fake


def test_cli_template_writes_complete_evidence_without_network(tmp_path):
    output = tmp_path / "nested" / "flags.json"
    assert main(["--out", str(output)]) == 0
    records = json.loads(output.read_text())
    assert [r["account_id"] for r in records] == [f"ACC-100{i}" for i in range(1, 7)]
    assert all(r["narrative_source"] == "template" and r["transactions"] for r in records)
    assert all(r["result"]["individual_credits_below_threshold"] for r in records)


def test_cli_bad_input_has_readable_error_without_traceback(tmp_path, capsys):
    path = tmp_path / "bad.json"
    path.write_text('{"reporting_threshold": -1, "rolling_window_hours": 72, "min_transaction_count": 3}')
    with pytest.raises(SystemExit) as exc:
        main(["--config", str(path), "--out", str(tmp_path / "flags.json")])
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert "reporting_threshold" in error and "Traceback" not in error


def test_cli_refuses_to_overwrite_input():
    before = Path("data/transactions.csv").read_bytes()
    with pytest.raises(SystemExit):
        main(["--out", "data/transactions.csv"])
    assert Path("data/transactions.csv").read_bytes() == before


def test_require_llm_reports_failure_but_preserves_evidence(tmp_path, monkeypatch):
    client = Fake([ConnectionError("offline")])
    monkeypatch.setattr(cli, "GroqClient", lambda **kwargs: client)
    output = tmp_path / "flags.json"
    assert main(["--provider", "groq", "--require-llm", "--min-interval", "0", "--out", str(output)]) == 2
    assert len(json.loads(output.read_text())) == 6
    assert len(client.prompts) == 1


@pytest.mark.parametrize("args", [["--min-interval", "-1"], ["--min-interval", "nan"],
                                  ["--max-retry-wait", "inf"], ["--require-llm"]])
def test_cli_invalid_options_exit_before_processing(args):
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2


def test_unicode_narrative_does_not_crash_legacy_windows_stdout(monkeypatch):
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(cli.sys, "stdout", stream)
    cli._print_console("A non\u2011breaking hyphen from the model")
    stream.flush()
    assert b"\\u2011" in raw.getvalue()
