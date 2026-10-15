import json
from pathlib import Path

from wealth_advisor.bootstrap import build_registry
from wealth_advisor.config import PROJECT_ROOT
from wealth_advisor.hitl.checkpoint import FileDecision
from wealth_advisor.reporting import render_markdown, write_report
from wealth_advisor.tools.base import TransientToolError
from wealth_advisor.tools.client_data import ClientDataTool

STEPS = ["fetch_data", "analyze", "human_checkpoint", "advise", "persist_memory"]


def log_lines(report):
    path = Path(report.log_file)
    path = path if path.is_absolute() else PROJECT_ROOT / path
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_happy_path_clean_client(run, settings):
    report = run("C001")
    assert report.status == "success" and report.confidence == 1.0
    assert report.risk_score == 0 and report.anomalies == []
    assert report.human_review.outcome == "not_required"
    assert 3 <= len(report.recommendations) <= 6
    assert [t.step for t in report.execution_trace] == STEPS
    assert all(t.status == "success" for t in report.execution_trace)
    assert report.llm_used == "rule_based"
    assert any("no human review needed" in d for d in report.routing_decisions)

    json_path, md_path = write_report(report, settings.output_dir)
    assert json.loads(json_path.read_text(encoding="utf-8"))["client_id"] == "C001"
    assert "## Recommendations" in md_path.read_text(encoding="utf-8")


def test_happy_path_anomalies_client_with_auto_approve(run):
    report = run("C002")
    assert report.status == "success"
    assert report.human_review.required and report.human_review.outcome == "approved"
    assert report.human_review.reviewer == "auto-approve" and report.human_review.decided_at
    assert report.risk_score >= 60 and len(report.anomalies) == 13
    assert 3 <= len(report.recommendations) <= 6 and report.recommendations[0].priority == "urgent"
    assert "Marcus Webb" in report.summary


def test_messy_client_produces_partial_report(run):
    report = run("C003")
    assert report.status == "partial"
    assert report.confidence < 0.7 and report.confidence_notes
    assert report.data_quality.crm_status == "missing"
    assert report.client["risk_tolerance"] == "unknown" and report.client["risk_tolerance_source"] == "default"
    assert report.recommendations and report.metrics is not None
    assert any("continuing with partial data" in d for d in report.routing_decisions)
    assert any(r.action.startswith("Complete the client's CRM profile") for r in report.recommendations)


def test_abort_path(run, settings, decisions_file):
    path = decisions_file([{"action": "abort", "note": "Need to call the client first"}])
    report = run("C002", FileDecision(path))
    assert report.status == "aborted"
    assert report.recommendations == []
    statuses = {t.step: t.status for t in report.execution_trace}
    assert statuses["advise"] == "skipped" and statuses["persist_memory"] == "skipped"
    assert "Need to call the client first" in report.summary
    history = json.loads((settings.memory_dir / "C002.json").read_text(encoding="utf-8"))
    assert history["runs"] == [] and history["overrides"][0]["action"] == "abort"


def test_unknown_client_fails_cleanly(run):
    report = run("C999")
    assert report.status == "failed" and report.confidence == 0.0
    assert any("no data file for client 'C999'" in e for e in report.errors)
    assert [t.status for t in report.execution_trace] == ["failed", "skipped", "skipped", "skipped", "skipped"]
    assert render_markdown(report)  # still renders


def test_crm_outage_is_routed_and_lowers_confidence(run):
    report = run("C001", crm_failure_rate=1.0)
    assert report.status == "partial" and report.confidence == 0.8
    assert any("CRM unavailable after 3 attempt(s)" in d and "confidence lowered to 0.80" in d
               for d in report.routing_decisions)
    events = [line["event"] for line in log_lines(report)]
    assert events.count("tool_retry") == 2 and "fallback_used" in events


def test_transient_fetch_failure_triggers_step_retry(run, settings):
    class FlakyClientData(ClientDataTool):
        calls = 0

        def execute(self, *, client_id):
            FlakyClientData.calls += 1
            if FlakyClientData.calls <= 3:  # the whole first registry call (3 attempts) fails
                raise TransientToolError("disk busy")
            return super().execute(client_id=client_id)

    registry = build_registry(settings)
    registry.register(FlakyClientData(settings.clients_dir), replace=True)
    report = run("C001", registry=registry)
    assert report.status == "success"
    assert report.execution_trace[0].attempts == 2
    assert any(d.startswith("retry_step") for d in report.routing_decisions)


def test_log_file_has_structured_fields(run):
    report = run("C002")
    lines = log_lines(report)
    assert all({"ts", "level", "run_id", "client_id", "agent", "step", "event", "message"} <= line.keys() for line in lines)
    assert {line["run_id"] for line in lines} == {report.run_id}
    events = {line["event"] for line in lines}
    assert {"step_started", "tool_call", "routing_decision", "anomaly_detected", "human_decision",
            "step_completed", "fallback_used"} <= events
    tool_lines = [line for line in lines if line["event"] == "tool_call" and line.get("tool") == "crm"]
    assert tool_lines and tool_lines[-1]["agent"] == "data_fetcher" and tool_lines[-1]["step"] == "fetch_data"
