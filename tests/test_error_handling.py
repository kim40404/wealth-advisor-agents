import json

import pytest

import main
from wealth_advisor.bootstrap import build_orchestrator, build_registry
from wealth_advisor.hitl.checkpoint import AutoApprove
from wealth_advisor.memory.long_term import LongTermMemory
from wealth_advisor.tools.anomaly import DETECTORS, AnomalyDetectionTool

TXN = {"id": "t1", "timestamp": "2026-08-01T10:00:00", "amount": 50.0, "direction": "debit", "type": "card",
       "category": "groceries", "counterparty": "Kroger"}
HOLDING = {"symbol": "VTI", "asset_class": "equity", "diversified": True, "market_value": 10000, "cost_basis": 9000}


def client(**overrides):
    return {"client_id": "X1", "name": "Edge Case", "currency": "USD", "monthly_income": 5000,
            "transactions": [TXN], "holdings": [HOLDING], **overrides}


def test_malformed_json(run, client_file):
    report = run("X1", clients_dir=client_file("X1", raw='{"client_id": "X1", "transactions": [ }'))
    assert report.status == "failed"
    assert any("not valid JSON" in e for e in report.errors)


def test_top_level_must_be_an_object(run, client_file):
    report = run("X1", clients_dir=client_file("X1", raw="[1, 2, 3]"))
    assert report.status == "failed" and any("JSON object" in e for e in report.errors)


def test_missing_client_file_and_invalid_id(run):
    assert run("NOPE").status == "failed"
    report = run("../../etc/passwd")
    assert report.status == "failed" and any("invalid client id" in e for e in report.errors)


def test_empty_transaction_list(run, client_file):
    report = run("X1", clients_dir=client_file("X1", client(transactions=[])))
    assert report.status == "partial"
    assert report.metrics.monthly_cash_flow == [] and report.metrics.savings_rate_pct is None
    assert any("no transactions provided" in i.reason for i in report.data_quality.issues)
    assert report.recommendations


def test_all_transactions_invalid(run, client_file):
    bad = [{"id": "a", "amount": "x"}, {"id": "b", "timestamp": "not a date", "amount": 5}, "not even an object"]
    report = run("X1", clients_dir=client_file("X1", client(transactions=bad)))
    assert report.status == "partial"
    assert report.data_quality.transactions_valid == 0 and report.data_quality.transactions_received == 3
    assert any("no valid transactions" in n for n in report.confidence_notes)


def test_no_holdings(run, client_file):
    report = run("X1", clients_dir=client_file("X1", client(holdings=None)))
    assert report.status == "partial"
    assert report.metrics.total_portfolio_value == 0 and report.metrics.cash_buffer_months is None
    assert not [a for a in report.anomalies if a.category == "portfolio"]


def test_unknown_base_currency_and_missing_income(run, client_file):
    report = run("X1", clients_dir=client_file("X1", client(currency="ZZZ", monthly_income=None)))
    assert report.status == "partial" and report.client["currency"] == "USD"
    assert report.metrics.income_source in ("observed", "none")


def test_crm_timeout_degrades_gracefully(run):
    report = run("C001", crm_timeout=True, crm_timeout_s=0.1)
    assert report.status == "partial" and report.data_quality.crm_status == "unavailable"
    assert any("timed out" in i.reason for i in report.data_quality.issues)


def test_missing_market_data(run, tmp_path):
    report = run("C001", benchmarks_path=tmp_path / "missing.json")
    assert report.status == "partial" and report.metrics.benchmark is None
    assert report.data_quality.market_status == "unavailable"


def test_broken_detector_degrades_analysis_not_the_run(run, settings):
    def boom(d, th):
        raise RuntimeError("bad rule")

    registry = build_registry(settings)
    registry.register(AnomalyDetectionTool(detectors=(boom, *DETECTORS)), replace=True)
    report = run("C002", registry=registry)
    assert report.status == "partial" and len(report.anomalies) == 13
    assert any("boom" in w for w in report.warnings)


def test_advisor_crash_continues_with_partial_report(run, monkeypatch):
    def crash(*args, **kwargs):
        raise RuntimeError("template bug")

    monkeypatch.setattr("wealth_advisor.agents.advisor.build_recommendations", crash)
    report = run("C002")
    assert report.status == "partial" and report.recommendations == []
    assert report.anomalies and report.risk_score == 71  # analysis is still delivered
    statuses = {t.step: t.status for t in report.execution_trace}
    assert statuses["advise"] == "failed" and statuses["persist_memory"] == "success"
    assert any(d.startswith("continue_without_step: advise failed") for d in report.routing_decisions)


def test_unavailable_memory_store_does_not_stop_the_run(settings):
    class BrokenMemory(LongTermMemory):
        def load(self, client_id):
            raise PermissionError("memory volume not mounted")

        def save(self, history):
            raise PermissionError("memory volume not mounted")

    report = build_orchestrator(settings, AutoApprove(), memory=BrokenMemory()).process("C001")
    assert report.status == "partial" and report.confidence == 0.95
    assert {t.step: t.status for t in report.execution_trace}["persist_memory"] == "failed"
    assert report.recommendations


def test_corrupt_memory_file_is_quarantined(run, settings):
    settings.memory_dir.mkdir(parents=True)
    (settings.memory_dir / "C001.json").write_text("{corrupt", encoding="utf-8")
    report = run("C001")
    assert report.status == "success"
    assert (settings.memory_dir / "C001.corrupt.json").exists()
    assert json.loads((settings.memory_dir / "C001.json").read_text(encoding="utf-8"))["runs"]


# --------------------------------------------------------------------------- CLI
@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "setup_logging", lambda level: None)  # keep handlers off pytest's streams

    def _cli(*args):
        return main.main([*args, "--output-dir", str(tmp_path / "out"), "--memory-dir", str(tmp_path / "mem"), "--no-llm"])

    return _cli


def test_cli_unknown_client_returns_error_code_without_traceback(cli, tmp_path, capsys):
    assert cli("--client", "C999", "--auto-approve") == 1
    out = capsys.readouterr()
    assert "FAILED" in out.out and "Traceback" not in out.out + out.err
    assert (tmp_path / "out" / "C999_report.json").exists()


def test_cli_success(cli, tmp_path):
    assert cli("--client", "C001", "--auto-approve", "--simulate-failures", "crm_failure_rate=1.0") == 0
    report = json.loads((tmp_path / "out" / "C001_report.json").read_text(encoding="utf-8"))
    assert report["status"] == "partial"


@pytest.mark.parametrize("args", [
    ["--client", "C001", "--auto-approve", "--simulate-failures", "crm_failure_rate=2"],
    ["--client", "C001", "--auto-approve", "--simulate-failures", "explode=1"],
    ["--client", "../x", "--auto-approve"],
    ["--client", "C001"],  # stdin is not a TTY under pytest and no non-interactive mode was chosen
])
def test_cli_rejects_bad_arguments(cli, args):
    with pytest.raises(SystemExit) as exc:
        cli(*args)
    assert exc.value.code == 2


def test_parse_simulation():
    assert main.parse_simulation(["crm_failure_rate=0.7,crm_timeout", "seed=7", "crm_missing=false"]) == {
        "crm_failure_rate": 0.7, "crm_timeout": True, "crm_seed": 7, "crm_missing": False}
