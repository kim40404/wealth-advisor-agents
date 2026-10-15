"""CLI entry point.

    python main.py --client C002                  # interactive checkpoint when run in a terminal
    python main.py --client C002 --auto-approve
    python main.py --client C002 --decisions samples/input/decisions_C002.json
    python main.py --all --auto-approve
    python main.py --client C001 --auto-approve --simulate-failures crm_failure_rate=0.7
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

from wealth_advisor.bootstrap import available_clients, build_orchestrator
from wealth_advisor.config import Settings
from wealth_advisor.hitl.checkpoint import AutoApprove, CLIApproval, FileDecision, HumanCheckpoint
from wealth_advisor.logging_setup import setup_logging
from wealth_advisor.reporting import console_summary, write_report


def _client_id(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", value):
        raise argparse.ArgumentTypeError("client id may only contain letters, digits, '-' and '_'")
    return value


def parse_simulation(options: list[str]) -> dict[str, Any]:
    """'crm_failure_rate=0.7', 'crm_timeout', 'crm_missing', 'crm_latency_ms=300', 'seed=7' -> Settings overrides."""
    overrides: dict[str, Any] = {}
    for part in (p.strip() for option in options for p in option.split(",")):
        if not part:
            continue
        key, _, value = part.partition("=")
        try:
            if key == "crm_failure_rate":
                overrides[key] = float(value)
                if not 0 <= overrides[key] <= 1:
                    raise ValueError
            elif key in ("crm_timeout", "crm_missing"):
                overrides[key] = value.lower() not in ("0", "false", "no") if value else True
            elif key == "crm_latency_ms":
                overrides[key] = int(value)
            elif key == "seed":
                overrides["crm_seed"] = int(value)
            else:
                raise KeyError(key)
        except KeyError:
            raise ValueError(f"unknown simulation option '{key}' "
                             "(use crm_failure_rate, crm_timeout, crm_missing, crm_latency_ms, seed)") from None
        except ValueError:
            raise ValueError(f"invalid value for {key}: {value!r}") from None
    return overrides


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Wealth Advisor Assistant: multi-agent advisory analysis.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--client", type=_client_id, help="client id, e.g. C002")
    target.add_argument("--all", action="store_true", help="run every client in data/clients")
    review = parser.add_mutually_exclusive_group()
    review.add_argument("--auto-approve", action="store_true", help="approve the human checkpoint automatically")
    review.add_argument("--decisions", type=Path, metavar="FILE", help="apply advisor decisions from a JSON file")
    parser.add_argument("--simulate-failures", nargs="+", default=[], metavar="OPTION",
                        help="crm_failure_rate=0.7 | crm_timeout | crm_missing | crm_latency_ms=300 | seed=7")
    parser.add_argument("--no-llm", action="store_true", help="ignore GROQ_API_KEY and use the rule-based narrative")
    parser.add_argument("--output-dir", type=Path, help="where reports are written (default: samples/output)")
    parser.add_argument("--memory-dir", type=Path, help="long-term memory directory (default: data/memory)")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], help="console log level")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        overrides = parse_simulation(args.simulate_failures)
    except ValueError as exc:
        parser.error(str(exc))
    if args.no_llm:
        overrides["groq_api_key"] = None
    if args.output_dir:
        overrides["output_dir"] = args.output_dir
    if args.memory_dir:
        overrides["memory_dir"] = args.memory_dir
    if args.log_level:
        overrides["log_level"] = args.log_level
    settings = Settings.from_env(**overrides)
    setup_logging(settings.log_level)

    checkpoint: HumanCheckpoint
    if args.decisions:
        checkpoint = FileDecision(args.decisions)
    elif args.auto_approve:
        checkpoint = AutoApprove()
    elif sys.stdin.isatty():
        checkpoint = CLIApproval()
    else:
        parser.error("stdin is not a terminal: pass --auto-approve or --decisions FILE for non-interactive runs")

    client_ids = available_clients(settings) if args.all else [args.client]
    if not client_ids:
        print(f"No client files found in {settings.clients_dir}", file=sys.stderr)
        return 1

    exit_code = 0
    for client_id in client_ids:
        report = build_orchestrator(settings, checkpoint).process(client_id)
        paths = write_report(report, settings.output_dir)
        print(console_summary(report, paths), flush=True)
        if report.status == "failed":
            exit_code = 1
    return exit_code


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")  # never crash on a console that cannot print a character
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
