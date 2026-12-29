"""Checks Grafana for active alerts, and opens one incident per problem."""

import time
from dataclasses import asdict
from datetime import datetime

from . import grafana
from .alerts import active_problems
from .config import Settings
from .grafana import GrafanaError
from .incidents import Incidents
from .tracing import record_tool, traceparent


def check(settings: Settings, incidents: Incidents, tracer, read=grafana.read_rule) -> list[int]:
    """Do one check. Return the IDs of the incidents it opened."""
    start = time.time_ns()
    problems = active_problems(read(settings))
    end = time.time_ns()
    opened = []
    for problem in problems:
        if incidents.seen_again(problem):
            continue
        with tracer.start_as_current_span("incident", start_time=start) as span:
            incident_id = incidents.open(problem, traceparent(span))
            if incident_id is None:
                continue
            span.set_attributes({"incident.id": incident_id, "incident.title": str(problem)})
            record_tool(
                tracer, grafana.RULE_TOOL, grafana.rule_arguments(settings),
                asdict(problem), start, end,
            )
        opened.append(incident_id)
        trace_id = f"{span.get_span_context().trace_id:032x}"
        say(f"Incident {incident_id} opened: {problem}. Trace {trace_id}")
    return opened


def watch(settings: Settings, incidents: Incidents, tracer) -> None:
    say(f"Checking Grafana every {settings.poll_seconds} seconds. Press Ctrl+C to stop.")
    problem_reading = None
    while True:
        started = time.monotonic()
        try:
            check(settings, incidents, tracer)
            if problem_reading:
                say("Grafana can be read again.")
            problem_reading = None
        except GrafanaError as error:
            if str(error) != problem_reading:  # Say it once, not every minute.
                say(f"Can't check for alerts, will keep trying: {error}")
            problem_reading = str(error)
        time.sleep(max(0, settings.poll_seconds - (time.monotonic() - started)))


def say(message: str) -> None:
    print(f"{datetime.now():%H:%M:%S}  {message}", flush=True)
