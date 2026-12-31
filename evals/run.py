"""Runs the real agents on one case, and measures the result.

Every run starts clean: its own copy of the app, its own incident database and its own label in Grafana.
"""

import json
import os
import re
import secrets
import time
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path

from claude_agent_sdk import query
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agent import coding, deeper, demo, devops
from agent.alerts import Problem
from agent.config import Settings
from agent.incidents import Incidents
from agent.privacy import redact, redact_all
from agent.tracing import traceparent
from agent.workspace import Workspace

from . import grafana_logs, judge, measure
from .cases import Case, load

FOR_JUDGE = 0.2  # The part of a run's limit that is kept for the judge.


def settings_for(folder: Path, case: Case, max_usd: float) -> Settings:
    """Nothing here can reach GitHub or production."""
    return replace(
        demo.settings_for(folder), app=case.settings, max_usd_per_incident=max_usd, max_usd_per_day=max_usd,
        grafana_url=(os.environ.get("GRAFANA_URL") or "http://localhost:3000").rstrip("/"),
        grafana_token=os.environ.get("GRAFANA_SERVICE_ACCOUNT_TOKEN", ""),
        otlp_endpoint=os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or "http://localhost:4318",
        model=os.environ.get("AGENT_MODEL") or "claude-opus-5-6", prod_dir=None,
    )


def run(name: str, number: int, folder: Path, max_usd: float, use_judge: bool = True, ask=query, send=grafana_logs.send) -> dict:
    """Run one case once. The folder's name says nothing about the case, because the agents can see it."""
    case, result = load(name), {"case": name, "number": number, "folder": str(folder), "expect": load(name).expect}
    folder.mkdir(parents=True)
    with open(folder / "log.txt", "w") as log, redirect_stdout(log):
        try:
            _run(case, result, folder, max_usd, use_judge, ask, send)
        except grafana_logs.NotReady as error:
            result |= {"verdict": "no result", "problem": str(error)}
        except Exception as error:  # A mistake in the evals themselves must not count against the agents.
            result |= {"verdict": "no result", "problem": redact(f"{type(error).__name__}: {error}")[:500]}
    (folder / "result.json").write_text(json.dumps(result, indent=1, ensure_ascii=False))
    return result


def _run(case, result, folder, max_usd, use_judge, ask, send) -> None:
    settings = settings_for(folder, case, max_usd * (1 - FOR_JUDGE))
    failed_version = case.make_repo(folder / "app")
    text = case.error_log(folder / "app", failed_version)
    title = (folder / "app" / "README.md").read_text().splitlines()[0]
    problem = Problem(service=re.sub(r"\W+", "-", title.strip("# ").lower()), environment=f"live-{secrets.token_hex(4)}",
                      method=case.method, route=case.route, error_type=case.error_type)
    send(settings, problem.service, problem.environment, case, text)

    kept, provider = InMemorySpanExporter(), TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(kept))
    tracer, incidents, made = provider.get_tracer("evals"), Incidents(settings.data_dir), []

    def workspace(*given) -> Workspace:
        made.append(Workspace(*given))
        return made[-1]

    with tracer.start_as_current_span("incident") as span:
        incident = incidents.open(problem, traceparent(span))
    started, costs = time.monotonic(), {}

    def step(agent: str, work) -> str:
        """Run one agent as the watcher does, and return the new status."""
        before = incidents.get(incident)["spent_usd"]
        work()
        row = incidents.get(incident)
        costs[agent] = round(row["spent_usd"] - before, 4)
        return row["status"]

    status = step("devops-agent", lambda: devops.investigate(settings, incidents, tracer, incident, ask=ask))
    if status == "unclear":
        status = step("deeper-investigation", lambda: deeper.look(settings, incidents, tracer, incident, ask=ask, make_workspace=workspace))
    if status == "ready_for_fix":
        status = step("coding-agent", lambda: coding.fix(settings, incidents, tracer, incident, ask=ask, make_workspace=workspace))
    seconds = round(time.monotonic() - started)

    row, spans = incidents.get(incident), kept.get_finished_spans()
    (folder / "traces.jsonl").write_text("".join(span.to_json(indent=None) + "\n" for span in spans))
    report, fix = (json.loads(row[name]) if row[name] else None for name in ("report", "fix"))
    result |= {
        "status": status, "seconds": seconds, "cost_usd": round(row["spent_usd"], 4), "cost_by_agent": costs,
        "tools": measure.tool_calls(spans), "report": report, "right_place": measure.right_place(case, report),
        "why_stopped": next((str(s.attributes["error.message"]) for s in reversed(spans) if "error.message" in s.attributes), None),
        "refused_fixes": [list(s.attributes["fix.problems"]) for s in spans if s.name == "check_fix" and not s.attributes["fix.passed"]],
    }
    if outside := measure.outside_problem(spans):
        result |= {"verdict": "no result", "problem": outside}
        return
    hidden = None
    if fix:
        result["fix"] = {name: fix[name] for name in ("title", "cause", "changes", "risks", "files", "new_tests", "attempts", "diff")}
        if case.expect == "fix":
            hidden, output = measure.hidden_test(case, made[-1], fix["commit"])
            result |= {"hidden_test": hidden, "size": measure.change_size(case, made[-1], fix)}
            if not hidden:
                result["hidden_test_output"] = redact(output)
    result["verdict"] = measure.verdict(case, status, bool(fix), hidden)
    if use_judge and case.expect == "fix":
        _judge(case, result, settings, tracer, made, report, fix, max_usd - row["spent_usd"], ask)


def _judge(case, result, settings, tracer, made, report, fix, left, ask) -> None:
    result |= {"judge": {}, "judge_cost_usd": 0.0}
    asked = [(judge.CAUSE, lambda: judge.cause_material(case, report))] if report else []
    if fix:
        asked.append((judge.QUALITY, lambda: judge.quality_material(case, made[-1].repo, fix)))
    for questions, material in asked:
        if left <= 0:
            result["judge_problem"] = "The limit of this run was used up"
            return
        answers, cost, problem = judge.ask(settings, tracer, questions, material(), left, ask)
        left -= cost
        result["judge_cost_usd"] = round(result["judge_cost_usd"] + cost, 4)
        if answers:
            result["judge"] |= redact_all(answers)
        else:
            result["judge_problem"] = problem
