# Paste everything below this line into Claude Code

You are building a take-home technical assessment for an **AI Engineer (Agent Systems)** role. Build the complete project end to end in the current folder, run it, test it, and make sure everything works before you finish. Work autonomously; do not stop to ask me questions unless something is truly blocked.

## Repository

- Name: `wealth-advisor-agents`
- Language: Python 3.10+
- It must run **with zero API keys** (rule-based fallback). An LLM (Groq, free tier) is optional and only improves the wording of the advisory narrative.
- Keep dependencies minimal: `pydantic`, `requests` (or `httpx`), `python-dotenv`, `pytest`. Do NOT use LangChain, CrewAI, AutoGen or any agent framework. The reviewers grade agent abstraction, so the orchestration must be our own clean code.

## The assignment (verbatim requirements, all must be met)

Build a mini multi-agent system for a **Wealth Advisor Assistant** that:
- Ingests client financial data (JSON)
- Fetches additional context via APIs (a mock CRM API)
- Performs analysis including **anomaly detection** (unusual transactions, trends, risk signals)
- Produces **structured outputs** for advisory decisions

Core requirements:
1. **Orchestrator Agent**: central coordinator, routes tasks between agents, manages execution flow.
2. **At least 2 specialized agents** (we build 4, see below).
3. **Tool usage abstraction**: clean interface for tools (API calls, data processing). Agents must not depend on raw implementations.
4. **Error handling**: graceful handling of API errors, missing data, etc.; system stays stable with fallback behaviour.
5. **Logging**: execution flow, decisions and errors, useful for debugging and observability.

Bonus (strongly preferred, implement both):
- **Memory layer**: short-term (session context) and long-term (historical insights / stored summaries).
- **Human-in-the-loop checkpoint**: manual validation/override at a critical step.

Deliverables: working codebase, README (architecture, agent interactions and flow, key decisions and trade-offs, assumptions, run instructions), sample input/output. Evaluation: system design clarity, agent abstraction and modularity, code quality and maintainability, edge-case handling, thoughtfulness of trade-offs.

## Project structure (create exactly this, adjust only if you have a clear reason and document it)

```
wealth-advisor-agents/
├── README.md
├── requirements.txt
├── .env.example                # GROQ_API_KEY=, GROQ_MODEL=llama-3.3-70b-versatile, LOG_LEVEL=INFO
├── .gitignore                  # .env, __pycache__, .pytest_cache, data/memory/*.json, logs/
├── main.py                     # CLI entry point
├── wealth_advisor/
│   ├── __init__.py
│   ├── config.py               # settings from env, sane defaults
│   ├── models.py               # pydantic models: Client, Transaction, Holding, CRMProfile, Anomaly, Insight, AdvisoryReport, AgentResult, TaskContext
│   ├── logging_setup.py        # structured logging (console + JSON lines file), run_id / agent / step fields
│   ├── agents/
│   │   ├── base.py             # BaseAgent (abstract): name, run(context) -> AgentResult; receives a ToolRegistry, never concrete tools
│   │   ├── orchestrator.py     # OrchestratorAgent: plan -> dispatch -> collect -> checkpoint -> finalize
│   │   ├── data_fetcher.py     # DataFetcherAgent: load + validate client JSON, call CRM tool, merge, report data-quality issues
│   │   ├── analyzer.py         # AnalyzerAgent: portfolio metrics + anomaly detection
│   │   └── advisor.py          # AdvisorAgent: turns analysis into recommendations; LLM-optional
│   ├── tools/
│   │   ├── base.py             # Tool protocol/ABC: name, description, execute(**kwargs) -> ToolResult(ok, data, error, latency_ms)
│   │   ├── registry.py         # ToolRegistry: register/get/call by name; wraps every call with timing, logging, retry, timeout
│   │   ├── client_data.py      # ClientDataTool: reads client JSON from data/clients/
│   │   ├── crm.py              # CRMTool -> talks to a CRMClient interface; MockCRMClient implementation with configurable failure rate / latency / missing records
│   │   ├── anomaly.py          # AnomalyDetectionTool: pure functions (z-score, IQR, rules)
│   │   ├── market.py           # MarketDataTool: mock benchmark returns / risk-free rate (static JSON), also behind the interface
│   │   └── llm.py              # LLMTool: LLMProvider interface; GroqProvider (HTTP, no SDK needed) + RuleBasedProvider fallback
│   ├── memory/
│   │   ├── short_term.py       # SessionMemory: in-run key/value + event timeline shared through TaskContext
│   │   └── long_term.py        # LongTermMemory: JSON-file store per client (past reports, anomaly history, advisor overrides); interface so it can swap to SQLite/vector DB
│   ├── hitl/
│   │   └── checkpoint.py       # HumanCheckpoint interface: CLIApproval (interactive), AutoApprove (for --auto-approve / tests), FileDecision (reads decisions JSON for non-interactive overrides)
│   └── utils/
│       └── retry.py            # retry with exponential backoff + jitter, circuit-breaker-lite (skip a tool after N consecutive failures in a run)
├── data/
│   ├── clients/                # 3 sample clients (see below)
│   ├── crm/crm_records.json    # mock CRM database
│   ├── market/benchmarks.json
│   └── memory/                 # long-term memory files are written here at runtime (keep a .gitkeep)
├── samples/
│   ├── input/                  # copies or links to the sample client inputs used in the README
│   └── output/                 # real generated reports (JSON + Markdown) from running the system, committed
├── logs/                       # runtime JSONL logs (gitignored, but commit one example log to samples/output/)
└── tests/
    ├── test_tools.py
    ├── test_agents.py
    ├── test_orchestrator.py
    ├── test_error_handling.py
    └── test_memory_hitl.py
```

## Agent design

Every agent subclasses `BaseAgent` and implements `run(context: TaskContext) -> AgentResult`. `AgentResult` has `status` (`success` | `partial` | `failed`), `data`, `warnings`, `errors`, `duration_ms`. Agents only get tools via `self.tools.call("tool_name", ...)` from the injected `ToolRegistry`; they never import concrete tool classes. That is the "tool usage abstraction" requirement, so make it obvious in code and README.

1. **OrchestratorAgent**
   - Builds an explicit execution plan (list of steps with dependencies): `fetch_data -> analyze -> human_checkpoint -> advise -> persist_memory`.
   - Dispatches each step to the right agent, passes a shared `TaskContext` (client_id, run_id, session memory, accumulated results).
   - Decides what to do on failure: retry step, continue with partial data (marked in the report), or abort with a clear error report. Never crash with a traceback for expected failures.
   - Loads long-term memory for the client at start (previous anomalies, past overrides) and passes it to the Analyzer/Advisor; writes the new summary at the end.
   - Logs every routing decision with the reason (e.g. "CRM unavailable after 3 retries -> continuing with partial profile, confidence lowered").

2. **DataFetcherAgent**
   - Loads client JSON via `ClientDataTool`, validates with pydantic. Bad rows (missing amount, bad date, unknown currency) are dropped and listed as data-quality warnings, not fatal.
   - Calls `CRMTool` for the client profile (risk tolerance, goals, investment horizon, KYC status, relationship manager, last contact date). If the CRM fails or the record is missing: use defaults (`risk_tolerance="unknown"`), flag it, continue.
   - Calls `MarketDataTool` for benchmarks.
   - Outputs a normalized, merged dataset + a `data_quality` section.

3. **AnalyzerAgent**
   - Portfolio metrics: total value, asset allocation %, concentration (top holding %, HHI), monthly net cash flow, savings rate, spending by category, simple return vs benchmark.
   - **Anomaly detection** via `AnomalyDetectionTool` (deterministic, explainable, no LLM needed):
     - Statistical: per-category amount z-score > 3 and IQR outliers on transaction amounts.
     - Rules: single transaction > X% of monthly income; transfers to a new/unseen counterparty above a threshold; rapid repeated transactions (velocity, e.g. >= 4 in 1 hour); unusual hours (00:00–05:00); duplicate transactions (same amount + merchant within 10 minutes); foreign-currency or high-risk-country transfers.
     - Trend/risk signals: spending trend up > 30% month over month; cash buffer < 3 months of expenses; portfolio concentration > 40% in one asset; allocation mismatch vs CRM risk tolerance (e.g. conservative client with > 60% equities/crypto); drawdown of a holding > 20%.
   - Every anomaly has: `id`, `type`, `severity` (low/medium/high/critical), `evidence` (the transactions/numbers), `explanation` (plain English), `rule_or_method`. Compare with long-term memory: mark anomalies as `new` or `recurring`.
   - Computes an overall `risk_score` 0–100 with a transparent breakdown.

4. **AdvisorAgent**
   - Turns metrics + anomalies + CRM goals into 3–6 recommendations, each with `action`, `rationale`, `priority`, `linked_anomalies`, `confidence`.
   - Uses `LLMTool`. With `GROQ_API_KEY` set it asks Groq for the narrative summary and wording, with a strict JSON schema in the prompt and pydantic validation of the response; on any failure (no key, HTTP error, timeout, invalid JSON) it falls back to `RuleBasedProvider` templates and logs the fallback. The numbers and anomalies always come from the deterministic analysis, never invented by the LLM.

## Human-in-the-loop checkpoint (critical step)

Between analysis and advice: if any anomaly is `high`/`critical`, or the risk score is above a threshold, the orchestrator pauses and shows the advisor a compact summary. The advisor can **approve**, **reject/dismiss** a specific anomaly (false positive, with a note), **override** severity or the client's risk tolerance, or **abort**. Decisions are logged, applied to the report (`human_review` section with who/when/what changed), and stored in long-term memory so a dismissed false positive is shown as "previously dismissed by advisor" next run.

Modes: interactive CLI (default when a TTY), `--auto-approve` (CI, tests, demos), `--decisions path.json` (non-interactive overrides).

## Memory

- **Short-term**: `SessionMemory` lives for one run inside `TaskContext`: intermediate results, event timeline, tool call cache (don't call the CRM twice for the same client in one run).
- **Long-term**: `LongTermMemory` writes `data/memory/<client_id>.json`: list of past run summaries (date, risk score, top anomalies, recommendations), anomaly history, human overrides. The analyzer uses it for "recurring" detection and trend over runs; the advisor mentions changes since the last review ("risk score rose from 42 to 67 since 2026-10-01"). Behind an interface; README explains how it would move to SQLite/Postgres or a vector store in production.

## Error handling (must be demonstrable)

- `ToolRegistry` wraps every tool call: timeout, retry with exponential backoff (3 attempts) for transient errors, typed exceptions (`ToolError`, `TransientToolError`, `DataValidationError`), and returns `ToolResult(ok=False, error=...)` instead of raising into agents.
- Circuit-breaker-lite: after N consecutive failures a tool is skipped for the rest of the run.
- Mock CRM supports `--simulate-failures` (e.g. `crm_failure_rate=0.5`, `crm_timeout`, `crm_missing`) so the reviewer can see graceful degradation.
- Missing client file, empty transaction list, malformed JSON, unknown client id, all transactions invalid, no holdings: each produces a clean report or a clear error message, never a stack trace.
- The final report always includes `status` and `confidence` that reflect what was degraded.

## Logging

- Python `logging`, two handlers: readable console output and a JSON-lines file `logs/run_<run_id>.jsonl`.
- Every record carries `run_id`, `client_id`, `agent`, `step`, `event` (e.g. `step_started`, `tool_call`, `tool_retry`, `routing_decision`, `anomaly_detected`, `fallback_used`, `human_decision`, `step_completed`, `error`), `duration_ms` where relevant.
- At the end print an execution trace table (step, agent, status, duration) and the log file path.

## Sample data (make it realistic and make the anomalies findable)

Create 3 clients in `data/clients/` (amounts in USD or IDR, pick one and be consistent; include `currency`). ~60–120 transactions each over 3 months, plus holdings and income.
- `C001_balanced.json`: healthy client, few or no anomalies (shows the system does not over-flag).
- `C002_anomalies.json`: several planted anomalies: a large transfer to a new counterparty at 02:14, a duplicate charge, a velocity burst of small card transactions, a 45% concentration in one tech stock, spending up ~40% month over month, conservative CRM risk profile with an aggressive portfolio.
- `C003_messy.json`: dirty data: missing fields, an invalid date, a negative balance holding, an unknown currency, and its CRM record is missing. It must still produce a partial report.

Mock CRM records for C001 and C002 (not C003). Benchmarks file with a few indices and a risk-free rate.

## CLI

```
python main.py --client C002                      # interactive checkpoint if TTY
python main.py --client C002 --auto-approve
python main.py --client C002 --decisions samples/input/decisions_C002.json
python main.py --client C003 --auto-approve       # messy data, missing CRM
python main.py --client C001 --auto-approve --simulate-failures crm_failure_rate=0.7
python main.py --all --auto-approve               # run every client
```

Output per run: `samples/output/<client_id>_report.json` (full structured `AdvisoryReport`) and `samples/output/<client_id>_report.md` (human-readable summary for an advisor), plus a short summary printed to the console.

`AdvisoryReport` fields: `run_id`, `generated_at`, `client` summary, `status`, `confidence`, `data_quality`, `metrics`, `risk_score` + breakdown, `anomalies[]`, `recommendations[]`, `human_review`, `memory_context` (what was compared to past runs), `execution_trace[]`, `llm_used` (provider name or `rule_based`).

## Tests (pytest, must all pass, no network needed)

- Tools: each anomaly rule finds its planted case and does not fire on the clean client.
- Registry: retry and fallback on a tool that fails twice then succeeds; circuit breaker after N failures.
- Agents: DataFetcher drops invalid rows with warnings; CRM missing gives defaults; Analyzer risk score breakdown sums correctly.
- Orchestrator: full happy path on C001 and C002 with `AutoApprove`; partial status on C003; abort path.
- HITL + memory: a dismissed anomaly is persisted and shown as previously dismissed in a second run; recurring anomaly detection across two runs (use a temp dir for memory).
- LLM: `LLMTool` falls back to rule-based when the provider raises or returns invalid JSON (mock the provider, no real HTTP).

## README.md (this is graded, write it carefully, in English)

Sections:
1. **Overview**: what it does in 3–4 sentences, plus a quick-start (3 commands).
2. **Architecture**: a Mermaid diagram (Orchestrator, 3 agents, ToolRegistry, tools, memory, HITL) and a short description of each layer.
3. **Agent interactions and flow**: a Mermaid sequence diagram of one run, and the step-by-step flow including what happens on failure.
4. **Tool abstraction**: how agents call tools by name through the registry, and how to add a new tool in ~10 lines (show the snippet).
5. **Anomaly detection**: table of every rule/method, threshold, and why.
6. **Error handling and fallbacks**: table of failure, behaviour, effect on report confidence.
7. **Memory layer** and **Human-in-the-loop**: how each works, with example output.
8. **Logging and observability**: sample log lines, what fields exist, how you would ship them to an observability stack in production.
9. **Key decisions and trade-offs**: e.g. no agent framework (control and testability vs speed of development), deterministic anomaly detection vs ML/LLM (explainability and auditability matter in wealth management), LLM only for narrative (no hallucinated numbers), JSON-file memory (simplicity vs scale), sequential orchestration vs parallel (data dependencies; note where parallelism would fit), synchronous code vs async.
10. **Assumptions**: mock CRM schema, single currency per client, thresholds chosen for demo, advisor is the human in the loop, not production financial advice.
11. **How to run**: setup (venv, `pip install -r requirements.txt`, optional `.env` with Groq key), all CLI examples, how to run tests.
12. **Sample input/output**: link to files in `samples/`, paste a trimmed example of the console output and a report excerpt.
13. **What I'd do next with more time**: async/parallel agents, real CRM adapter, vector memory, ML anomaly model (Isolation Forest) behind the same tool interface, API/UI layer, auth and PII handling.

## Finish checklist (do all of these yourself)

1. Create the venv, install requirements, run `pytest -q` until everything passes.
2. Run every CLI example above with `--auto-approve` (and one with `--decisions`) and commit the real generated outputs to `samples/output/`, plus one example JSONL log.
3. Run once with no `GROQ_API_KEY` to prove the fallback works. If a `GROQ_API_KEY` is present in my environment, also run once with it and note in the README which sample used the LLM.
4. Make sure the README commands are copy-paste correct on Windows (PowerShell) and macOS/Linux.
5. `git init`, make clean meaningful commits (not one giant commit), branch `main`.
6. If the GitHub CLI (`gh`) is installed and logged in, create the **public** repo `wealth-advisor-agents` and push. If not, print the exact commands I need to run to create it on github.com and push.
7. At the end, print: the repo URL (or push instructions), test results summary, and the list of sample outputs.

Never commit `.env` or any API key.
