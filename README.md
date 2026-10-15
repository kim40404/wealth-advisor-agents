# Wealth Advisor Agents

A mini multi-agent system that prepares an advisory brief for a wealth advisor, with orchestration written in plain Python (no agent framework).

## 1. Overview

Given a client's financial data (JSON), the system pulls the client's profile from a (mock) CRM API and market benchmarks from a market-data source. It then computes portfolio and cash-flow metrics and detects anomalies with explainable statistical and rule-based methods (unusual transactions, spending trends, portfolio risk signals). When the findings are serious it pauses for a human advisor, then produces a structured `AdvisoryReport` (JSON + Markdown) with 3-6 prioritised recommendations, a transparent risk score, and an execution trace. It runs fully offline with **zero API keys**. Groq (free tier) is optional and only rewrites the narrative wording, never the numbers.

Quick start (macOS/Linux):

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python main.py --all --auto-approve
```

Quick start (Windows PowerShell):

```powershell
python -m venv .venv; .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py --all --auto-approve
```

Reports are written to `samples/output/`, logs to `logs/`, and long-term memory to `data/memory/`.

---

## 2. Architecture

```mermaid
flowchart TB
    CLI["main.py (CLI)"] --> ORCH
    BOOT["bootstrap.py<br/>composition root"] -. wires concrete classes .-> ORCH

    subgraph ORCHESTRATION["Orchestration"]
        ORCH["OrchestratorAgent<br/>plan, route, retry or abort, finalize report"]
    end

    subgraph AGENTS["Specialised agents (BaseAgent)"]
        DF["DataFetcherAgent<br/>load + validate, CRM, market data"]
        AN["AnalyzerAgent<br/>metrics, anomalies, risk score"]
        AD["AdvisorAgent<br/>recommendations + narrative"]
    end

    ORCH -->|fetch_data| DF
    ORCH -->|analyze| AN
    ORCH -->|human_checkpoint| HITL["HumanCheckpoint<br/>CLIApproval / AutoApprove / FileDecision"]
    ORCH -->|advise| AD
    ORCH <-->|"load / save (persist_memory)"| LTM[("LongTermMemory<br/>data/memory/CLIENT.json")]
    CTX[["TaskContext + SessionMemory<br/>one per run, shared by all steps"]] --- ORCH

    DF & AN & AD -->|"tools.call(name, **kwargs)"| REG["ToolRegistry<br/>timeout, retry + backoff + jitter,<br/>circuit breaker, latency, structured logs"]

    REG --> T1["client_data"] --> S1[("data/clients/*.json")]
    REG --> T2["crm"] --> S2["CRMClient port<br/>MockCRMClient"]
    REG --> T3["market_data"] --> S3["MarketDataProvider port<br/>StaticMarketDataProvider"]
    REG --> T4["anomaly_detection<br/>13 pure detector functions"]
    REG --> T5["llm"] --> S5["LLMProvider port<br/>GroqProvider / RuleBasedProvider"]
```

| Layer | Where | Responsibility |
|---|---|---|
| Entry point | `main.py` | Parse CLI flags, pick the human-checkpoint mode, run one or all clients, write reports, print the summary and execution trace. |
| Composition root | `wealth_advisor/bootstrap.py` | The **only** module that instantiates concrete tools, providers, agents and memory. The CLI and the tests both use it. |
| Orchestration | `agents/orchestrator.py` | Builds an explicit plan of steps with dependencies, dispatches each step, applies the failure policy (retry step / continue partial / abort), runs the human checkpoint and the memory step, and assembles the report. |
| Specialised agents | `agents/data_fetcher.py`, `analyzer.py`, `advisor.py` | Each subclasses `BaseAgent` and implements `handle(context) -> AgentResult`. They see tools only through the injected `ToolRegistry`. |
| Tools | `tools/*.py` | `Tool` contract plus the `ToolRegistry`. External systems sit behind ports (`CRMClient`, `MarketDataProvider`, `LLMProvider`), so mocks can be swapped for real adapters. |
| Memory | `memory/short_term.py`, `memory/long_term.py` | `SessionMemory` (one run) and `LongTermMemory` (per-client JSON file behind an interface). |
| Human-in-the-loop | `hitl/checkpoint.py` | `HumanCheckpoint` interface with interactive, auto-approve and decisions-file implementations. |
| Cross-cutting | `models.py`, `config.py`, `logging_setup.py`, `utils/retry.py`, `reporting.py` | Pydantic domain models, settings from env, structured logging, retry/backoff/circuit breaker, JSON + Markdown rendering. |

### Project structure

```
wealth-advisor-agents/
├── main.py                       CLI entry point
├── requirements.txt              pydantic, requests, python-dotenv, pytest
├── pytest.ini                    so plain `pytest` finds the package
├── .env.example                  GROQ_API_KEY=, GROQ_MODEL=..., LOG_LEVEL=INFO
├── wealth_advisor/
│   ├── config.py                 Settings + AnomalyThresholds (all thresholds in one place)
│   ├── models.py                 Client, Transaction, Holding, CRMProfile, Anomaly, Insight,
│   │                             AdvisoryReport, AgentResult, TaskContext, HumanReview, ...
│   ├── logging_setup.py          console + JSON-lines logging with run_id/client_id/agent/step
│   ├── bootstrap.py              composition root (added: shared by CLI and tests)
│   ├── reporting.py              JSON/Markdown writers + console summary (added: keeps main.py thin)
│   ├── agents/                   base.py, orchestrator.py, data_fetcher.py, analyzer.py, advisor.py
│   ├── tools/                    base.py, registry.py, client_data.py, crm.py, anomaly.py, market.py, llm.py
│   ├── memory/                   short_term.py, long_term.py
│   ├── hitl/                     checkpoint.py
│   └── utils/                    retry.py
├── data/
│   ├── clients/                  C001_balanced.json, C002_anomalies.json, C003_messy.json
│   ├── crm/crm_records.json      mock CRM (C001, C002 only)
│   ├── market/benchmarks.json    indices, model portfolios, risk-free rate
│   └── memory/                   long-term memory written at runtime (gitignored)
├── samples/input/                client inputs + decisions_C002.json
├── samples/output/               real generated reports, console transcript, example JSONL log
└── tests/                        5 test modules + conftest.py (85 tests, no network)
```

Deviations from the suggested layout, each with a reason:

- **`bootstrap.py`** and **`reporting.py`** were added. Wiring concrete classes in one place is what keeps agents free of concrete imports, and rendering stays out of the CLI.
- **`Tool.execute()` returns plain data or raises a typed `ToolError`**, and `ToolRegistry.call()` is what returns `ToolResult(ok, data, error, error_type, latency_ms, attempts)`. Timing, retries, timeouts and the error-to-result conversion then live in one place instead of being repeated in every tool.
- **`BaseAgent.run()` is a template method.** It times the call and converts any crash into a failed `AgentResult`. Subclasses implement `handle()`, so no agent can crash the run with a traceback.
- **Two extra exception types**, `NotFoundError` and `ToolTimeoutError`, sit next to `ToolError` / `TransientToolError` / `DataValidationError`. "CRM record missing" (do not retry) has to be distinguished from "CRM down" (retry).
- **`Insight` is the recommendation model** (`action`, `rationale`, `priority`, `linked_anomalies`, `confidence`).

---

## 3. Agent interactions and flow

```mermaid
sequenceDiagram
    autonumber
    participant CLI as main.py
    participant O as Orchestrator
    participant M as LongTermMemory
    participant DF as DataFetcher
    participant R as ToolRegistry
    participant AN as Analyzer
    participant H as HumanCheckpoint
    participant AD as Advisor
    CLI->>O: process("C002")
    O->>M: load history (past runs, anomaly history, advisor overrides)
    O->>DF: run(context)
    DF->>R: call client_data, crm (cached), market_data
    R-->>DF: ToolResult ok or error (never an exception)
    DF-->>O: AgentResult success or partial + data_quality
    O->>AN: run(context)
    AN->>R: call anomaly_detection
    AN-->>O: metrics, anomalies (new or recurring), risk score + breakdown
    alt any high or critical anomaly, or risk score >= 60
        O->>H: review(ReviewRequest)
        H-->>O: HumanReview approve, dismiss, override or abort
        opt advisor dismissed or overrode something
            O->>AN: re-run analyze with the decisions applied
        end
    end
    O->>AD: run(context)
    AD->>R: call llm with deterministic facts (Groq or rule-based fallback)
    AD-->>O: 3-6 recommendations + narrative
    O->>M: save run summary, anomaly history, decisions
    O-->>CLI: AdvisoryReport (status, confidence, trace)
```

### Step by step

The orchestrator builds this plan explicitly (`DEFAULT_PLAN` in `agents/orchestrator.py`). Each step names its handler, dependencies and failure policy:

| # | Step | Handler | Depends on | On failure |
|---|---|---|---|---|
| 1 | `fetch_data` | `DataFetcherAgent` | - | Retry the step once if the error is transient, then **abort** with an error report. Nothing can be analysed without data. |
| 2 | `analyze` | `AnalyzerAgent` | fetch_data | **Abort**: advice without analysis would be misleading. |
| 3 | `human_checkpoint` | `HumanCheckpoint` | analyze | **Abort** (e.g. invalid decisions file). It never silently auto-approves. |
| 4 | `advise` | `AdvisorAgent` | human_checkpoint | **Continue**: the report keeps metrics and anomalies and is marked `partial`. |
| 5 | `persist_memory` | orchestrator | analyze | **Continue**: the report is still delivered and marked `partial`. |

1. **Start.** The orchestrator creates a `run_id`, opens `logs/run_<run_id>.jsonl`, loads the client's long-term memory and creates the shared `TaskContext`.
2. **fetch_data.** Loads the client JSON and validates every row with pydantic. Bad rows are dropped and listed, never fatal. Then it calls the CRM (cached for the run) and market data. A missing or unavailable CRM falls back to a default profile (`risk_tolerance="unknown"`), and each degradation lowers `confidence`.
3. **analyze.** Computes metrics, runs the anomaly tool, marks findings `new` / `recurring` against memory, re-applies past advisor dismissals and severity overrides, and computes the risk score with its breakdown.
4. **human_checkpoint.** Runs only if an active anomaly is high/critical or the risk score is at least 60. If the advisor changes anything, the orchestrator routes back to `analyze` so the risk score and recommendations reflect the decisions. On abort, the decisions are saved and the remaining steps are skipped.
5. **advise.** Deterministic rules turn anomaly groups into recommendations. The LLM tool, or its rule-based fallback, only words the narrative.
6. **persist_memory.** Appends a run summary, updates the anomaly history and stores advisor decisions.
7. **Finalize.** Builds the report with `status` (`success` / `partial` / `failed` / `aborted`), `confidence` (1.0 minus the recorded penalties), the execution trace and every routing decision with its reason.

Routing decisions are logged with their reason, for example (from `samples/output/console_output.txt`):

```
routing_decision: fetch_data returned partial results (crm: CRM unavailable after 3 attempt(s): CRM API returned 503
  Service Unavailable (simulated); using a default profile (risk_tolerance=unknown)) -> continuing with partial data,
  confidence lowered to 0.80
routing_decision: 6 high/critical anomalies; risk score 71 >= threshold 60 -> pausing for human review (file mode)
routing_decision: human_checkpoint changed the inputs of analyze (apply the advisor's dismissals and overrides) -> re-running analyze
routing_decision: fetch_data failed (could not load client data: no data file for client 'C999') -> aborting the run with an error report
```

---

## 4. Tool abstraction

Agents receive a `ToolRegistry` in their constructor and call tools **by name**. They never import or construct a concrete tool. Only `bootstrap.py` does that.

```python
# agents/data_fetcher.py: the agent only knows the tool's name and its arguments
result = self.call_tool(context, "crm", cache=True, client_id=context.client_id)
if result.ok:
    return result.data                       # CRMProfile
if result.error_type == "not_found":         # failures are values, not exceptions
    ...                                      # default profile, flag it, lower confidence
```

`BaseAgent.call_tool()` adds the per-run session cache, so the CRM is called once per client per run even if the step is retried. It then delegates to `ToolRegistry.call()`, which wraps every call with:

- **timeout** (per tool, `Tool.timeout_s`),
- **retry with exponential backoff and jitter** (3 attempts) for `TransientToolError` / timeouts only,
- **circuit breaker**: after 2 consecutive failed calls, a tool is skipped for the rest of the run,
- **latency measurement and structured logs** (`tool_call`, `tool_retry`, `tool_failed`, `circuit_open`),
- **error-to-result conversion**: agents always get `ToolResult(ok, data, error, error_type, latency_ms, attempts)`. An unexpected bug inside a tool becomes `error_type="unexpected"` with its traceback in the JSONL log.

Because external systems sit behind ports, swapping the mock CRM for Salesforce means writing one `CRMClient.fetch_profile()` adapter. Agents do not change.

### Adding a new tool (about 10 lines)

```python
# wealth_advisor/tools/fx.py
from .base import Tool, TransientToolError

class FxRateTool(Tool):
    name = "fx_rate"
    description = "Spot FX rate between two currencies."
    timeout_s = 3.0

    def __init__(self, provider):
        self._provider = provider

    def execute(self, *, base: str, quote: str) -> float:
        return self._provider.rate(base, quote)   # raise TransientToolError on outages -> auto-retried

# bootstrap.py
registry.register(FxRateTool(MyFxProvider()))

# any agent
rate = self.call_tool(context, "fx_rate", base="EUR", quote="USD")
```

---

## 5. Anomaly detection

All detectors live in `tools/anomaly.py` as **pure functions** `(DetectionInput, AnomalyThresholds) -> list[Anomaly]`, are deterministic and need no LLM. Every anomaly has an `id`, `type`, `severity`, `evidence` (the transactions and numbers), a plain-English `explanation` and the `rule_or_method`. Ids are stable fingerprints (`concentration:NVDA`, `duplicate_transaction:C002-T0057`), which is what makes `new` / `recurring` and "previously dismissed" work across runs. Thresholds live in `config.AnomalyThresholds`.

| Type | Method / rule | Default threshold | Severity | Why |
|---|---|---|---|---|
| `zscore_outlier` | Per-category z-score of debit amounts, **leave-one-out** baseline | z > 3, category with at least 9 payments | medium; high if z > 6 | Flags a payment that is unusual *for that category*. Leaving the candidate out of its own mean/std stops a single huge outlier from inflating the std and hiding itself. |
| `iqr_outlier` | Tukey fence on card amounts | > Q3 + 3 x IQR, at least 12 card payments | low; medium beyond Q3 + 6 x IQR | Distribution-free and robust to skew. 3 x IQR ("extreme" fence) instead of 1.5 x, because spending is right-skewed and 1.5 x over-flags normal shopping. |
| `large_transaction` | Single debit vs monthly income | > 50% of monthly income | high; critical at 100% or more | A single payment of that size relative to income needs a conversation regardless of the payee. |
| `new_counterparty_transfer` | Transfer to a payee never seen before | >= USD 2,000, after a 30-day baseline | high | Classic authorised-push-payment / mule signal. The baseline window avoids flagging every payee in the first month of data. |
| `velocity_burst` | Sliding window over card payments | >= 4 payments within 60 minutes | medium; high at 8 or more | Rapid small charges across merchants are a card-testing / compromised-card pattern. |
| `unusual_hour` | Debit timestamp (client wall-clock) | 00:00-05:00 and >= USD 100 | low; medium if >= USD 1,000 | Night-time large outflows are rare for most clients. The amount floor ignores late-night snacks. |
| `duplicate_transaction` | Same merchant + same amount | within 10 minutes | medium | Double swipe / duplicate settlement, usually recoverable through a dispute. |
| `cross_border_transfer` | Transfer currency or destination | foreign currency, or country in a high-risk list (demo: KP, IR, MM) | medium (foreign); high / critical (high-risk) | AML-relevant routing information. |
| `spending_trend` | Month-over-month spending (card, direct debit, ATM, fees; excludes investments and transfers) | > +30% | medium; high if > +60% | Lifestyle creep or financial stress. The evidence lists the categories driving the change. |
| `low_cash_buffer` | Cash holdings / average monthly spending | < 3 months | medium; high if < 1 month | Emergency-fund guideline. Skipped when no holdings are known. |
| `concentration` | Single **non-diversified** holding weight | > 40% of portfolio | high; critical if > 60% | Single-name risk. ETFs and funds (`diversified: true`) are exempt, so an S&P 500 ETF is not "concentration". |
| `allocation_mismatch` | Equity + crypto share vs CRM risk tolerance | conservative 60%, moderate 80% | high; critical if 20+ points over | Suitability: the portfolio does not match the documented risk profile. Skipped when risk tolerance is unknown. |
| `holding_drawdown` | Drawdown from peak value (or cost basis) | > 20% | medium; high if > 40% | Prompts a review of the investment case or a tax-loss harvest. |

**Not over-flagging:** the healthy client `C001` produces **zero** anomalies, and a test enforces it.

### Risk score (0-100, transparent)

Each *active* anomaly (not dismissed by the advisor) adds points by severity (low 3, medium 6, high 12, critical 18) to its component. Each component is capped:

| Component | Max | Source |
|---|---|---|
| `transaction_behaviour` | 35 | transaction-level anomalies |
| `portfolio_risk` | 30 | concentration, allocation mismatch, drawdown |
| `liquidity_and_cashflow` | 25 | cash buffer, spending trend |
| `data_and_compliance_gaps` | 10 | +5 if risk tolerance is unknown, +5 if KYC is not verified |

The breakdown is in the report, with a reason per component (e.g. `9 active anomalies (1 critical, 3 high, 5 medium) = 84 points, capped at 35`), and a test checks that the components always sum to the total.

---

## 6. Error handling and fallbacks

Every failure below is covered by a test in `tests/test_error_handling.py`, `test_orchestrator.py` or `test_tools.py`. None of them produces a traceback on the console. Tracebacks for unexpected bugs go to the JSONL log only.

| Failure | Behaviour | Effect on report |
|---|---|---|
| CRM outage (`--simulate-failures crm_failure_rate=0.7`) | Registry retries 3 times with exponential backoff + jitter, then the agent uses a default profile (`risk_tolerance=unknown`) and the orchestrator logs the routing decision | `partial`, confidence -0.20, +10 data-gap risk points, recommendation to complete the CRM profile |
| CRM timeout (`crm_timeout`) | Registry timeout (2 s) is treated as transient and retried, then the same fallback as above | `partial`, -0.20 |
| CRM record missing (`crm_missing`, client C003) | `not_found` is permanent, so it is not retried. Default profile | `partial`, -0.20 |
| A tool keeps failing | Circuit breaker opens after 2 consecutive failed calls. Later calls in the run return `circuit_open` instantly | as per the calling step |
| Market data missing or invalid | No benchmark comparison | `partial`, -0.05 |
| Client file missing / unknown client id | `fetch_data` fails (not retryable) and the run is aborted | `failed`, confidence 0, clear error, CLI exit code 1 |
| Path-like client id (`../x`) | Rejected by the CLI and by `ClientDataTool` (trust boundary) | usage error / `failed` |
| Malformed JSON, or top level not an object | `DataValidationError` with line number, run aborted | `failed` |
| Transient read error on the client file | Orchestrator retries the whole `fetch_data` step once | `success` if the retry works |
| Invalid rows: missing amount, bad date, unknown currency, non-numeric or negative amount, missing id, duplicate id, unknown type, negative or unclassified holding | Row dropped and listed in `data_quality.issues` with the reason | `partial`, -min(0.25, 0.5 x share dropped) for transactions, -min(0.15, 0.3 x share) for holdings |
| Empty transaction list / all transactions invalid | Cash-flow metrics empty, transaction rules skipped | `partial`, -0.25 |
| No holdings | Portfolio rules skipped, cash buffer n/a | `partial`, -0.15 |
| Missing or unknown base currency / missing monthly income | Assume USD / infer income from credits | -0.10 / -0.05 |
| One anomaly detector raises | The other detectors still run, the error is recorded | `partial`, -0.05 |
| LLM: no key, HTTP error, 429/5xx, timeout, invalid JSON, wrong recommendation ids, **numbers not present in the facts** | Rule-based narrative, `fallback_used` logged | No confidence change (all numbers are deterministic). `llm_used: rule_based` |
| Advisor step fails | Continue without recommendations | `partial` |
| Memory file corrupt | Moved to `<id>.corrupt.json`, fresh history | run unaffected |
| Memory store unreadable / not writable | Run continues without history / `persist_memory` failed | -0.05 / `partial` |
| Decisions file missing, invalid or for another client | Checkpoint fails and the run is aborted; it never falls back to auto-approve | `failed` |
| Interactive input closed (EOF) at the checkpoint | Treated as abort: stopping is safer than approving unreviewed risk | `aborted` |

`confidence = max(0.05, 1 - sum(penalties))`, 0 for failed runs. Each penalty is listed in `confidence_notes`.

---

## 7. Memory layer and human-in-the-loop

### 7.1 Memory

**Short-term: `SessionMemory`** (one per run, inside `TaskContext`)
- Intermediate step results: `context.result("analyze")` reads from the session store.
- An event timeline: step started/completed, routing decisions.
- A tool-result cache: `call_tool(..., cache=True)` means the CRM is called **once** per client per run, even when the orchestrator retries `fetch_data`. A test asserts `crm.calls == 1`.

**Long-term: `LongTermMemory`** (interface) / `JSONFileMemory` (implementation), one file per client in `data/memory/<client_id>.json`, written atomically (temp file + rename):
- `runs[]`: date, status, risk score, confidence, top anomalies, all anomaly ids, recommendations,
- `anomaly_history{}`: first/last seen, times seen, last severity per anomaly fingerprint,
- `overrides[]`: every advisor decision with who/when/what/note.

How it is used:
- The **Analyzer** marks anomalies `new` or `recurring (seen Nx)`, re-applies past **dismissals** (shown as "previously dismissed by advisor", excluded from the score and the review trigger) and past **severity overrides**, and lists anomalies resolved since the last run.
- The **Advisor** narrative states the change since the last review, e.g. `Risk score rose from 42 to 71 since the review on 2026-10-01.` (tested).

Excerpt from `samples/output/memory_C002.json` (after the three C002 sample runs):

```json
"anomaly_history": {
  "large_transaction:C002-T0108": {"type": "large_transaction", "times_seen": 3, "last_severity": "critical", ...}
},
"overrides": [{
  "reviewer": "Jordan Patel (Relationship Manager)", "mode": "file", "action": "dismiss",
  "anomaly_id": "duplicate_transaction:C002-T0057",
  "note": "Client confirmed two separate fuel purchases (two cars filled up)."
}]
```

**Production path:** the interface is just `load(client_id)` / `save(history)`. A SQLite/Postgres adapter would map it to three tables (`runs`, `anomaly_history`, `overrides`, keyed by `client_id`) and, at scale, gain finer-grained methods (`append_run`, `record_override`) to avoid rewriting the aggregate. A vector store (pgvector or similar) would sit next to it to retrieve semantically similar past narratives and advisor notes. Client data at rest would be encrypted, with retention rules.

### 7.2 Human-in-the-loop

**When it pauses:** any active anomaly is high/critical, or the risk score is at least `review_risk_threshold` (60). Otherwise the step records `not_required` and the run continues.

**What the advisor can do:** approve; dismiss a specific anomaly as a false positive (with a note); override an anomaly's severity; override the client's risk tolerance; abort.

**Modes** (`HumanCheckpoint` interface):

| Mode | How | Use |
|---|---|---|
| `CLIApproval` | default when stdin is a terminal | interactive review |
| `AutoApprove` | `--auto-approve` | CI, tests, demos |
| `FileDecision` | `--decisions path.json` | non-interactive overrides (refuses a file written for another client) |

Without a terminal and without one of the two flags, the CLI exits with a usage error instead of guessing.

**What happens with the decisions:** they are logged (`human_decision` events), validated (unknown anomaly ids are ignored with a warning), and applied. Dismissals and severity overrides cause a **re-run of `analyze`**, so the risk score and recommendations reflect them. They are written to the report's `human_review` section (who, when, mode, decisions, plain-English `changes`) and stored in long-term memory, so the next run shows the false positive as "previously dismissed by advisor".

Interactive session (excerpt; anomalies 2-7 and the command help are shortened):

```
==============================================================================
HUMAN REVIEW REQUIRED - Marcus Webb (C002)
Risk score 71/100 (review threshold 60) | risk tolerance: conservative
Why: 6 high/critical anomalies; risk score 71 >= threshold 60
------------------------------------------------------------------------------
 1. CRITICAL large_transaction
      USD 18,500.00 transfer to Apex Global Holdings Ltd on 2026-09-21 02:14
      equals 154% of monthly income (USD 12,000.00); threshold is 50%.
 ...
 8. MEDIUM   duplicate_transaction
      Two identical USD 64.20 charges at Shell 4 minutes apart (2026-08-19
      18:42 and 18:46); likely a duplicate charge.
==============================================================================
Commands: a | d <n> [note] | s <n> <severity> [note] | r <tolerance> [note] | x [note] | ?
Reviewer name [advisor]: Jane Advisor
review> d 8 two cars
  recorded: dismiss duplicate_transaction:C002-T0057
review> a
```

`human_review` section from `samples/output/with_decisions/C002_report.md`:

```
- Required: True; outcome: **modified**
- Triggered by: 6 high/critical anomalies; risk score 71 >= threshold 60
- Reviewer: Jordan Patel (Relationship Manager) (file mode) at 2026-10-15 14:30 UTC
- Dismissed duplicate_transaction:C002-T0057 as a false positive (Client confirmed two separate fuel purchases (two cars filled up).)
- Dismissed iqr_outlier:C002-T0079 as a false positive (Anniversary dinner; the client mentioned it in advance.)
- Severity of zscore_outlier:C002-T0079: high -> low (Same anniversary dinner; keep on record at low severity.)
- Risk score after review: 71 -> 71
```

(The score stays at 71 because the transaction component is already at its 35-point cap. The cap is deliberate, so that many small signals cannot dominate the score.) The next run (`samples/output/rerun_after_review/`) shows:

```
| MEDIUM | `duplicate_transaction:C002-T0057` | recurring (seen 2x); previously dismissed by advisor (Jordan Patel ... on 2026-10-15): Client confirmed two separate fuel purchases (two cars filled up). | ...
| LOW (was high) | `zscore_outlier:C002-T0079` | recurring (seen 2x); severity previously set to low by advisor (Jordan Patel ...) | ...
```

---

## 8. Logging and observability

Python `logging` with two handlers:
- **Console** (stderr): one readable line per event, `HH:MM:SS LEVEL [agent:step] event: message (duration)`.
- **JSON lines** (`logs/run_<run_id>.jsonl`, DEBUG and above): one object per event.

Every record carries `ts`, `level`, `logger`, `run_id`, `client_id`, `agent`, `step`, `event`, `message`, plus event-specific fields (`tool`, `attempt`, `duration_ms`, `error_type`, `decision`, `anomaly_id`, `severity`, `reviewer`, ...). `run_id` / `client_id` / `agent` / `step` come from context variables set by the orchestrator, and the registry copies that context into its worker threads. A CRM call made inside the data fetcher is therefore logged with `agent=data_fetcher, step=fetch_data` without the tool knowing anything about it.

Events: `run_started`, `memory_loaded`, `step_started`, `tool_call`, `tool_retry`, `tool_failed`, `tool_skipped`, `circuit_open`, `cache_hit`, `data_quality_issue`, `routing_decision`, `anomaly_detected`, `risk_scored`, `human_decision`, `fallback_used`, `step_completed`, `memory_saved`, `run_completed`, `error`.

Sample lines (`samples/output/example_run_C002_with_decisions.jsonl`):

```json
{"ts": "2026-10-15T14:30:16.893+00:00", "level": "INFO", "logger": "wealth_advisor.agent.orchestrator", "run_id": "20261015T213016-50541c", "client_id": "C002", "agent": "data_fetcher", "step": "fetch_data", "event": "step_started", "message": "fetch_data -> data_fetcher", "attempt": 1}
{"ts": "2026-10-15T14:30:16.905+00:00", "level": "INFO", "logger": "wealth_advisor.agent.orchestrator", "run_id": "20261015T213016-50541c", "client_id": "C002", "agent": "hitl", "step": "human_checkpoint", "event": "routing_decision", "message": "6 high/critical anomalies; risk score 71 >= threshold 60 -> pausing for human review (file mode)", "decision": "pause_for_review"}
```

At the end of every run the CLI prints the execution trace (step, agent, status, attempts, duration) and the log file path. The same trace is in the report's `execution_trace`.

**In production** I would ship the JSONL with Vector/Fluent Bit to the log platform (ELK, Loki, Datadog). I would also map the same structure onto OpenTelemetry: `run_id` as the trace id, one span per step and per tool call (attributes: agent, tool, attempts, error_type), and metrics for tool latency, retry count, circuit-open count, LLM fallback rate and anomalies by type and severity, with alerts on `circuit_open` and rising fallback rates. PII (names, counterparties) would be redacted or hashed before logs leave the service.

---

## 9. Key decisions and trade-offs

- **No agent framework.** The orchestration is about 400 lines of plain Python: an explicit plan, a dispatcher and a failure policy. I get full control and readability: every routing decision is visible, logged and unit-tested, and there is nothing hidden in a framework's callback chain. The cost is speed of development: tool-calling loops, LLM-driven planning and integrations would come for free with LangGraph or CrewAI. For a regulated, auditable workflow, I prefer explicit control.
- **Deterministic anomaly detection instead of ML/LLM.** In wealth management every flag must be explainable to a client, a compliance officer and an auditor. Z-score, IQR and rules give the exact evidence and threshold for each finding, are reproducible, and need no training data, which 3 months of 3 clients would not provide anyway. The cost is lower recall on novel patterns. An Isolation Forest could be added later behind the same tool interface.
- **The LLM only writes the narrative.** The advisor rules produce the recommendations and every number. The LLM gets a facts JSON and may only reword it. Its output is schema-validated, the recommendation ids must match, and a grounding check rejects any number that is not in the facts. On any failure the rule-based narrative is used. The cost is that the LLM cannot add insight beyond the facts, which is deliberate here.
- **Fixed plan with a policy per step, not LLM planning.** The data dependencies are strictly linear (you cannot analyse before fetching), so a dynamic planner would add non-determinism without benefit. The plan is still data (`PlanStep` list), so steps can be added or reordered without touching the dispatcher.
- **JSON-file memory.** Zero dependencies, human-readable, easy to inspect and to commit as a sample. It does not scale to many clients or concurrent writers (no locking). The interface is two methods, so moving to SQLite/Postgres is a contained change (section 7).
- **Sequential, synchronous orchestration.** It is simple to reason about, and the runtime is milliseconds. Parallelism would fit in two places: inside `fetch_data` (client file, CRM and market data are independent and I/O-bound, a good fit for `asyncio.gather` or a thread pool), and across clients for `--all`. I kept the code synchronous because async would complicate every signature for no measurable gain at this size. The registry already runs tools on a thread pool for timeouts, so moving to concurrent tool calls is a small step.
- **Thread-based timeouts.** A timed-out tool thread cannot be killed; it finishes in the background. This is fine for I/O-bound tools. CPU-heavy tools would need process isolation (noted in `tools/registry.py`).
- **Capped risk components.** Many low-severity signals cannot outweigh structural risk, at the cost that once a component is saturated, dismissing one more anomaly does not move the score (visible in the C002 decisions sample).
- **Conservative human checkpoint.** Missing input, an invalid decisions file or a file for another client leads to abort, never auto-approve. Unreviewed high-risk findings should not silently flow into advice.

---

## 10. Assumptions

- **Mock CRM schema:** `risk_tolerance` (conservative / moderate / aggressive), `goals[]`, `investment_horizon_years`, `kyc_status` (verified / pending / expired), `relationship_manager`, `last_contact_date`. Missing records mean `risk_tolerance="unknown"`.
- **Single base currency per client (USD in the samples).** A transaction's `amount` is always in the base currency (as booked), and `currency` is the original instructed currency, used for the cross-border rule.
- **Transactions:** positive `amount` with `direction` debit/credit; `type` in card, direct_debit, transfer, deposit, atm, fee. "Spending" means card + direct debit + ATM + fees, excluding investment contributions and transfers to third parties. Timestamps are the client's local wall-clock time; the sample data covers 3 full months.
- **Holdings:** `market_value` is current, `peak_value` (optional) is used for drawdown, otherwise `cost_basis`. `diversified: true` marks funds/ETFs. The "return vs benchmark" compares the unrealised return on cost with a model portfolio's 1-year return, a simplification because the holding period is not modelled.
- **Thresholds are demo values** chosen to be sensible and to make the planted anomalies findable without over-flagging the clean client. They live in one place (`AnomalyThresholds`) for tuning.
- **The human in the loop is the wealth advisor or relationship manager**, not the end client.
- **This is not financial advice.** Recommendations are decision support for a licensed professional.

---

## 11. How to run

Requires Python 3.10 or newer (the test suite passes on 3.10 and 3.14).

**Setup: macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # optional: put GROQ_API_KEY=... in .env
```

**Setup: Windows PowerShell**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1   # if blocked: Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
pip install -r requirements.txt
Copy-Item .env.example .env  # optional: put GROQ_API_KEY=... in .env
```

(Without activating, use `.venv\Scripts\python main.py ...` on Windows or `.venv/bin/python main.py ...` on macOS/Linux.)

**Run** (the same commands on every OS):

```bash
python main.py --client C002                      # interactive checkpoint when run in a terminal
python main.py --client C002 --auto-approve
python main.py --client C002 --decisions samples/input/decisions_C002.json
python main.py --client C003 --auto-approve       # messy data, missing CRM record -> partial report
python main.py --client C001 --auto-approve --simulate-failures crm_failure_rate=0.7
python main.py --all --auto-approve               # every client in data/clients
```

Other options:

| Flag | Meaning |
|---|---|
| `--simulate-failures OPTION [...]` | `crm_failure_rate=0.7`, `crm_timeout`, `crm_missing`, `crm_latency_ms=300`, `seed=7` (comma or space separated; the failure RNG is seeded with 42 by default so demos are reproducible, use `crm_failure_rate=1.0` to force an outage) |
| `--no-llm` | ignore `GROQ_API_KEY` and use the rule-based narrative |
| `--output-dir DIR` | where reports go (default `samples/output`) |
| `--memory-dir DIR` | long-term memory location (default `data/memory`) |
| `--log-level LEVEL` | console verbosity (the JSONL file always has DEBUG) |

Exit codes: `0` report produced (success / partial / aborted), `1` at least one run failed, `2` usage error.
To start with a fresh memory, delete `data/memory/*.json`.

**Tests** (no network needed; about 2 seconds):

```bash
pytest -q
```

```
85 passed in 2.1s
```

---

## 12. Sample input / output

Inputs (`samples/input/`, identical to `data/clients/`):

| File | What it shows |
|---|---|
| [`C001_balanced.json`](samples/input/C001_balanced.json) | Healthy client, 99 transactions, diversified portfolio: **0 anomalies**, no review needed |
| [`C002_anomalies.json`](samples/input/C002_anomalies.json) | 117 transactions with planted anomalies: USD 18,500 transfer to a new counterparty at 02:14, duplicate Shell charge, a 6-payment velocity burst, a USD 780 dinner outlier, EUR transfer to a new payee, spending +40% month over month, NVDA at 45%, conservative CRM profile with 76% equities/crypto, TSLA down 28% |
| [`C003_messy.json`](samples/input/C003_messy.json) | Dirty export: missing amount/id/timestamp, invalid date `2026-13-45`, unknown currency `XYZ`, non-numeric and negative amounts, duplicate id, unknown type, negative margin "holding", holding without asset class, lowercase currency, no income, **no CRM record** |
| [`decisions_C002.json`](samples/input/decisions_C002.json) | Advisor decisions: dismiss 2 false positives, downgrade 1 severity, approve |

Outputs (`samples/output/`, all real, generated in this order from an empty memory; see [`console_output.txt`](samples/output/console_output.txt)):

| Command | Output | Result |
|---|---|---|
| `python main.py --all --auto-approve` | [`C001_report.md`](samples/output/C001_report.md) / [`.json`](samples/output/C001_report.json) | success, risk 0/100, review not required |
| | [`C002_report.md`](samples/output/C002_report.md) / [`.json`](samples/output/C002_report.json) | success, risk 71/100, 13 anomalies, review auto-approved |
| | [`C003_report.md`](samples/output/C003_report.md) / [`.json`](samples/output/C003_report.json) | **partial**, confidence 0.56, 12 data-quality issues, CRM missing |
| `--client C002 --decisions samples/input/decisions_C002.json --output-dir samples/output/with_decisions` | [`with_decisions/C002_report.md`](samples/output/with_decisions/C002_report.md) | review **modified**, analysis re-run, anomalies now `recurring` |
| `--client C002 --auto-approve --output-dir samples/output/rerun_after_review` | [`rerun_after_review/C002_report.md`](samples/output/rerun_after_review/C002_report.md) | "previously dismissed by advisor", severity override remembered |
| `--client C001 --auto-approve --simulate-failures crm_failure_rate=0.7 --output-dir samples/output/crm_failure` | [`crm_failure/C001_report.md`](samples/output/crm_failure/C001_report.md) | **partial**, CRM failed 3 times, confidence 0.80 |
| `--client C999 --auto-approve --output-dir samples/output/errors` | [`errors/C999_report.md`](samples/output/errors/C999_report.md) | **failed** cleanly, exit code 1 |
| `--client C002 --auto-approve --output-dir samples/output/with_llm` (with `GROQ_API_KEY` set) | [`with_llm/C002_report.md`](samples/output/with_llm/C002_report.md) / [`.json`](samples/output/with_llm/C002_report.json) | narrative by **Groq** (`openai/gpt-oss-120b`), fourth C002 run so it also cites memory |

Also: [`example_run_C002_with_decisions.jsonl`](samples/output/example_run_C002_with_decisions.jsonl) (one full JSONL log) and [`memory_C002.json`](samples/output/memory_C002.json) (long-term memory after the three C002 runs).

**LLM usage:** only [`with_llm/`](samples/output/with_llm/C002_report.md) used the LLM (`"llm_used": "groq:openai/gpt-oss-120b"`). Every other sample was generated without a `GROQ_API_KEY` and uses the rule-based narrative (`"llm_used": "rule_based"`), which also demonstrates the fallback path. Compare its summary with [`rerun_after_review/`](samples/output/rerun_after_review/C002_report.md): the wording differs, but the risk score, anomalies and recommendation priorities come from the same deterministic analysis, and every number passed the grounding check.

**Model choice:** the brief suggested `llama-3.3-70b-versatile`, but Groq no longer serves that model (the API returns `model_not_found`; the system fell back to rule-based, as designed). The default is now `openai/gpt-oss-120b`, the largest general-purpose model Groq currently serves. Any other Groq model can be used by setting `GROQ_MODEL` in `.env`.

Console output (trimmed, `python main.py --client C002 --auto-approve`):

```
21:30:16 INFO    [orchestrator] routing_decision: execution plan: fetch_data -> analyze -> human_checkpoint -> advise -> persist_memory
21:30:16 INFO    [data_fetcher:fetch_data] tool_call: crm ok after 1 attempt(s) (0 ms)
21:30:16 INFO    [analyzer:analyze] anomaly_detected: CRITICAL large_transaction (new)
21:30:16 INFO    [analyzer:analyze] risk_scored: risk score 71/100 from 13 active anomalies
21:30:16 INFO    [hitl:human_checkpoint] routing_decision: 6 high/critical anomalies; risk score 71 >= threshold 60 -> pausing for human review (auto mode)
21:30:16 INFO    [advisor:advise] fallback_used: using the rule-based narrative: no LLM configured (GROQ_API_KEY not set)
21:30:16 INFO    [orchestrator] run_completed: run finished: status=success confidence=1.0 risk_score=71 (16 ms)

==============================================================================
Marcus Webb (C002)   run 20261015T213016-b2b990
Status: SUCCESS | Confidence: 1.00 | Risk score: 71/100 | Narrative: rule_based
Anomalies: 13 active (1 critical, 5 high, 7 medium); 0 suppressed by advisor | Human review: approved by auto-approve
Top recommendations:
  R1 [URGENT] Contact the client to verify 2 unusual outgoing payment(s), starting with USD 18,500.00 to [...]
  R2 [HIGH] Review flagged card activity with the client: dispute the duplicate USD 64.20 charge at Shell; [...]
  R3 [HIGH] Reduce the NVDA position from 45.0% to below 40% of the portfolio, phasing sales over 3-6 [...]

Execution trace:
  step              agent             status    attempts      duration
  fetch_data        data_fetcher      success          1        3.3 ms
  analyze           analyzer          success          1        6.7 ms
  human_checkpoint  hitl              success          1        0.2 ms
  advise            advisor           success          1        1.2 ms
  persist_memory    long_term_memory  success          1        2.3 ms

Report: samples/output/C002_report.json | samples/output/C002_report.md
Log:    logs/run_20261015T213016-b2b990.jsonl
==============================================================================
```

Report excerpt (`samples/output/C002_report.json`, trimmed):

```json
{
  "status": "success",
  "confidence": 1.0,
  "risk_score": 71,
  "risk_breakdown": [
    {"component": "transaction_behaviour", "points": 35, "max_points": 35,
     "reason": "9 active anomalies (1 critical, 3 high, 5 medium) = 84 points, capped at 35"},
    {"component": "portfolio_risk", "points": 30, "max_points": 30, "reason": "3 active anomalies (2 high, 1 medium) = 30 points"},
    {"component": "liquidity_and_cashflow", "points": 6, "max_points": 25, "reason": "1 active anomaly (1 medium) = 6 points"},
    {"component": "data_and_compliance_gaps", "points": 0, "max_points": 10, "reason": "risk tolerance known and KYC verified"}
  ],
  "anomalies": [{
    "id": "large_transaction:C002-T0108",
    "type": "large_transaction",
    "severity": "critical",
    "evidence": {"transaction": {"id": "C002-T0108", "timestamp": "2026-09-21T02:14", "amount": 18500.0,
                                 "counterparty": "Apex Global Holdings Ltd", "...": "..."},
                 "monthly_income": 12000.0, "share_of_income_pct": 154.2, "threshold_pct": 50.0},
    "explanation": "USD 18,500.00 transfer to Apex Global Holdings Ltd on 2026-09-21 02:14 equals 154% of monthly income (USD 12,000.00); threshold is 50%.",
    "rule_or_method": "single debit > 50% of monthly income",
    "status": "new"
  }, "..."],
  "recommendations": [{
    "id": "R3",
    "action": "Reduce the NVDA position from 45.0% to below 40% of the portfolio, phasing sales over 3-6 months to manage tax impact.",
    "rationale": "NVDA (NVIDIA Corp.) is 45.0% of the portfolio (USD 252,000.00), above the 40% single-position limit.",
    "priority": "high",
    "linked_anomalies": ["concentration:NVDA"],
    "confidence": 0.9
  }, "..."],
  "human_review": {"required": true, "outcome": "approved", "reviewer": "auto-approve", "mode": "auto", "...": "..."},
  "llm_used": "rule_based"
}
```

Messy client (`C003_report.md`, data-quality section, trimmed):

```
- Transactions valid: 54/63; holdings valid: 3/5; CRM: missing; market data: ok
- transactions #1 (C003-T9001): amount: Field required
- transactions #27 (C003-T9003): currency: Value error, unknown currency 'XYZ'
- transactions #30 (C003-T9002): timestamp: Input should be a valid datetime or date, month value is outside expected range of 1-12
- holdings #3 (MARGIN): market_value: Input should be greater than or equal to 0
- crm: no CRM record for this client; using a default profile (risk_tolerance=unknown)

Confidence was lowered because:
- -0.05: monthly income not declared; inferred from credit transactions
- -0.07: 9 of 63 transactions dropped as invalid
- -0.12: 2 of 5 holdings dropped as invalid
- -0.20: no CRM record for this client
```

---

## 13. What I'd do next with more time

- **Async / parallel agents:** fetch client data, CRM and market data concurrently (`asyncio.gather` or a thread pool in `fetch_data`), and run `--all` clients in parallel with a bounded worker pool.
- **Real CRM and market adapters** (Salesforce / HubSpot, a market-data vendor) behind the existing `CRMClient` / `MarketDataProvider` ports, with auth, rate-limit handling (`Retry-After`) and contract tests.
- **Vector memory:** embed past narratives and advisor notes for "similar situation" retrieval, next to a relational store for runs and overrides.
- **ML anomaly model** (Isolation Forest per client segment) as another detector behind the same `anomaly_detection` tool. Its scores would be reported next to the explainable rules, never instead of them.
- **API / UI layer:** a FastAPI service with a review queue so the human checkpoint becomes asynchronous (pause, notify the advisor, resume on decision) instead of a blocking prompt.
- **Auth and PII handling:** role-based access per advisor/book, encryption at rest for memory, PII redaction in logs, audit trail export for compliance.
- **Evaluation:** a labelled set of synthetic clients to measure precision/recall per rule and to tune thresholds per client segment.
- **Configurable plans and thresholds** per client segment (e.g. retirees vs young professionals) loaded from config instead of code defaults.
