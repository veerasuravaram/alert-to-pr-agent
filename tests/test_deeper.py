"""The deeper investigation, with a tiny real app, real git and the real sandbox."""

import asyncio
import json
import subprocess
from dataclasses import replace

import pytest
from claude_agent_sdk import AssistantMessage, ToolResultBlock, ToolUseBlock, UserMessage

from agent import watch as watch_module
from agent.alerts import active_problems
from agent.deeper import look, options_for, production_version
from agent.pulls import body_for
from agent.report import render
from agent.watch import next_step
from agent.workspace import Workspace, WorkspaceError

from .conftest import alert, rule
from .test_devops import REPORT, TRACE, result
from .test_workspace import FILES, command

# Adding a vendor after the first visit breaks the dashboard, because the names are read once.
APP = '''import logging
import traceback

names = {}
vendors = {1: "A"}


def handle(method, route, work):
    try:
        return 200, work()
    except Exception as error:
        frame = traceback.extract_tb(error.__traceback__)[-1]
        logging.getLogger("app").error("500 on %s %s trace_id=x", method, route, extra={
            "http.request.method": method, "http.route": route, "error.type": type(error).__name__,
            "exception.stacktrace": f'File "server/app.py", line {frame.lineno}, in {frame.name}\\n    x\\nKeyError',
        })
        return 500, None


def add_vendor(number, name):
    vendors[number] = name
    return 201


def dashboard():
    return handle("GET", "/api/dashboard", show)


def show():
    if not names:
        names.update(vendors)
    return [names[number] for number in vendors]
'''
LINE = APP.splitlines().index("    return [names[number] for number in vendors]") + 1
TEST = "tests/test_later_vendor.py"
GOOD = '''from server.app import add_vendor, dashboard


def test_a_vendor_added_after_the_first_visit():
    dashboard()
    add_vendor(2, "B")
    assert dashboard()[0] == 200
'''
STACK = json.dumps({"traceId": TRACE, "exception.stacktrace": f'File "server/app.py", line {LINE}, in show\n    x\nKeyError'})
UNCLEAR = {**REPORT, "cause_is_clear": False, "needs_code_fix": False, "missing_information": ["Where names is filled"]}
FOUND = {
    **REPORT, "code_file": "server/app.py", "code_line": LINE, "likely_cause": "The names are read only once.",
    "theories": [{"theory": "The names are out of date.", "result": "confirmed", "why": "The test shows it."}],
    "introduced_by": None, "reproduction_file": TEST,
}


@pytest.fixture(scope="module")
def origin(tmp_path_factory):
    folder = tmp_path_factory.mktemp("shop")
    for name, text in {
        **FILES, "server/app.py": "names = {}\n",
        "tests/test_app.py": "from server import app\n\n\ndef test_start():\n    assert app.names == {}\n",
    }.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    command("uv", "lock", "--quiet", cwd=folder)
    command("git", "init", "--quiet", "--initial-branch=main", cwd=folder)
    commit(folder, "Start")
    (folder / "server/app.py").write_text(APP)
    commit(folder, "Show vendor names")
    return folder


def commit(folder, message):
    command("git", "add", "--all", cwd=folder)
    command("git", "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", message, cwd=folder)


def head(folder, name="HEAD"):
    return subprocess.run(["git", "rev-parse", name], cwd=folder, capture_output=True, text=True).stdout.strip()


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "example-claude-key")


@pytest.fixture
def incident(incidents):
    [problem] = active_problems(rule(alert(route="/api/dashboard", error="KeyError", http_request_method="GET")))
    number = incidents.open(problem, f"00-{'a' * 32}-{'b' * 16}-01")
    incidents.finish(number, "unclear", 0.5, UNCLEAR)
    return number


@pytest.fixture
def run(settings, incidents, tracer, incident, origin):
    """Look deeper with a stand-in for Claude that writes a test and gives an answer."""
    def go(test=GOOD, settings=settings, final=None, before=None, seen=STACK, **answer):
        async def ask(prompt, options):
            ask.calls.append((prompt, options))
            if test:
                (options.cwd / TEST).write_text(test)
            if before:
                before(options.cwd)
            yield AssistantMessage(content=[ToolUseBlock("g", "mcp__grafana__query_loki_logs", {})], model="m", message_id="a")
            yield UserMessage(content=[ToolResultBlock("g", [{"type": "text", "text": seen}])])
            yield final or result(structured_output={**FOUND, **answer})
        ask.calls = go.calls = []
        done = look(replace(settings, app_repo=str(origin)), incidents, tracer, incident, ask=ask)
        row = incidents.get(incident)
        return done, row, json.loads(row["report"])
    return go


def test_a_proven_cause_goes_on_to_a_fix(run, origin, capsys):
    done, row, report = run(introduced_by=head(origin))
    assert done and row["status"] == "ready_for_fix" and row["spent_usd"] == 0.75
    assert report["reproduction"]["test"] == GOOD and "1 failed" in report["reproduction"]["result"]
    assert report["version"] == head(origin)[:7] and report["introduced_by"] == head(origin)
    shown = capsys.readouterr().out
    assert "caused the same error on the same line" in shown and "Confirmed: The names are out of date" in shown
    fix = {"cause": "c", "changes": [], "tests": "t", "risks": [], "sensitive": [], "attempts": 1}
    body = body_for(row, report, fix)
    assert "same error on the same line" in body and f"Came in with commit {head(origin)}" in body


@pytest.mark.parametrize("test,reason", [
    (None, "isn't a new test file"),
    ("def test_x():\n    pass\n", "The test passes"),
    ("import nothing_like_this\n", "doesn't show the same error"),
    ("def test_x():\n    assert False\n", "doesn't show the same error"),
    (GOOD + "\n# KeyError\n", "itself contains KeyError"),
    (GOOD + "\n\ndef test_y(monkeypatch):\n    pass\n", "uses monkeypatch"),
    ("import logging\n" + GOOD, "uses logging"),
    (GOOD + "\n\ndef test_y(app):\n    app.state.open_db()\n", "uses the database directly"),
])
def test_without_proof_there_is_no_fix(run, test, reason):
    done, row, report = run(test)
    assert done and row["status"] == "reported"
    assert not report["cause_is_clear"] and not report["needs_code_fix"] and "reproduction" not in report
    assert reason in report["missing_information"][-1]


def test_the_error_must_be_on_the_line_that_failed_in_production(run):
    stack = json.dumps({"traceId": TRACE, "exception.stacktrace": 'File "server/app.py", line 3, in other\n'})
    _, row, report = run(code_line=3, seen=stack)
    assert row["status"] == "reported" and "same error as production" in report["missing_information"][-1]


def test_the_error_must_have_the_same_type(run, incidents):
    incidents._run(lambda db: db.execute("UPDATE incidents SET error_type = 'TypeError'"))
    assert run()[1]["status"] == "reported"


def test_the_line_must_come_from_grafana(run):
    _, row, report = run(seen=json.dumps({"traceId": TRACE}))
    assert row["status"] == "reported" and "wasn't in any stack trace" in report["missing_information"][-1]


def test_changing_the_app_does_not_help(run):
    # The proof runs on clean files, so only the test itself counts.
    def tamper(repo):
        (repo / "server/app.py").write_text(APP.replace("if not names:", "if True:").replace("vendors = {1", "vendors = {9"))
    assert run(before=tamper)[1]["status"] == "ready_for_fix"


def test_an_honest_unclear_stays_a_report(run, capsys):
    _, row, report = run(cause_is_clear=False, missing_information=["How many copies of the app run"])
    assert row["status"] == "reported" and report["missing_information"] == ["How many copies of the app run"]
    assert "This one needs you" in capsys.readouterr().out


def test_a_clear_cause_outside_the_code_needs_no_test(run):
    _, row, report = run(None, needs_code_fix=False)
    assert row["status"] == "reported" and report["cause_is_clear"]


def test_an_invented_commit_is_left_out(run):
    assert run(introduced_by="abcdef1")[2]["introduced_by"] is None


def test_a_failed_run_keeps_the_first_report(run, capsys):
    done, row, report = run(final=result(subtype="error_max_turns", structured_output=None))
    assert not done and row["status"] == "reported" and report == UNCLEAR and row["spent_usd"] == 0.75
    assert "first report still stands" in capsys.readouterr().out


def test_a_broken_workspace_keeps_the_first_report(settings, incidents, tracer, incident):
    class Broken(Workspace):
        def prepare(self, version=""):
            raise WorkspaceError("git clone failed")
    assert not look(settings, incidents, tracer, incident, make_workspace=Broken)
    row = incidents.get(incident)
    assert row["status"] == "reported" and row["spent_usd"] == 0.5


def test_it_leaves_money_for_the_fix(run, settings):
    run(settings=replace(settings, max_usd_per_incident=4.5))
    assert run.calls[0][1].max_budget_usd == 2


def test_it_works_on_the_version_in_production(run, settings, origin, tmp_path):
    command("git", "clone", "--quiet", str(origin), str(tmp_path / "prod"), cwd=tmp_path)
    old = head(origin, "HEAD^")
    command("git", "checkout", "--quiet", "--detach", old, cwd=tmp_path / "prod")
    assert production_version(tmp_path / "prod") == old and production_version(tmp_path) == ""
    _, row, report = run(settings=replace(settings, prod_dir=tmp_path / "prod"))
    assert report["version"] == old[:7] and row["status"] == "reported"  # The bug isn't in that version.
    assert "production runs this version" in run.calls[0][0]


def test_an_unknown_version_falls_back_to_main_and_says_so(run):
    assert run()[0] and "isn't known, so this is main" in run.calls[0][0]


@pytest.fixture
def options(settings, origin, tmp_path):
    workspace = Workspace(tmp_path, str(origin), 7)
    workspace.prepare()
    return options_for(settings, workspace, 1)


@pytest.mark.parametrize("name,given,allowed", [
    ("Write", {"file_path": TEST}, True),
    ("Write", {"file_path": "server/app.py"}, False),
    ("Edit", {"file_path": "tests/conftest.py"}, False),
    ("Write", {"file_path": "tests/test_other.py"}, True),
    ("Edit", {"file_path": "tests/test_app.py"}, False),
    ("Write", {"file_path": "../test_x.py"}, False),
    ("Read", {"file_path": "server/app.py"}, True),
    ("Read", {"file_path": ".env"}, False),
    ("Read", {"file_path": "/etc/passwd"}, False),
])
def test_it_can_only_write_new_tests(options, name, given, allowed):
    [matcher] = options.hooks["PreToolUse"]
    said = asyncio.run(matcher.hooks[0]({"tool_name": name, "tool_input": given}, None, None))
    assert (said == {}) is allowed


def test_it_has_no_shell_web_or_writing_tools(options):
    assert options.tools == ["Read", "Edit", "Write", "Glob", "Grep"] and options.permission_mode == "dontAsk"
    assert not [name for name in options.allowed_tools if "Bash" in name or "Web" in name]
    assert "example-claude-key" not in options.mcp_servers["grafana"]["env"].values()


def test_history_shows_only_this_version(origin, tmp_path):
    workspace = Workspace(tmp_path, str(origin), 7)
    workspace.prepare(head(origin, "HEAD^"))
    assert "Start" in workspace.history() and "Show vendor names" not in workspace.history()
    assert "server/app.py" in workspace.history(head(origin, "HEAD^")[:7])
    for wrong in (head(origin), "--output=/tmp/x", "HEAD", "0000000"):
        with pytest.raises(WorkspaceError):
            workspace.history(wrong)


def test_unclear_incidents_come_last(settings, incidents, incident, monkeypatch):
    done = []
    monkeypatch.setattr(watch_module.pulls, "already_open", lambda *_: False)
    monkeypatch.setattr(watch_module.pulls, "open_pull", lambda *_: None)
    for module, name in ((watch_module.devops, "investigate"), (watch_module.coding, "fix"), (watch_module.deeper, "look")):
        def step(_s, found, _t, number, name=name):
            done.append(name)
            found.set_status(number, "reported")
        monkeypatch.setattr(module, name, step)
    for status, route in (("ready_for_fix", "/a"), ("open", "/b")):
        [problem] = active_problems(rule(alert(route=route)))
        incidents.set_status(incidents.open(problem, "t"), status)
    while next_step(settings, incidents, None):
        pass
    assert done == ["investigate", "fix", "look"]


def test_the_first_report_says_what_comes_next(incidents, incident):
    assert "deeper investigation is needed" in render(incidents.get(incident), UNCLEAR)
