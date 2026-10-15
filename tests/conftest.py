import json
from dataclasses import replace

import pytest

from wealth_advisor.bootstrap import build_orchestrator
from wealth_advisor.config import Settings
from wealth_advisor.hitl.checkpoint import AutoApprove


@pytest.fixture
def settings(tmp_path):
    """Real sample data, but memory/logs/output in a temp dir, no LLM and no retry sleeps."""
    return Settings(
        memory_dir=tmp_path / "memory",
        log_dir=tmp_path / "logs",
        output_dir=tmp_path / "out",
        groq_api_key=None,
        tool_retry_base_delay_s=0.0,
    )


@pytest.fixture
def run(settings):
    """run("C002", checkpoint=None, registry=None, **settings_overrides) -> AdvisoryReport"""

    def _run(client_id, checkpoint=None, registry=None, **overrides):
        s = replace(settings, **overrides)
        return build_orchestrator(s, checkpoint or AutoApprove(), registry=registry).process(client_id)

    return _run


@pytest.fixture
def client_file(tmp_path):
    """Write a client file into a temp clients dir and return that dir (for clients_dir=...)."""
    directory = tmp_path / "clients"
    directory.mkdir()

    def _write(client_id, payload=None, raw=None):
        text = raw if raw is not None else json.dumps(payload)
        (directory / f"{client_id}.json").write_text(text, encoding="utf-8")
        return directory

    return _write


@pytest.fixture
def decisions_file(tmp_path):
    def _write(decisions, client_id="C002", reviewer="J. Patel"):
        path = tmp_path / "decisions.json"
        path.write_text(json.dumps({"client_id": client_id, "reviewer": reviewer, "decisions": decisions}),
                        encoding="utf-8")
        return path

    return _write
