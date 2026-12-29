"""The daily limit, and several programs working at once."""

import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from agent import watch as watch_module
from agent.alerts import active_problems
from agent.config import ROOT
from agent.devops import investigate
from agent.incidents import IN_PROGRESS, Incidents
from agent.locks import hold
from agent.watch import can_spend, next_step, watch

from .conftest import alert, rule


@pytest.fixture
def incident(incidents):
    [problem] = active_problems(rule(alert()))
    return incidents.open(problem, f"00-{'a' * 32}-{'b' * 16}-01")


def never(**_):
    pytest.fail("Claude was called")


def test_costs_of_the_last_day_are_added_up(incidents, incident):
    incidents.add_cost(incident, 2)
    incidents.finish(incident, "reported", 1.5, None)
    old = (datetime.now(UTC) - timedelta(hours=25)).isoformat(timespec="seconds")
    incidents._run(lambda db: db.execute("INSERT INTO costs VALUES (?, 1, 100)", (old,)))
    assert incidents.spent_in_a_day() == 3.5
    assert incidents.get(incident)["spent_usd"] == 3.5


def test_new_work_waits_when_the_daily_limit_is_nearly_used(settings, incidents, incident, monkeypatch):
    monkeypatch.setattr(watch_module.devops, "investigate", lambda *_: pytest.fail("started"))
    settings = replace(settings, max_usd_per_day=10)
    incidents.add_cost(999, 9.5)  # Another incident's cost.
    assert not can_spend(settings, incidents) and next_step(settings, incidents, None) is False
    assert incidents.get(incident)["status"] == "open"  # It isn't lost.


def test_small_limits_still_allow_work(settings, incidents):
    assert can_spend(replace(settings, max_usd_per_day=0.5), incidents)
    assert can_spend(replace(settings, max_usd_per_incident=0.1), incidents)


def test_a_command_respects_the_daily_limit(settings, incidents, incident, tracer, capsys):
    incidents.add_cost(999, 20)
    assert investigate(settings, incidents, tracer, incident, ask=never) is False
    assert incidents.get(incident)["status"] == "open" and "daily limit" in capsys.readouterr().out


def test_a_run_gets_only_what_is_left_of_the_day(settings, incidents, incident, tracer, monkeypatch):
    given = []

    async def ask(prompt, options):
        given.append(options.max_budget_usd)
        return
        yield

    monkeypatch.setenv("ANTHROPIC_API_KEY", "example-claude-key")
    incidents.add_cost(999, 18)
    investigate(settings, incidents, tracer, incident, ask=ask)
    assert given == [2]


@pytest.mark.parametrize("status", IN_PROGRESS)
def test_work_in_progress_cannot_be_closed(incidents, incident, status):
    incidents.set_status(incident, status)
    assert incidents.close(incident) is False and incidents.get(incident)["status"] == status


def test_a_crash_only_ends_this_programs_own_work(settings, incidents, incident):
    Incidents(settings.data_dir).claim(incident, "fixing", ("open",))
    assert incidents.release_unfinished(only_mine=True) == []
    assert incidents.get(incident)["status"] == "fixing"


HOLD = "import sys, pathlib; from agent.locks import hold; f = hold(pathlib.Path(sys.argv[1]), sys.argv[2] == 'shared'); print(bool(f), flush=True); sys.stdin.read()"


@pytest.fixture
def other(settings):
    """Another program that holds a lock."""
    started = []

    def start(name, kind):
        program = subprocess.Popen([sys.executable, "-c", HOLD, str(settings.data_dir / name), kind],
                                   cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        started.append(program)
        assert program.stdout.readline() == "True\n"
        return program
    yield start
    for program in started:
        program.kill()
        program.wait()


@pytest.mark.parametrize("name,kind,reason", [
    ("watch.lock", "alone", "already running"), ("command.lock", "shared", "still working"),
])
def test_a_watcher_leaves_other_programs_work_alone(settings, incidents, incident, other, name, kind, reason):
    incidents.set_status(incident, "releasing")
    other(name, kind)
    with pytest.raises(SystemExit, match=reason):
        watch(settings, incidents, None)
    assert incidents.get(incident)["status"] == "releasing"


def test_a_lock_ends_with_its_program(settings, other):
    program = other("watch.lock", "alone")
    assert hold(settings.data_dir / "watch.lock") is None
    program.kill()
    program.wait()
    assert hold(settings.data_dir / "watch.lock")


def test_commands_can_run_side_by_side(settings, other):
    other("command.lock", "shared")
    assert hold(settings.data_dir / "command.lock", shared=True)
