"""Checks Grafana for active alerts, and opens one incident per problem."""

import threading
import time
from dataclasses import asdict

from . import coding, deeper, devops, grafana, pulls, release
from .alerts import active_problems
from .config import Settings
from .grafana import GrafanaError
from .incidents import Incidents
from .locks import hold
from .notify import say
from .privacy import redact
from .tracing import record_tool, traceparent


def check(settings: Settings, incidents: Incidents, tracer, read=grafana.read_rule) -> list[int]:
    """Do one check. Return the IDs of the incidents it opened."""
    start = time.time_ns()
    problems = active_problems(read(settings))
    end = time.time_ns()
    release.follow_up(incidents, {problem.key for problem in problems})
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


def can_spend(settings: Settings, incidents: Incidents) -> bool:
    """New work waits while the daily limit leaves too little to finish it."""
    needed = min(1, settings.max_usd_per_incident, settings.max_usd_per_day)
    return settings.max_usd_per_day - incidents.spent_in_a_day() >= needed


def next_step(settings: Settings, incidents: Incidents, tracer) -> bool:
    """Do the next waiting piece of work. Return False if there is none."""
    if not can_spend(settings, incidents):
        return False
    if waiting := incidents.with_status("open"):
        if not pulls.already_open(settings, incidents, waiting[0]):
            devops.investigate(settings, incidents, tracer, waiting[0])
    elif waiting := incidents.with_status("ready_for_fix"):
        if coding.fix(settings, incidents, tracer, waiting[0]):
            pulls.open_pull(settings, incidents, tracer, waiting[0])
    elif waiting := incidents.with_status("unclear"):
        deeper.look(settings, incidents, tracer, waiting[0])
    else:
        return False
    return True


def work(settings: Settings, incidents: Incidents, tracer) -> None:
    """Handle incidents one at a time, forever."""
    reviews = release.Reviews(settings.poll_seconds)
    paused = False
    while True:
        try:
            reviews.run_if_due(settings, incidents, tracer)
            waiting = [i for status in ("open", "ready_for_fix", "unclear") for i in incidents.with_status(status)]
            if waiting and not can_spend(settings, incidents):
                if not paused:
                    say(f"Paused: about ${incidents.spent_in_a_day():.2f} of the ${settings.max_usd_per_day:g} "
                        f"daily limit is used. Waiting incidents: {', '.join(map(str, waiting))}. "
                        "Work continues when 24 hours have passed. Releases aren't affected.")
                paused = True
            elif paused:
                say("The daily limit has room again.")
                paused = False
            busy = next_step(settings, incidents, tracer)
        except Exception as error:  # One bad incident must not end the watch.
            say(f"A step failed unexpectedly: {type(error).__name__}: {redact(str(error))[:300]}")
            for incident_id in incidents.release_unfinished(only_mine=True):
                say(f"Incident {incident_id} needs you.")
            busy = False
        if not busy:
            time.sleep(1)


def watch(settings: Settings, incidents: Incidents, tracer) -> None:
    lock = hold(settings.data_dir / "watch.lock")
    if not lock:
        raise SystemExit("Another watcher is already running. Stop that one first.")
    commands = hold(settings.data_dir / "command.lock")
    if not commands:
        raise SystemExit("Another command is still working on an incident. Start the watcher when it is done.")
    for incident_id in incidents.release_unfinished():
        say(f"Incident {incident_id} was interrupted. If it was being released, check production first. "
            f"To try again: python -m agent investigate {incident_id}")
    commands.close()
    say("Real pull requests are ON." if settings.create_prs else "Pull requests are only printed.")
    say("Approved pull requests are merged and released." if settings.release_approved
        else "Approved pull requests are not merged.")
    say(f"Checking Grafana every {settings.poll_seconds} seconds. Press Ctrl+C to stop.")
    # Fixing takes longer than an alert stays active, so it runs beside the checks.
    threading.Thread(target=work, args=(settings, incidents, tracer), daemon=True).start()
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
