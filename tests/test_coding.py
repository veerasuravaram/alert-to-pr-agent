import json
from dataclasses import replace

import pytest

from agent.alerts import active_problems
from agent.coding import fix, options_for, refusal
from agent.workspace import Check, Workspace, WorkspaceError

from .conftest import alert, rule
from .test_devops import REPORT, fake_claude, result

ANSWER = {
    "fixed": True, "reason_not_fixed": None, "title": "Handle a missing unit", "cause": "The unit was required.",
    "changes": ["Uses a default unit"], "risks": ["The default may be wrong"],
}
GOOD = Check(files=["server/items.py"], commit="abc1234", before="1 failed in 1s", after="96 passed in 2s")
BAD = Check(problems=["Some tests fail with the fix in place."], after="1 failed, 95 passed")


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "example-claude-key")


@pytest.fixture
def incident(incidents):
    [problem] = active_problems(rule(alert()))
    incident_id = incidents.open(problem, f"00-{'a' * 32}-{'b' * 16}-01")
    incidents.finish(incident_id, "ready_for_fix", 0.5, REPORT)
    return incident_id


@pytest.fixture
def run(settings, incidents, tracer, incident):
    def go(ask, checks=(GOOD,), settings=settings, broken=None, **options):
        checks = list(checks)

        class FakeWorkspace(Workspace):
            def prepare(self):
                if broken:
                    raise WorkspaceError(broken)

            def check(self, *_):
                return checks.pop(0)

        fix(settings, incidents, tracer, incident, ask=ask, make_workspace=FakeWorkspace, **options)
        return incidents.all()[0]
    return go


def answer(**changes):
    return result(structured_output={**ANSWER, **changes})


def test_a_good_fix_is_ready_for_review(run, capsys):
    row = run(fake_claude(answer()))
    saved = json.loads(row["fix"])
    assert row["status"] == "fix_ready" and row["spent_usd"] == 0.75
    assert saved["commit"] == "abc1234" and saved["attempts"] == 1
    shown = capsys.readouterr().out
    assert "Handle a missing unit" in shown and "Nothing was pushed" in shown and "96 passed" in shown


def test_a_refused_fix_is_tried_again_with_the_reason(run):
    ask = fake_claude(answer())
    assert run(ask, [BAD, GOOD])["status"] == "fix_ready"
    assert "Some tests fail" in ask.calls[1][0] and "1 failed, 95 passed" in ask.calls[1][0]


def test_it_stops_after_three_failed_fixes(run, capsys):
    ask = fake_claude(answer())
    row = run(ask, [BAD] * 9)
    assert row["status"] == "failed" and row["fix"] is None and len(ask.calls) == 3
    assert "3 fixes failed" in capsys.readouterr().out


def test_the_number_of_fixes_comes_from_the_setting(run, settings):
    ask = fake_claude(answer())
    run(ask, [BAD] * 9, settings=replace(settings, max_fix_attempts=1))
    assert len(ask.calls) == 1


def test_the_report_and_every_fix_share_one_budget(run, settings, capsys):
    ask = fake_claude(answer())  # Each run costs $0.25, and the report cost $0.50.
    row = run(ask, [BAD] * 9, settings=replace(settings, max_usd_per_incident=0.9))
    assert [round(options.max_budget_usd, 2) for _, options in ask.calls] == [0.4, 0.15]
    assert row["status"] == "failed" and "$0.9 limit" in capsys.readouterr().out


def test_the_agent_may_say_it_cannot_fix_it(run, capsys):
    assert run(fake_claude(answer(fixed=False, reason_not_fixed="The owner must decide")))["status"] == "failed"
    assert "The owner must decide" in capsys.readouterr().out


def test_a_workspace_that_cannot_be_made_costs_nothing(run, capsys):
    ask = fake_claude(answer())
    row = run(ask, broken="git clone failed")
    assert row["status"] == "failed" and row["spent_usd"] == 0.5 and not ask.calls


@pytest.mark.parametrize("report", [
    {**REPORT, "cause_is_clear": False}, {**REPORT, "needs_code_fix": False},
])
def test_no_clear_cause_means_no_fix_even_when_asked_again(run, incidents, incident, report):
    incidents.finish(incident, "failed", 0, report)
    ask = fake_claude(answer())
    assert run(ask, retry=True)["status"] == "failed" and not ask.calls


def test_an_unclear_incident_is_never_picked_up(run, incidents, incident):
    incidents.finish(incident, "reported", 0, {**REPORT, "cause_is_clear": False})
    ask = fake_claude(answer())
    assert run(ask)["status"] == "reported" and not ask.calls


def test_the_fix_joins_the_incident_trace(run, spans):
    run(fake_claude(answer()), [BAD, GOOD])
    finished = spans.get_finished_spans()
    assert {f"{s.context.trace_id:032x}" for s in finished} == {"a" * 32}
    assert [s.attributes["fix.passed"] for s in finished if s.name == "check_fix"] == [False, True]
    whole = next(s for s in finished if s.name == "fix")
    assert whole.attributes["incident.status"] == "fix_ready"
    assert whole.attributes["fix.files"] == ("server/items.py",)


def test_the_agent_has_file_tools_and_no_shell(settings, tmp_path):
    options = options_for(settings, Workspace(tmp_path, "x", 1), 5)
    assert options.tools == ["Read", "Edit", "Write", "Glob", "Grep"]
    assert options.allowed_tools == [*options.tools, "mcp__app__run_tests"]
    assert options.permission_mode == "dontAsk" and options.setting_sources == []
    assert options.hooks["PreToolUse"][0].on_failure == "block"


@pytest.mark.parametrize("name,given,allowed", [
    ("Read", {"file_path": "server/items.py"}, True),
    ("Glob", {"pattern": "server/**/*.py"}, True),
    ("Grep", {"pattern": "x"}, True),
    ("mcp__app__run_tests", {"file": ""}, True),
    ("Read", {"file_path": "/etc/hosts"}, False),
    ("Read", {"file_path": "../../../.env"}, False),
    ("Read", {"file_path": "link/hosts"}, False),
    ("Edit", {"file_path": ".git/config"}, False),
    ("Write", {"file_path": ".venv/lib/x.py"}, False),
    ("Glob", {"pattern": "/Users/**"}, False),
    ("Glob", {"pattern": "*", "path": "/"}, False),
    ("Grep", {"pattern": "KEY", "path": ".."}, False),
])
def test_file_tools_stay_in_the_app_folder(tmp_path, name, given, allowed):
    repo = tmp_path.resolve() / "repo"
    repo.mkdir()
    (repo / "link").symlink_to("/etc")
    assert (refusal(repo, name, given) is None) is allowed
