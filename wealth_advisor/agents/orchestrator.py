"""OrchestratorAgent: builds the plan, routes steps to agents, decides what happens on failure,
runs the human checkpoint and long-term memory steps, and assembles the final report."""
from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from ..config import PROJECT_ROOT
from ..hitl.checkpoint import CheckpointError, HumanCheckpoint
from ..logging_setup import log_context, log_event, run_log_file
from ..memory.long_term import LongTermMemory
from ..models import (
    SEVERITY_RANK,
    AdvisoryReport,
    AgentResult,
    Anomaly,
    ClientHistory,
    HumanReview,
    ReviewRequest,
    RunSummary,
    TaskContext,
    TraceEntry,
)
from ..tools.registry import ToolRegistry
from .base import BaseAgent, run_safely


@dataclass(frozen=True)
class PlanStep:
    """One step of the execution plan. `handler` names an agent or an orchestrator-internal step."""

    name: str
    handler: str
    depends_on: tuple[str, ...] = ()
    on_failure: Literal["abort", "continue"] = "abort"
    max_retries: int = 0  # extra attempts when the failure is marked retryable


DEFAULT_PLAN: tuple[PlanStep, ...] = (
    PlanStep("fetch_data", "data_fetcher", on_failure="abort", max_retries=1),
    PlanStep("analyze", "analyzer", ("fetch_data",), on_failure="abort"),
    PlanStep("human_checkpoint", "hitl", ("analyze",), on_failure="abort"),
    PlanStep("advise", "advisor", ("human_checkpoint",), on_failure="continue"),
    PlanStep("persist_memory", "long_term_memory", ("analyze",), on_failure="continue"),
)


class OrchestratorAgent(BaseAgent):
    name = "orchestrator"

    def __init__(
        self,
        tools: ToolRegistry,
        *,
        agents: dict[str, BaseAgent],
        memory: LongTermMemory,
        checkpoint: HumanCheckpoint,
        log_dir: Path,
        review_risk_threshold: int = 60,
        plan: tuple[PlanStep, ...] = DEFAULT_PLAN,
    ) -> None:
        super().__init__(tools)
        self.memory = memory
        self.checkpoint = checkpoint
        self.log_dir = Path(log_dir)
        self.review_risk_threshold = review_risk_threshold
        self.plan = plan
        self._steps = {s.name: s for s in plan}
        self._handlers: dict[str, Callable[[TaskContext], AgentResult]] = {n: a.run for n, a in agents.items()}
        self._handlers.update(hitl=self._human_checkpoint, long_term_memory=self._persist_memory)
        unknown = {s.handler for s in plan} - self._handlers.keys()
        if unknown:
            raise ValueError(f"plan references unknown handlers: {sorted(unknown)}")

    # ------------------------------------------------------------------ entry point
    def process(self, client_id: str) -> AdvisoryReport:
        """Run the whole plan for one client. Always returns a report; never raises for expected failures."""
        run_id = f"{datetime.now():%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
        context = TaskContext(run_id=run_id, client_id=client_id)
        with log_context(run_id=run_id, client_id=client_id, agent=self.name, step="-"), \
                run_log_file(self.log_dir, run_id) as log_path:
            log_event(self.log, "run_started", f"run started for client {client_id}")
            result = self.run(context)
            report = result.data.get("report")
            if report is None:  # handle() itself crashed: still hand back a clean failure report
                context.abort_reason = context.abort_reason or "; ".join(result.errors) or "orchestrator failure"
                report = self._finalize(context)
            report.log_file = display_path(log_path)
            log_event(self.log, "run_completed",
                      f"run finished: status={report.status} confidence={report.confidence} risk_score={report.risk_score}",
                      status=report.status, confidence=report.confidence, duration_ms=result.duration_ms)
        return report

    def handle(self, context: TaskContext) -> AgentResult:
        context.history = self._load_history(context)
        self._route(context, "plan", "execution plan: " + " -> ".join(s.name for s in self.plan))
        for step in self.plan:
            if context.abort_reason:
                self._skip(context, step, "run aborted")
                continue
            blocked = [d for d in step.depends_on if not self._completed(context, d)]
            if blocked:
                self._skip(context, step, f"depends on {', '.join(blocked)} which did not complete")
                continue
            result = self._dispatch(step, context)
            self._decide(step, result, context)
        report = self._finalize(context)
        status = {"success": "success", "failed": "failed"}.get(report.status, "partial")
        return AgentResult(agent=self.name, status=status, data={"report": report},
                           errors=report.errors, warnings=report.warnings)

    # ------------------------------------------------------------------ routing
    def _dispatch(self, step: PlanStep, context: TaskContext, note: str | None = None) -> AgentResult:
        handler = self._handlers[step.handler]
        attempts, total_ms = 0, 0.0
        with log_context(step=step.name, agent=step.handler):
            while True:
                attempts += 1
                log_event(self.log, "step_started", f"{step.name} -> {step.handler}"
                          + (f" (attempt {attempts})" if attempts > 1 else ""), attempt=attempts)
                context.session.record("step_started", step=step.name, attempt=attempts)
                result = run_safely(step.handler, handler, context, self.log)
                total_ms += result.duration_ms
                log_event(self.log, "step_completed", f"{step.name} finished: {result.status}",
                          level=logging.WARNING if result.status == "failed" else logging.INFO,
                          status=result.status, attempt=attempts, duration_ms=result.duration_ms,
                          warnings=len(result.warnings), errors=result.errors)
                context.session.record("step_completed", step=step.name, status=result.status,
                                       duration_ms=result.duration_ms)
                if result.status == "failed" and result.retryable and attempts <= step.max_retries:
                    self._route(context, "retry_step", f"{step.name} failed with a transient error "
                                f"({_first(result.errors)}) -> retrying the step ({attempts + 1}/{step.max_retries + 1})")
                    continue
                break
        result.duration_ms = round(total_ms, 1)
        context.store(step.name, result)
        context.trace.append(TraceEntry(step=step.name, agent=step.handler, status=result.status,
                                        duration_ms=result.duration_ms, attempts=attempts, note=note))
        return result

    def _decide(self, step: PlanStep, result: AgentResult, context: TaskContext) -> None:
        if result.status == "failed":
            reason = _first(result.errors)
            if step.on_failure == "abort":
                context.abort_reason = f"{step.name} failed: {reason}"
                self._route(context, "abort", f"{step.name} failed ({reason}) -> aborting the run with an error report")
            else:
                self._route(context, "continue_without_step",
                            f"{step.name} failed ({reason}) -> continuing without it; report marked partial")
            return
        if context.abort_reason:  # e.g. the advisor aborted at the checkpoint (already routed)
            return
        for upstream in result.data.get("rerun_steps", []):
            self._route(context, "rerun_step",
                        f"{step.name} changed the inputs of {upstream} ({result.data.get('rerun_reason')}) "
                        f"-> re-running {upstream}")
            rerun = self._dispatch(self._steps[upstream], context, note=f"re-run after {step.name}")
            if rerun.status == "failed":
                context.abort_reason = f"{upstream} failed on re-run: {_first(rerun.errors)}"
                self._route(context, "abort", f"{context.abort_reason} -> aborting the run")
                return
        if result.status == "partial":
            self._route(context, "continue_partial",
                        f"{step.name} returned partial results ({_summarise(result.warnings)}) -> continuing with "
                        f"partial data, confidence lowered to {context.confidence:.2f}")
        else:
            later = self.plan[self.plan.index(step) + 1:] if step in self.plan else ()
            self._route(context, "proceed", f"{step.name} succeeded -> "
                        + (f"routing to {later[0].name}" if later else "finalizing the report"))

    def _skip(self, context: TaskContext, step: PlanStep, reason: str) -> None:
        context.trace.append(TraceEntry(step=step.name, agent=step.handler, status="skipped", attempts=0, note=reason))
        self._route(context, "skip_step", f"{step.name} skipped: {reason}")

    def _route(self, context: TaskContext, decision: str, reason: str) -> None:
        context.routing_decisions.append(f"{decision}: {reason}")
        context.session.record("routing_decision", decision=decision, reason=reason)
        log_event(self.log, "routing_decision", reason, decision=decision)

    @staticmethod
    def _completed(context: TaskContext, step: str) -> bool:
        result = context.result(step)
        return result is not None and result.status != "failed"

    # ------------------------------------------------------------------ human checkpoint
    def _human_checkpoint(self, context: TaskContext) -> AgentResult:
        analysis = context.data("analyze")
        active: list[Anomaly] = [a for a in analysis["anomalies"] if a.active]
        score: int = analysis["risk_score"]
        severe = [a for a in active if SEVERITY_RANK[a.severity] >= SEVERITY_RANK["high"]]
        reasons = ([f"{len(severe)} high/critical anomal{'y' if len(severe) == 1 else 'ies'}"] if severe else []) + (
            [f"risk score {score} >= threshold {self.review_risk_threshold}"] if score >= self.review_risk_threshold else [])
        if not reasons:
            context.human_review = HumanReview(required=False, outcome="not_required")
            self._route(context, "skip_review", f"no high/critical anomalies and risk score {score} < "
                        f"{self.review_risk_threshold} -> no human review needed")
            return AgentResult(agent="hitl", status="success", data={"required": False})

        self._route(context, "pause_for_review", f"{'; '.join(reasons)} -> pausing for human review "
                    f"({self.checkpoint.mode} mode)")
        client = context.data("fetch_data")["client"]
        request = ReviewRequest(client_id=context.client_id, client_name=client.name, risk_score=score,
                                risk_threshold=self.review_risk_threshold, risk_tolerance=analysis["risk_tolerance"],
                                trigger_reasons=reasons, anomalies=active)
        try:
            review = self.checkpoint.review(request)
        except CheckpointError as exc:
            return AgentResult(agent="hitl", status="failed", errors=[f"human review could not be completed: {exc}"])

        review, warnings = self._check_decisions(review, active, analysis["risk_tolerance"])
        context.human_review = review
        context.session.set("risk_score_before_review", score)
        for d in review.decisions:
            log_event(self.log, "human_decision", f"{review.reviewer}: {d.action} {d.anomaly_id or d.value or ''}".strip(),
                      reviewer=review.reviewer, action=d.action, anomaly_id=d.anomaly_id, value=d.value, note=d.note)

        if review.outcome == "aborted":
            note = next((d.note for d in review.decisions if d.action == "abort" and d.note), "no reason given")
            context.abort_reason = f"aborted by {review.reviewer} at human review: {note}"
            self._route(context, "abort", f"{context.abort_reason} -> stopping; decisions saved to long-term memory")
            self._save_review_only(context)
        return AgentResult(
            agent="hitl", status="success", warnings=warnings,
            data={"required": True, "outcome": review.outcome,
                  "rerun_steps": ["analyze"] if review.outcome == "modified" else [],
                  "rerun_reason": "apply the advisor's dismissals and overrides"},
        )

    @staticmethod
    def _check_decisions(review: HumanReview, active: list[Anomaly], risk_tolerance: str) -> tuple[HumanReview, list[str]]:
        """Drop decisions that reference unknown anomalies and describe what each kept decision changes."""
        by_id = {a.id: a for a in active}
        kept, warnings, changes = [], [], []
        for d in review.decisions:
            note = f" ({d.note})" if d.note else ""
            if d.action in ("dismiss", "override_severity") and d.anomaly_id not in by_id:
                warnings.append(f"ignored {d.action} for unknown or inactive anomaly '{d.anomaly_id}'")
                continue
            kept.append(d)
            if d.action == "dismiss":
                changes.append(f"Dismissed {d.anomaly_id} as a false positive{note}")
            elif d.action == "override_severity":
                changes.append(f"Severity of {d.anomaly_id}: {by_id[d.anomaly_id].severity} -> {d.value}{note}")
            elif d.action == "override_risk_tolerance":
                changes.append(f"Risk tolerance: {risk_tolerance} -> {d.value}{note}")
            elif d.action == "abort":
                changes.append(f"Run aborted{note}")
        if not changes:
            changes.append("Approved without changes" + (f" ({kept[0].note})" if kept and kept[0].note else ""))
        updated = review.model_copy(update={"decisions": kept, "changes": changes,
                                            "outcome": HumanReview.outcome_for(kept)})
        return updated, warnings

    # ------------------------------------------------------------------ long-term memory
    def _load_history(self, context: TaskContext) -> ClientHistory:
        try:
            history = self.memory.load(context.client_id)
        except Exception as exc:
            log_event(self.log, "error", f"long-term memory unavailable: {type(exc).__name__}: {exc}",
                      level=logging.ERROR, exc_info=True)
            context.degrade("long_term_memory", "long-term memory unavailable; no comparison with past runs", 0.05)
            return ClientHistory(client_id=context.client_id)
        log_event(self.log, "memory_loaded", f"loaded {len(history.runs)} past run(s) and "
                  f"{len(history.overrides)} advisor decision(s)", runs=len(history.runs))
        return history

    def _persist_memory(self, context: TaskContext) -> AgentResult:
        analysis, advice = context.data("analyze"), context.data("advise")
        history = context.history
        if context.human_review and context.human_review.required:
            history.record_review(context.human_review, context.run_id)
        anomalies: list[Anomaly] = analysis["anomalies"]
        active = [a for a in anomalies if a.active]
        history.record_run(RunSummary(
            run_id=context.run_id, run_at=datetime.now(timezone.utc), status=self._status(context),
            risk_score=analysis["risk_score"], confidence=context.confidence,
            top_anomalies=[f"{a.severity}: {a.type}" for a in active[:5]],
            anomaly_ids=[a.id for a in anomalies],
            recommendations=[r.action for r in advice.get("recommendations", [])],
        ), anomalies)
        self.memory.save(history)
        log_event(self.log, "memory_saved", f"saved run summary; {len(history.runs)} run(s) on record")
        return AgentResult(agent="long_term_memory", status="success", data={"runs_on_record": len(history.runs)})

    def _save_review_only(self, context: TaskContext) -> None:
        try:
            context.history.record_review(context.human_review, context.run_id)
            self.memory.save(context.history)
        except Exception as exc:
            log_event(self.log, "error", f"could not save advisor decisions: {exc}", level=logging.ERROR, exc_info=True)

    # ------------------------------------------------------------------ report
    @staticmethod
    def _status(context: TaskContext) -> str:
        if context.human_review and context.human_review.outcome == "aborted":
            return "aborted"
        if context.abort_reason:
            return "failed"
        degraded = context.degradations or any(t.status in ("partial", "failed") for t in context.trace)
        return "partial" if degraded else "success"

    def _finalize(self, context: TaskContext) -> AdvisoryReport:
        fetched, analysis, advice = context.data("fetch_data"), context.data("analyze"), context.data("advise")
        client, profile = fetched.get("client"), fetched.get("profile")
        status = self._status(context)

        review = context.human_review or HumanReview(required=False, outcome="not_reached")
        before = context.session.get("risk_score_before_review")
        if review.outcome == "modified" and before is not None and analysis:
            review.changes.append(f"Risk score after review: {before} -> {analysis['risk_score']}")

        errors, warnings = [], []
        for step in self.plan:
            result = context.result(step.name)
            if result:
                errors += [e for e in result.errors if e not in errors]
                warnings += [w for w in result.warnings if w not in warnings]
        if status == "failed" and not any(e in context.abort_reason for e in errors):
            errors.append(context.abort_reason)

        if status == "failed":
            summary = f"No advisory report could be produced: {context.abort_reason}."
        elif status == "aborted":
            summary = f"Run stopped at human review ({context.abort_reason}). No recommendations were generated."
        else:
            summary = advice.get("summary") or "Narrative unavailable; see recommendations and anomalies below."

        overridden = any(d.action == "override_risk_tolerance" for d in review.decisions)
        client_summary = {"client_id": context.client_id}
        if client:
            client_summary |= {"name": client.name, "currency": client.currency,
                               "declared_monthly_income": client.monthly_income}
        if profile:
            client_summary |= {
                "risk_tolerance": analysis.get("risk_tolerance", profile.risk_tolerance),
                "risk_tolerance_source": "advisor_override" if overridden else profile.source,
                "kyc_status": profile.kyc_status, "goals": profile.goals,
                "investment_horizon_years": profile.investment_horizon_years,
                "relationship_manager": profile.relationship_manager,
                "last_contact_date": profile.last_contact_date.isoformat() if profile.last_contact_date else None,
            }

        return AdvisoryReport(
            run_id=context.run_id,
            generated_at=datetime.now(timezone.utc),
            client_id=context.client_id,
            client=client_summary,
            status=status,
            confidence=0.0 if status == "failed" else context.confidence,
            confidence_notes=[f"-{d.penalty:.2f}: {d.reason}" for d in context.degradations],
            summary=summary,
            data_quality=fetched.get("data_quality"),
            metrics=analysis.get("metrics"),
            risk_score=analysis.get("risk_score"),
            risk_breakdown=analysis.get("risk_breakdown", []),
            anomalies=analysis.get("anomalies", []),
            recommendations=advice.get("recommendations", []),
            human_review=review,
            memory_context=analysis.get("memory_context"),
            execution_trace=context.trace,
            routing_decisions=context.routing_decisions,
            llm_used=advice.get("llm_used", "none"),
            errors=errors,
            warnings=warnings,
        )


def _first(messages: list[str]) -> str:
    return messages[0] if messages else "unknown error"


def _summarise(messages: list[str]) -> str:
    shown = "; ".join(messages[:2])
    return shown + (f"; +{len(messages) - 2} more" if len(messages) > 2 else "")


def display_path(path: Path) -> str:
    """Project-relative path for reports and console output (keeps local usernames out of samples)."""
    try:
        return Path(path).resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)
