"""Composition root: the only module that knows concrete tool, agent, memory and provider classes.
Shared by the CLI and the tests."""
from __future__ import annotations

from .agents.advisor import AdvisorAgent
from .agents.analyzer import AnalyzerAgent
from .agents.data_fetcher import DataFetcherAgent
from .agents.orchestrator import OrchestratorAgent
from .config import Settings
from .hitl.checkpoint import HumanCheckpoint
from .memory.long_term import JSONFileMemory, LongTermMemory
from .tools.anomaly import AnomalyDetectionTool
from .tools.client_data import ClientDataTool
from .tools.crm import CRMClient, CRMTool, MockCRMClient
from .tools.llm import GroqProvider, LLMProvider, LLMTool
from .tools.market import MarketDataTool, StaticMarketDataProvider
from .tools.registry import ToolRegistry


def build_registry(
    settings: Settings, *, crm_client: CRMClient | None = None, llm_provider: LLMProvider | None = None
) -> ToolRegistry:
    registry = ToolRegistry(
        max_attempts=settings.tool_max_attempts,
        base_delay_s=settings.tool_retry_base_delay_s,
        breaker_threshold=settings.circuit_breaker_threshold,
    )
    crm_client = crm_client or MockCRMClient(
        settings.crm_records_path,
        failure_rate=settings.crm_failure_rate,
        simulate_timeout=settings.crm_timeout,
        simulate_missing=settings.crm_missing,
        latency_ms=settings.crm_latency_ms,
        hang_s=settings.crm_timeout_s + 1.0,
        seed=settings.crm_seed,
    )
    if llm_provider is None and settings.groq_api_key:
        llm_provider = GroqProvider(settings.groq_api_key, settings.groq_model)
    registry.register(ClientDataTool(settings.clients_dir))
    registry.register(CRMTool(crm_client, timeout_s=settings.crm_timeout_s))
    registry.register(MarketDataTool(StaticMarketDataProvider(settings.benchmarks_path)))
    registry.register(AnomalyDetectionTool(settings.thresholds))
    registry.register(LLMTool(primary=llm_provider))
    return registry


def build_orchestrator(
    settings: Settings,
    checkpoint: HumanCheckpoint,
    *,
    registry: ToolRegistry | None = None,
    memory: LongTermMemory | None = None,
    crm_client: CRMClient | None = None,
    llm_provider: LLMProvider | None = None,
) -> OrchestratorAgent:
    registry = registry or build_registry(settings, crm_client=crm_client, llm_provider=llm_provider)
    agents = {agent.name: agent for agent in (DataFetcherAgent(registry), AnalyzerAgent(registry), AdvisorAgent(registry))}
    return OrchestratorAgent(
        registry,
        agents=agents,
        memory=memory or JSONFileMemory(settings.memory_dir),
        checkpoint=checkpoint,
        log_dir=settings.log_dir,
        review_risk_threshold=settings.review_risk_threshold,
    )


def available_clients(settings: Settings) -> list[str]:
    return ClientDataTool(settings.clients_dir).list_client_ids()
