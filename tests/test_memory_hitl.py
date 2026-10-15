from datetime import datetime, timezone

import pytest

from wealth_advisor.hitl.checkpoint import AutoApprove, CheckpointError, CLIApproval, FileDecision
from wealth_advisor.memory.long_term import JSONFileMemory
from wealth_advisor.memory.short_term import SessionMemory
from wealth_advisor.models import Anomaly, ClientHistory, ReviewRequest, RunSummary


def anomaly_id(report, anomaly_type):
    return next(a.id for a in report.anomalies if a.type == anomaly_type)


def by_id(report):
    return {a.id: a for a in report.anomalies}


@pytest.fixture
def c002_ids(run, tmp_path):
    probe = run("C002", memory_dir=tmp_path / "probe-memory")  # separate memory: does not affect the test
    return {t: anomaly_id(probe, t) for t in ("duplicate_transaction", "zscore_outlier", "allocation_mismatch")}


# --------------------------------------------------------------------------- HITL + long-term memory
def test_dismissed_anomaly_is_remembered_and_shown_as_previously_dismissed(run, settings, decisions_file, c002_ids):
    dup = c002_ids["duplicate_transaction"]
    path = decisions_file([{"action": "dismiss", "anomaly_id": dup, "note": "two cars, two fill-ups"}])

    first = run("C002", FileDecision(path))
    assert first.human_review.outcome == "modified" and first.human_review.reviewer == "J. Patel"
    assert by_id(first)[dup].dismissed and not by_id(first)[dup].active
    assert any("Dismissed" in c for c in first.human_review.changes)
    assert [t.step for t in first.execution_trace].count("analyze") == 2  # re-analysed after the review
    assert dup in JSONFileMemory(settings.memory_dir).load("C002").dismissed()

    second = run("C002", AutoApprove())
    remembered = by_id(second)[dup]
    assert remembered.previously_dismissed and not remembered.active
    assert "previously dismissed by advisor (J. Patel" in remembered.human_note
    assert "two cars" in remembered.human_note
    assert dup in second.memory_context.previously_dismissed


def test_recurring_anomalies_across_runs(run):
    first = run("C002")
    assert all(a.status == "new" for a in first.anomalies)
    assert first.memory_context.previous_runs == 0

    second = run("C002")
    assert all(a.status == "recurring" and a.times_seen_before == 1 for a in second.anomalies)
    assert second.memory_context.previous_runs == 1
    assert len(second.memory_context.recurring_anomalies) == len(second.anomalies)
    assert second.memory_context.risk_score_change == 0
    assert "Risk score unchanged at" in second.memory_context.changes_summary[0]


def test_risk_score_change_since_last_review(run, settings):
    JSONFileMemory(settings.memory_dir).save(ClientHistory(client_id="C002", runs=[RunSummary(
        run_id="old", run_at=datetime(2026, 10, 1, tzinfo=timezone.utc), status="success", risk_score=42,
        confidence=1.0, anomaly_ids=["holding_drawdown:OLD"])]))
    report = run("C002")
    assert f"Risk score rose from 42 to {report.risk_score} since the review on 2026-10-01" in report.summary
    assert report.memory_context.resolved_since_last_run == ["holding_drawdown:OLD"]


def test_risk_tolerance_override_reruns_analysis(run, settings, decisions_file, c002_ids):
    path = decisions_file([{"action": "override_risk_tolerance", "value": "aggressive", "note": "updated IPS"}])
    report = run("C002", FileDecision(path))
    assert c002_ids["allocation_mismatch"] not in by_id(report)
    assert report.client["risk_tolerance"] == "aggressive"
    assert report.client["risk_tolerance_source"] == "advisor_override"
    assert any("re-running analyze" in d for d in report.routing_decisions)
    assert any(c.startswith("Risk score after review:") for c in report.human_review.changes)
    overrides = JSONFileMemory(settings.memory_dir).load("C002").overrides
    assert overrides[0].action == "override_risk_tolerance" and overrides[0].value == "aggressive"


def test_severity_override_and_unknown_ids(run, decisions_file, c002_ids):
    zid = c002_ids["zscore_outlier"]
    path = decisions_file([
        {"action": "override_severity", "anomaly_id": zid, "value": "low", "note": "anniversary dinner"},
        {"action": "dismiss", "anomaly_id": "does_not:exist"},
    ])
    report = run("C002", FileDecision(path))
    assert by_id(report)[zid].severity == "low" and by_id(report)[zid].original_severity == "high"
    assert any("ignored dismiss for unknown or inactive anomaly 'does_not:exist'" in w for w in report.warnings)
    assert [d.action for d in report.human_review.decisions] == ["override_severity"]

    rerun = run("C002")  # the override is remembered, like a dismissal
    assert by_id(rerun)[zid].severity == "low" and by_id(rerun)[zid].original_severity == "high"
    assert "severity previously set to low by advisor (J. Patel" in by_id(rerun)[zid].human_note


def test_decisions_file_for_another_client_stops_the_run(run, decisions_file):
    report = run("C002", FileDecision(decisions_file([{"action": "approve"}], client_id="C001")))
    assert report.status == "failed"
    assert any("decisions file is for client C001" in e for e in report.errors)


# --------------------------------------------------------------------------- checkpoint implementations
REQUEST = ReviewRequest(
    client_id="C9", client_name="Test", risk_score=70, risk_threshold=60, risk_tolerance="moderate",
    trigger_reasons=["risk score 70 >= threshold 60"],
    anomalies=[Anomaly(id=f"t:{i}", type="t", category="transaction", severity="high", evidence={},
                       explanation=f"anomaly {i}", rule_or_method="test") for i in (1, 2)],
)


def test_cli_approval_scripted_session():
    answers = iter(["Jane Doe", "d 1 known merchant", "s 2 low", "zz", "s 9 low", "r aggressive client confirmed", "a"])
    printed = []
    review = CLIApproval(input_fn=lambda prompt: next(answers), output_fn=printed.append).review(REQUEST)
    assert review.reviewer == "Jane Doe" and review.mode == "cli" and review.outcome == "modified"
    assert [(d.action, d.anomaly_id, d.value) for d in review.decisions] == [
        ("dismiss", "t:1", None), ("override_severity", "t:2", "low"),
        ("override_risk_tolerance", None, "aggressive"), ("approve", None, None)]
    assert review.decisions[0].note == "known merchant"
    assert any("cannot parse" in p for p in printed) and any("between 1 and 2" in p for p in printed)


def test_cli_approval_aborts_when_input_closes():
    def closed(prompt):
        raise EOFError

    review = CLIApproval(input_fn=closed, output_fn=lambda s: None).review(REQUEST)
    assert review.outcome == "aborted" and "input closed" in review.decisions[0].note


def test_file_decision_validation(tmp_path):
    with pytest.raises(CheckpointError, match="not found"):
        FileDecision(tmp_path / "missing.json").review(REQUEST)
    bad = tmp_path / "bad.json"
    bad.write_text('{"decisions": [{"action": "override_severity", "anomaly_id": "t:1", "value": "huge"}]}')
    with pytest.raises(CheckpointError, match="invalid decisions file"):
        FileDecision(bad).review(REQUEST)


def test_auto_approve():
    review = AutoApprove().review(REQUEST)
    assert review.outcome == "approved" and review.reviewer == "auto-approve" and review.decided_at


# --------------------------------------------------------------------------- memory primitives
def test_session_memory():
    session = SessionMemory()
    session.set("k", 1)
    session.record("step_started", step="x")
    key = SessionMemory.cache_key("crm", {"client_id": "C1"})
    session.cache(key, "cached")
    assert session.get("k") == 1 and session.get("missing", 0) == 0
    assert session.timeline[0]["event"] == "step_started" and session.cached(key) == "cached"


def test_json_file_memory_round_trip(tmp_path):
    memory = JSONFileMemory(tmp_path)
    assert memory.load("C1").runs == []
    history = ClientHistory(client_id="C1", runs=[RunSummary(run_id="r1", run_at=datetime.now(timezone.utc),
                                                             status="success", risk_score=10, confidence=1.0)])
    memory.save(history)
    assert memory.load("C1").runs[0].risk_score == 10
    assert not list(tmp_path.glob("*.tmp"))
