"""Report output: JSON + Markdown files and the console summary."""
from __future__ import annotations

import re
import textwrap
from collections import Counter
from pathlib import Path

from .agents.orchestrator import display_path
from .models import AdvisoryReport


def write_report(report: AdvisoryReport, output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_-]", "_", report.client_id) or "unknown"
    json_path = output_dir / f"{stem}_report.json"
    md_path = output_dir / f"{stem}_report.md"
    json_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def _cell(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _money(amount: float | None, currency: str) -> str:
    return "n/a" if amount is None else f"{currency} {amount:,.2f}"


def render_markdown(r: AdvisoryReport) -> str:
    c = r.client
    ccy = c.get("currency", "")
    active = [a for a in r.anomalies if a.active]
    out = [
        f"# Advisory report: {c.get('name', r.client_id)} ({r.client_id})",
        "",
        f"Generated {r.generated_at:%Y-%m-%d %H:%M} UTC | run `{r.run_id}` | narrative: `{r.llm_used}`",
        "",
        "| Status | Confidence | Risk score | Active anomalies | Human review |",
        "|---|---|---|---|---|",
        f"| **{r.status.upper()}** | {r.confidence:.2f} | "
        f"{'n/a' if r.risk_score is None else f'{r.risk_score}/100'} | {len(active)} of {len(r.anomalies)} | "
        f"{r.human_review.outcome} |",
        "",
    ]
    if r.errors:
        out += ["## Errors", "", *[f"- {e}" for e in r.errors], ""]
    out += ["## Summary", "", r.summary, ""]
    if r.confidence_notes:
        out += ["Confidence was lowered because:", "", *[f"- {n}" for n in r.confidence_notes], ""]
    if r.memory_context:
        out += ["## Changes since last review", "", *[f"- {line}" for line in r.memory_context.changes_summary], ""]
    if r.recommendations:
        out += ["## Recommendations", ""]
        for i, rec in enumerate(r.recommendations, 1):
            linked = f"; linked: {', '.join(f'`{a}`' for a in rec.linked_anomalies)}" if rec.linked_anomalies else ""
            out += [f"{i}. **[{rec.priority.upper()}] {rec.action}**  ",
                    f"   {rec.rationale} _(confidence {rec.confidence:.2f}{linked})_"]
        out.append("")
    if r.risk_score is not None:
        out += ["## Risk score breakdown", "", "| Component | Points | Max | Reason |", "|---|---|---|---|"]
        out += [f"| {b.component} | {b.points} | {b.max_points} | {_cell(b.reason)} |" for b in r.risk_breakdown]
        out += [f"| **total** | **{r.risk_score}** | 100 | |", ""]
    if r.anomalies:
        out += ["## Anomalies", "", "| Severity | Type | Status | Explanation | Method |", "|---|---|---|---|---|"]
        for a in r.anomalies:
            severity = a.severity.upper() + (f" (was {a.original_severity})" if a.original_severity else "")
            status = a.status + (f" (seen {a.times_seen_before}x)" if a.times_seen_before else "")
            if a.human_note:
                status += f"; {a.human_note}"
            out.append(f"| {severity} | `{a.id}` | {_cell(status)} | {_cell(a.explanation)} | {_cell(a.rule_or_method)} |")
        out.append("")
    if m := r.metrics:
        out += ["## Key metrics", "",
                f"- Portfolio value: {_money(m.total_portfolio_value, ccy)}; unrealised return on cost "
                f"{m.portfolio_return_pct if m.portfolio_return_pct is not None else 'n/a'}%"
                + (f" (benchmark: {m.benchmark['name']}, 1y return {m.benchmark['return_1y_pct']}%)" if m.benchmark else ""),
                f"- Allocation: " + (", ".join(f"{k} {v}%" for k, v in m.allocation_pct.items()) or "no holdings"),
                f"- Largest position: " + (f"{m.top_holding['symbol']} {m.top_holding['pct']}%" if m.top_holding else "n/a")
                + f"; HHI {m.hhi}; equities + crypto {m.risky_asset_pct}%",
                f"- Income {_money(m.avg_monthly_income, ccy)}/month ({m.income_source}); spending "
                f"{_money(m.avg_monthly_spending, ccy)}/month; savings rate "
                f"{m.savings_rate_pct if m.savings_rate_pct is not None else 'n/a'}%",
                f"- Cash buffer: {m.cash_buffer_months if m.cash_buffer_months is not None else 'n/a'} months "
                f"({_money(m.cash_holdings, ccy)})", ""]
        if m.monthly_cash_flow:
            out += ["| Month | Income | Spending | Invested | Other outflows | Net |", "|---|---|---|---|---|---|"]
            out += [f"| {f.month} | {f.income:,.2f} | {f.spending:,.2f} | {f.invested:,.2f} | {f.other_outflows:,.2f} "
                    f"| {f.net:,.2f} |" for f in m.monthly_cash_flow]
            out.append("")
    if len(c) > 1:
        out += ["## Client profile", "", *[f"- {k}: {v}" for k, v in c.items() if k != "client_id"], ""]
    hr = r.human_review
    out += ["## Human review", "", f"- Required: {hr.required}; outcome: **{hr.outcome}**"]
    if hr.required:
        out += [f"- Triggered by: {'; '.join(hr.trigger_reasons)}",
                f"- Reviewer: {hr.reviewer} ({hr.mode} mode) at {hr.decided_at:%Y-%m-%d %H:%M} UTC" if hr.decided_at else "",
                *[f"- {change}" for change in hr.changes]]
    out.append("")
    if dq := r.data_quality:
        out += ["## Data quality", "",
                f"- Transactions valid: {dq.transactions_valid}/{dq.transactions_received}; holdings valid: "
                f"{dq.holdings_valid}/{dq.holdings_received}; CRM: {dq.crm_status}; market data: {dq.market_status}",
                *[f"- {i.section}" + (f" #{i.index}" if i.index is not None else "")
                  + (f" ({i.record_id})" if i.record_id else "") + f": {i.reason}" for i in dq.issues], ""]
    out += ["## Execution trace", "", "| Step | Agent | Status | Attempts | Duration (ms) | Note |", "|---|---|---|---|---|---|"]
    out += [f"| {t.step} | {t.agent} | {t.status} | {t.attempts} | {t.duration_ms:.1f} | {_cell(t.note or '')} |"
            for t in r.execution_trace]
    out += ["", f"Log file: `{r.log_file}`", ""]
    return "\n".join(line for line in out if line is not None)


def console_summary(r: AdvisoryReport, paths: tuple[Path, Path]) -> str:
    bar = "=" * 78
    active = [a for a in r.anomalies if a.active]
    severities = Counter(a.severity for a in active)
    sev_text = ", ".join(f"{severities[s]} {s}" for s in ("critical", "high", "medium", "low") if severities[s]) or "none"
    review = r.human_review
    out = [
        "",
        bar,
        f"{r.client.get('name', 'Unknown client')} ({r.client_id})   run {r.run_id}",
        f"Status: {r.status.upper()} | Confidence: {r.confidence:.2f} | Risk score: "
        f"{'n/a' if r.risk_score is None else f'{r.risk_score}/100'} | Narrative: {r.llm_used}",
        f"Anomalies: {len(active)} active ({sev_text}); {len(r.anomalies) - len(active)} suppressed by advisor | "
        f"Human review: {review.outcome}" + (f" by {review.reviewer}" if review.reviewer else ""),
    ]
    if r.errors:
        out += ["Errors:", *[f"  - {e}" for e in r.errors]]
    if r.recommendations:
        out.append("Top recommendations:")
        out += [f"  {rec.id} [{rec.priority.upper()}] {textwrap.shorten(rec.action, 100)}" for rec in r.recommendations[:3]]
    out += ["", "Execution trace:", f"  {'step':<18}{'agent':<18}{'status':<10}{'attempts':>8}{'duration':>14}"]
    for t in r.execution_trace:
        note = f"  ({t.note})" if t.note else ""
        out.append(f"  {t.step:<18}{t.agent:<18}{t.status:<10}{t.attempts:>8}{t.duration_ms:>11.1f} ms{note}")
    out += ["", f"Report: {display_path(paths[0])} | {display_path(paths[1])}", f"Log:    {r.log_file}", bar]
    return "\n".join(out)
