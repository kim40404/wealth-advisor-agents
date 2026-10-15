"""DataFetcherAgent: load + validate client JSON, enrich with CRM and market data, report data quality."""
from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, ValidationError

from ..logging_setup import log_event
from ..models import (
    KNOWN_CURRENCIES,
    AgentResult,
    Client,
    CRMProfile,
    DataQuality,
    Holding,
    MarketBenchmarks,
    RowIssue,
    TaskContext,
    Transaction,
)
from .base import BaseAgent

_RETRYABLE = frozenset({"transient", "timeout"})


def describe_validation_error(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'row'}: {e['msg']}" for e in exc.errors())


class DataFetcherAgent(BaseAgent):
    name = "data_fetcher"

    def handle(self, context: TaskContext) -> AgentResult:
        loaded = self.call_tool(context, "client_data", client_id=context.client_id)
        if not loaded.ok:
            return AgentResult(
                agent=self.name, status="failed", retryable=loaded.error_type in _RETRYABLE,
                errors=[f"could not load client data: {loaded.error}"],
            )
        quality = DataQuality()
        client = self._build_client(context, loaded.data, quality)
        profile = self._fetch_profile(context, quality)
        market = self._fetch_market(context, quality)

        warnings = [f"{i.section}: {i.reason}" + (f" (record {i.record_id})" if i.record_id else "") for i in quality.issues]
        return AgentResult(
            agent=self.name,
            status="partial" if quality.issues else "success",
            data={"client": client, "profile": profile, "market": market, "data_quality": quality},
            warnings=warnings,
        )

    # ------------------------------------------------------------------ client file
    def _build_client(self, context: TaskContext, raw: dict[str, Any], quality: DataQuality) -> Client:
        def issue(reason: str, section: str = "client", **kw: Any) -> None:
            quality.issues.append(RowIssue(section=section, reason=reason, **kw))
            log_event(self.log, "data_quality_issue", f"{section}: {reason}", level=logging.WARNING, **kw)

        if raw.get("client_id") not in (None, context.client_id):
            issue(f"file client_id {raw.get('client_id')!r} does not match {context.client_id!r}; using the requested id")

        currency = str(raw.get("currency") or "").upper()
        if currency not in KNOWN_CURRENCIES:
            issue(f"missing or unknown base currency {raw.get('currency')!r}; assuming USD")
            context.degrade(self.name, "base currency missing or unknown, assumed USD", 0.10)
            currency = "USD"

        income = raw.get("monthly_income")
        if not isinstance(income, (int, float)) or isinstance(income, bool) or income <= 0:
            if income is not None:
                issue(f"invalid monthly_income {income!r}; inferring income from credits")
            income = None
            context.degrade(self.name, "monthly income not declared; inferred from credit transactions", 0.05)

        transactions = self._validate_rows(context, raw.get("transactions"), Transaction, "transactions",
                                           quality, issue, defaults={"currency": currency})
        holdings = self._validate_rows(context, raw.get("holdings"), Holding, "holdings", quality, issue)
        return Client(client_id=context.client_id, name=str(raw.get("name") or "Unknown client"),
                      currency=currency, monthly_income=income, transactions=transactions, holdings=holdings)

    def _validate_rows(self, context: TaskContext, rows: Any, model: type[BaseModel], section: str,
                       quality: DataQuality, issue: Any, defaults: dict[str, Any] | None = None) -> list[Any]:
        """Validate row by row: bad rows are dropped and reported, never fatal."""
        if rows is None or rows == []:
            rows = []
            issue(f"no {section} provided", section=section)
        elif not isinstance(rows, list):
            issue(f"{section} is not a list; ignoring it", section=section)
            rows = []

        valid: list[Any] = []
        seen_ids: set[str] = set()
        for index, row in enumerate(rows):
            record_id = str(row.get("id") or row.get("symbol") or "") or None if isinstance(row, dict) else None
            if not isinstance(row, dict):
                issue("row is not a JSON object", section=section, index=index)
                continue
            try:
                item = model.model_validate({**(defaults or {}), **{k: v for k, v in row.items() if v is not None}})
            except ValidationError as exc:
                issue(describe_validation_error(exc), section=section, index=index, record_id=record_id)
                continue
            item_id = getattr(item, "id", None)
            if item_id is not None:
                if item_id in seen_ids:
                    issue("duplicate transaction id; keeping the first occurrence", section=section,
                          index=index, record_id=record_id)
                    continue
                seen_ids.add(item_id)
            valid.append(item)

        setattr(quality, f"{section}_received", len(rows))
        setattr(quality, f"{section}_valid", len(valid))
        dropped = len(rows) - len(valid)
        if section == "transactions":
            if not valid:
                context.degrade(self.name, "no valid transactions: cash-flow and transaction checks unavailable", 0.25)
            elif dropped:
                context.degrade(self.name, f"{dropped} of {len(rows)} transactions dropped as invalid",
                                round(min(0.25, 0.5 * dropped / len(rows)), 2))
        else:
            if not valid:
                context.degrade(self.name, "no valid holdings: portfolio checks unavailable", 0.15)
            elif dropped:
                context.degrade(self.name, f"{dropped} of {len(rows)} holdings dropped as invalid",
                                round(min(0.15, 0.3 * dropped / len(rows)), 2))
        return valid

    # ------------------------------------------------------------------ enrichment
    def _fetch_profile(self, context: TaskContext, quality: DataQuality) -> CRMProfile:
        result = self.call_tool(context, "crm", cache=True, client_id=context.client_id)
        if result.ok:
            quality.crm_status = "ok"
            return result.data
        if result.error_type == "not_found":
            quality.crm_status, reason = "missing", "no CRM record for this client"
        else:
            quality.crm_status = "unavailable"
            reason = f"CRM unavailable after {result.attempts} attempt(s): {result.error}"
        quality.issues.append(RowIssue(section="crm", reason=f"{reason}; using a default profile (risk_tolerance=unknown)"))
        log_event(self.log, "fallback_used", f"{reason} -> default CRM profile", level=logging.WARNING)
        context.degrade("crm", reason, 0.20)
        return CRMProfile.default(context.client_id)

    def _fetch_market(self, context: TaskContext, quality: DataQuality) -> MarketBenchmarks | None:
        result = self.call_tool(context, "market_data", cache=True)
        if result.ok:
            quality.market_status = "ok"
            return result.data
        quality.market_status = "unavailable"
        quality.issues.append(RowIssue(section="market", reason=f"market data unavailable ({result.error}); "
                                                                "benchmark comparison skipped"))
        context.degrade("market_data", "market data unavailable; no benchmark comparison", 0.05)
        return None
