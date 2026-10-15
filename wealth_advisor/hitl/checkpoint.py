"""Human-in-the-loop checkpoint between analysis and advice.

The orchestrator pauses here when the analysis contains high/critical anomalies or the risk score
crosses a threshold. The advisor can approve, dismiss an anomaly, override a severity or the
client's risk tolerance, or abort. Three interchangeable modes: interactive CLI, auto-approve
(CI/tests/demos) and a decisions file (non-interactive overrides).
"""
from __future__ import annotations

import json
import textwrap
from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ValidationError

from ..models import SEVERITY_RANK, HumanDecision, HumanReview, ReviewRequest


class CheckpointError(Exception):
    """The review could not be collected (missing/invalid decisions file, wrong client, ...)."""


class HumanCheckpoint(ABC):
    mode: str

    @abstractmethod
    def review(self, request: ReviewRequest) -> HumanReview: ...


class AutoApprove(HumanCheckpoint):
    mode = "auto"

    def review(self, request: ReviewRequest) -> HumanReview:
        decisions = [HumanDecision(action="approve", note="auto-approved (non-interactive run)")]
        return HumanReview.completed(request, mode=self.mode, reviewer="auto-approve", decisions=decisions)


class _DecisionFile(BaseModel):
    client_id: str | None = None
    reviewer: str = "unknown reviewer"
    decisions: list[HumanDecision] = []


class FileDecision(HumanCheckpoint):
    """Reads decisions from JSON: {"client_id": "C002", "reviewer": "...", "decisions": [...]}."""

    mode = "file"

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def review(self, request: ReviewRequest) -> HumanReview:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            parsed = _DecisionFile.model_validate(raw)
        except FileNotFoundError:
            raise CheckpointError(f"decisions file not found: {self.path}") from None
        except (OSError, json.JSONDecodeError) as exc:
            raise CheckpointError(f"cannot read decisions file {self.path}: {exc}") from None
        except ValidationError as exc:
            problems = "; ".join(e["msg"] for e in exc.errors()[:3])
            raise CheckpointError(f"invalid decisions file {self.path}: {problems}") from None
        if parsed.client_id and parsed.client_id != request.client_id:
            raise CheckpointError(
                f"decisions file is for client {parsed.client_id}, not {request.client_id}; refusing to apply it"
            )
        decisions = parsed.decisions or [HumanDecision(action="approve")]
        return HumanReview.completed(request, mode=self.mode, reviewer=parsed.reviewer, decisions=decisions)


HELP = """Commands:
  a                         approve and continue
  d <n> [note]              dismiss anomaly n as a false positive
  s <n> <severity> [note]   override severity of anomaly n (low|medium|high|critical)
  r <tolerance> [note]      override the client's risk tolerance (conservative|moderate|aggressive)
  x [note]                  abort the run
  ?                         show this help"""


def render_request(request: ReviewRequest) -> str:
    lines = [
        "",
        "=" * 78,
        f"HUMAN REVIEW REQUIRED - {request.client_name} ({request.client_id})",
        f"Risk score {request.risk_score}/100 (review threshold {request.risk_threshold}) | "
        f"risk tolerance: {request.risk_tolerance}",
        f"Why: {'; '.join(request.trigger_reasons)}",
        "-" * 78,
    ]
    for n, a in enumerate(request.anomalies, 1):
        tag = " (recurring)" if a.status == "recurring" else ""
        lines.append(f"{n:>2}. {a.severity.upper():<8} {a.type}{tag}")
        lines.append(textwrap.indent(textwrap.fill(a.explanation, 72), "      "))
    lines.append("=" * 78)
    return "\n".join(lines)


class CLIApproval(HumanCheckpoint):
    """Interactive review in the terminal. input/output are injectable for tests."""

    mode = "cli"

    def __init__(self, input_fn: Callable[[str], str] = input, output_fn: Callable[[str], None] = print) -> None:
        self._input = input_fn
        self._print = output_fn

    def review(self, request: ReviewRequest) -> HumanReview:
        self._print(render_request(request))
        self._print(HELP)
        decisions: list[HumanDecision] = []
        reviewer = "advisor"
        try:
            reviewer = self._input("Reviewer name [advisor]: ").strip() or "advisor"
            while True:
                line = self._input("review> ").strip()
                if not line:
                    continue
                cmd, _, rest = line.partition(" ")
                cmd = cmd.lower()
                if cmd == "?":
                    self._print(HELP)
                elif cmd == "a":
                    decisions.append(HumanDecision(action="approve"))
                    break
                elif cmd == "x":
                    decisions.append(HumanDecision(action="abort", note=rest.strip() or None))
                    break
                else:
                    try:
                        decision = self._parse(cmd, rest, request)
                    except ValueError as exc:
                        self._print(f"  ! {exc}")
                        continue
                    decisions.append(decision)
                    self._print(f"  recorded: {decision.action} {decision.anomaly_id or decision.value or ''}")
        except EOFError:
            # Input closed without a decision: stopping is safer than approving unreviewed risk.
            decisions.append(HumanDecision(action="abort", note="review input closed before a decision was made"))
        return HumanReview.completed(request, mode=self.mode, reviewer=reviewer, decisions=decisions)

    @staticmethod
    def _parse(cmd: str, rest: str, request: ReviewRequest) -> HumanDecision:
        def pick(number: str) -> str:
            if not number.isdigit() or not 1 <= int(number) <= len(request.anomalies):
                raise ValueError(f"anomaly number must be between 1 and {len(request.anomalies)}")
            return request.anomalies[int(number) - 1].id

        args = rest.split(maxsplit=2 if cmd == "s" else 1)
        if cmd == "d" and args:
            return HumanDecision(action="dismiss", anomaly_id=pick(args[0]), note=args[1] if len(args) > 1 else None)
        if cmd == "s" and len(args) >= 2:
            if args[1].lower() not in SEVERITY_RANK:
                raise ValueError("severity must be low, medium, high or critical")
            return HumanDecision(action="override_severity", anomaly_id=pick(args[0]), value=args[1].lower(),
                                 note=args[2] if len(args) > 2 else None)
        if cmd == "r" and args:
            if args[0].lower() not in ("conservative", "moderate", "aggressive"):
                raise ValueError("risk tolerance must be conservative, moderate or aggressive")
            return HumanDecision(action="override_risk_tolerance", value=args[0].lower(),
                                 note=args[1] if len(args) > 1 else None)
        raise ValueError(f"cannot parse '{cmd} {rest}'. Type ? for help")
