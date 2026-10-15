"""LLMTool: optional LLM wording for the advisory narrative, with a deterministic fallback.

The LLM never produces numbers or findings; it only rewrites facts the analyzer computed.
Every response is schema-validated and checked for numbers that are not in the facts. Any failure
(no key, HTTP error, timeout, invalid JSON, ungrounded numbers) falls back to RuleBasedProvider.
"""
from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from typing import Any

import requests

from ..logging_setup import get_logger, log_event
from ..models import AdvisoryNarrative
from .base import DataValidationError, Tool, ToolError, ToolTimeoutError, TransientToolError

_log = get_logger("tools.llm")


class LLMProvider(ABC):
    name: str

    @abstractmethod
    def generate(self, facts: dict[str, Any]) -> str:
        """Return a JSON string matching AdvisoryNarrative, written only from `facts`."""


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


class RuleBasedProvider(LLMProvider):
    """Template narrative. Always available, deterministic, uses only numbers from the facts."""

    name = "rule_based"

    def generate(self, facts: dict[str, Any]) -> str:
        client, counts = facts["client"], facts["anomaly_counts"]
        noun = "anomaly" if counts["active"] == 1 else "anomalies"
        parts = [
            f"{client['name']} ({client['risk_tolerance']} risk profile) has a risk score of "
            f"{facts['risk_score']}/{facts['risk_score_scale']} with {counts['active']} active {noun}"
            + (f", {counts['high_or_critical']} of them high or critical." if counts["active"] else ".")
        ]
        if facts["anomalies"]:
            parts.append(f"Most significant: {_sentence(facts['anomalies'][0]['explanation'])}")
        else:
            parts.append("No unusual transactions, spending trends or portfolio risks were detected.")
        parts += [_sentence(line) for line in facts["changes_since_last_review"]]
        if facts["recommendations"]:
            parts.append(f"First priority: {_sentence(facts['recommendations'][0]['action'])}")
        return json.dumps({
            "summary": " ".join(parts),
            "recommendations": [
                {"id": r["id"], "action": r["action"], "rationale": r["rationale"]} for r in facts["recommendations"]
            ],
        })


SYSTEM_PROMPT = """You are an assistant to a licensed wealth advisor. Rewrite the FACTS you are given
into clear, professional wording for the advisor (not the client).
Rules:
- Use ONLY the facts provided. Do not add products, anomalies, causes or advice that are not in the facts.
- Copy every number exactly as it appears in the facts. Never compute, round or invent numbers.
- Keep every recommendation id exactly once; do not change their meaning or priority.
- Respond with a single JSON object and nothing else, matching this schema:
{"summary": "3-5 sentences summarising risk score, key anomalies, changes since last review and the top priority",
 "recommendations": [{"id": "R1", "action": "one imperative sentence", "rationale": "1-2 sentences"}]}"""


class GroqProvider(LLMProvider):
    """Groq's OpenAI-compatible chat completions endpoint over plain HTTP (no SDK needed)."""

    URL = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(self, api_key: str, model: str, timeout_s: float = 30.0) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout_s = timeout_s
        self.name = f"groq:{model}"

    def generate(self, facts: dict[str, Any]) -> str:
        payload = {
            "model": self._model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "FACTS:\n" + json.dumps(facts, indent=2, default=str)},
            ],
        }
        try:
            resp = requests.post(self.URL, json=payload, timeout=self._timeout_s,
                                 headers={"Authorization": f"Bearer {self._api_key}"})
        except requests.Timeout:
            raise ToolTimeoutError(f"Groq did not answer within {self._timeout_s:g}s") from None
        except requests.RequestException as exc:
            raise TransientToolError(f"Groq request failed: {type(exc).__name__}") from None
        if resp.status_code == 429 or resp.status_code >= 500:
            raise TransientToolError(f"Groq returned HTTP {resp.status_code}")
        if not resp.ok:
            raise ToolError(f"Groq returned HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            return resp.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise DataValidationError("unexpected Groq response shape") from None


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> list[float]:
    return [float(n.replace(",", "")) for n in _NUMBER.findall(text) if n.replace(",", "")]


def ungrounded_numbers(text: str, facts: dict[str, Any]) -> list[float]:
    """Numbers in `text` that do not appear in `facts` (small counts like '3 months' are allowed)."""
    known = _numbers(json.dumps(facts, default=str))

    def grounded(n: float) -> bool:
        return (n.is_integer() and n <= 12) or any(abs(n - k) <= max(0.5, 0.01 * k) for k in known)

    return [n for n in _numbers(text) if not grounded(n)]


def _strip_code_fence(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1] if "\n" in raw else ""
        raw = raw.rsplit("```", 1)[0]
    return raw


def validate_narrative(raw: str, facts: dict[str, Any]) -> AdvisoryNarrative:
    narrative = AdvisoryNarrative.model_validate_json(_strip_code_fence(raw))
    expected = sorted(r["id"] for r in facts["recommendations"])
    if sorted(r.id for r in narrative.recommendations) != expected:
        raise DataValidationError("recommendation ids in the response do not match the facts")
    text = " ".join([narrative.summary, *(f"{r.action} {r.rationale}" for r in narrative.recommendations)])
    bad = ungrounded_numbers(text, facts)
    if bad:
        raise DataValidationError(f"response contains numbers that are not in the facts: {bad[:5]}")
    return narrative


def _short(exc: Exception) -> str:
    first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    return f"{type(exc).__name__}: {first_line[:200]}"


class LLMTool(Tool):
    name = "llm"
    description = "Write the advisory narrative and recommendation wording from deterministic facts."
    timeout_s = 45.0

    def __init__(self, primary: LLMProvider | None = None, fallback: LLMProvider | None = None) -> None:
        self._primary = primary
        self._fallback = fallback or RuleBasedProvider()

    def execute(self, *, facts: dict[str, Any]) -> dict[str, Any]:
        if self._primary is None:
            reason, level = "no LLM configured (GROQ_API_KEY not set)", logging.INFO
        else:
            try:
                narrative = validate_narrative(self._primary.generate(facts), facts)
                return {"narrative": narrative, "provider": self._primary.name, "fallback_reason": None}
            except Exception as exc:
                reason, level = f"{self._primary.name} failed: {_short(exc)}", logging.WARNING
        log_event(_log, "fallback_used", f"using the rule-based narrative: {reason}", level=level, reason=reason)
        narrative = validate_narrative(self._fallback.generate(facts), facts)
        return {"narrative": narrative, "provider": self._fallback.name, "fallback_reason": reason}
