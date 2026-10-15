from dataclasses import replace

from wealth_advisor.agents.advisor import AdvisorAgent
from wealth_advisor.agents.analyzer import AnalyzerAgent
from wealth_advisor.agents.data_fetcher import DataFetcherAgent
from wealth_advisor.bootstrap import build_registry
from wealth_advisor.config import DATA_DIR
from wealth_advisor.models import SEVERITY_RANK, AnomalyRecord, ClientHistory, TaskContext
from wealth_advisor.tools.crm import MockCRMClient


def new_context(client_id, history=None):
    return TaskContext(run_id="test-run", client_id=client_id, history=history or ClientHistory(client_id=client_id))


def fetch_and_analyze(settings, client_id, history=None):
    registry = build_registry(settings)
    context = new_context(client_id, history)
    context.store("fetch_data", DataFetcherAgent(registry).run(context))
    context.store("analyze", AnalyzerAgent(registry).run(context))
    return registry, context


# --------------------------------------------------------------------------- DataFetcherAgent
def test_data_fetcher_drops_invalid_rows_with_warnings(settings):
    context = new_context("C003")
    result = DataFetcherAgent(build_registry(settings)).run(context)

    assert result.status == "partial"
    quality = result.data["data_quality"]
    assert (quality.transactions_received, quality.transactions_valid) == (63, 54)
    assert (quality.holdings_received, quality.holdings_valid) == (5, 3)
    reasons = " | ".join(i.reason for i in quality.issues)
    for expected in ("amount: Field required", "timestamp:", "unknown currency 'XYZ'", "duplicate transaction id",
                     "greater than 0", "market_value: Input should be greater than or equal to 0", "asset_class"):
        assert expected in reasons, expected
    assert result.warnings and all(isinstance(w, str) for w in result.warnings)
    client = result.data["client"]
    assert client.currency == "USD"  # "usd" normalised
    assert {h.symbol for h in client.holdings} == {"VOO", "ETH", "SPAXX"}
    assert context.confidence < 1.0


def test_crm_missing_record_gives_default_profile(settings):
    context = new_context("C003")
    result = DataFetcherAgent(build_registry(settings)).run(context)
    profile = result.data["profile"]
    assert profile.source == "default" and profile.risk_tolerance == "unknown" and profile.kyc_status == "unknown"
    assert result.data["data_quality"].crm_status == "missing"


def test_crm_outage_gives_default_profile_and_lower_confidence(settings):
    context = new_context("C001")
    result = DataFetcherAgent(build_registry(replace(settings, crm_failure_rate=1.0))).run(context)
    assert result.status == "partial"
    assert result.data["profile"].risk_tolerance == "unknown"
    assert result.data["data_quality"].crm_status == "unavailable"
    assert any("CRM unavailable after 3 attempt(s)" in w for w in result.warnings)
    assert context.confidence == 0.8


def test_crm_is_called_once_per_run_thanks_to_the_session_cache(settings):
    crm = MockCRMClient(DATA_DIR / "crm" / "crm_records.json")
    agent = DataFetcherAgent(build_registry(settings, crm_client=crm))
    context = new_context("C001")
    agent.run(context)
    agent.run(context)  # e.g. the orchestrator retried the step
    assert crm.calls == 1


# --------------------------------------------------------------------------- AnalyzerAgent
def test_risk_score_breakdown_sums_to_total(settings):
    for client_id in ("C001", "C002", "C003"):
        _, context = fetch_and_analyze(settings, client_id)
        analysis = context.data("analyze")
        breakdown = analysis["risk_breakdown"]
        assert sum(c.points for c in breakdown) == analysis["risk_score"]
        assert all(0 <= c.points <= c.max_points for c in breakdown)
        assert sum(c.max_points for c in breakdown) == 100


def test_analyzer_metrics_and_scores(settings):
    _, context = fetch_and_analyze(settings, "C002")
    analysis = context.data("analyze")
    metrics = analysis["metrics"]
    assert metrics.top_holding["symbol"] == "NVDA" and metrics.top_holding["pct"] == 45.0
    assert metrics.risky_asset_pct > 60 and metrics.benchmark["name"].startswith("Conservative")
    assert len(metrics.monthly_cash_flow) == 3
    assert analysis["risk_score"] >= 60

    _, clean = fetch_and_analyze(settings, "C001")
    assert clean.data("analyze")["risk_score"] == 0 and clean.data("analyze")["anomalies"] == []


def test_analyzer_marks_recurring_anomalies_from_long_term_memory(settings):
    history = ClientHistory(client_id="C002", anomaly_history={
        "concentration:NVDA": AnomalyRecord(type="concentration", first_seen="2026-09-01T00:00:00Z",
                                            last_seen="2026-09-01T00:00:00Z", times_seen=2, last_severity="high")})
    _, context = fetch_and_analyze(settings, "C002", history)
    by_id = {a.id: a for a in context.data("analyze")["anomalies"]}
    assert by_id["concentration:NVDA"].status == "recurring" and by_id["concentration:NVDA"].times_seen_before == 2
    assert by_id["allocation_mismatch:conservative"].status == "new"


# --------------------------------------------------------------------------- AdvisorAgent
def test_advisor_builds_3_to_6_linked_recommendations(settings):
    registry, context = fetch_and_analyze(settings, "C002")
    result = AdvisorAgent(registry).run(context)
    recs = result.data["recommendations"]
    known_ids = {a.id for a in context.data("analyze")["anomalies"]}

    assert result.status == "success" and result.data["llm_used"] == "rule_based"
    assert 3 <= len(recs) <= 6
    assert all(set(r.linked_anomalies) <= known_ids for r in recs)
    rank = {"urgent": 4, "high": 3, "medium": 2, "low": 1}
    assert [rank[r.priority] for r in recs] == sorted((rank[r.priority] for r in recs), reverse=True)
    assert recs[0].priority == "urgent" and "Apex Global Holdings Ltd" in recs[0].action
    assert all(0 < r.confidence <= 1 for r in recs)
    assert "risk score of" in result.data["summary"]


def test_advisor_gives_a_useful_plan_to_a_healthy_client(settings):
    registry, context = fetch_and_analyze(settings, "C001")
    recs = AdvisorAgent(registry).run(context).data["recommendations"]
    assert len(recs) == 3 and all(r.priority == "low" and not r.linked_anomalies for r in recs)


def test_anomalies_are_sorted_by_severity(settings):
    _, context = fetch_and_analyze(settings, "C002")
    ranks = [SEVERITY_RANK[a.severity] for a in context.data("analyze")["anomalies"]]
    assert ranks == sorted(ranks, reverse=True)
