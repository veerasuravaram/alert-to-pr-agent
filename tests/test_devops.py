import asyncio
import json
import sqlite3
from dataclasses import replace

import pytest
from claude_agent_sdk import (
    AssistantMessage, ResultMessage, TextBlock, ToolResultBlock, ToolUseBlock, UserMessage,
)

from agent import devops, watch as watch_module
from agent.alerts import active_problems
from agent.devops import investigate, options_for
from agent.incidents import Incidents
from agent.privacy import redact, redact_all

from .conftest import alert, rule

TRACE = "688c513bf47305332e493177dc226f78"
STACK = json.dumps({
    "traceId": TRACE,
    "exception.stacktrace": 'File "/Users/someone/git/shop/server/items.py", line 42, in create_item\n'
                            '    unit = body["unit"]\nKeyError: \'unit\'',
})
REPORT = {
    "what_failed": "Adding an item crashed.",
    "first_seen": "2026-12-29T14:05:00Z", "last_seen": "2026-12-29T14:06:00Z",
    "evidence": [{"source": "trace", "fact": "KeyError: 'unit' in create_item"}],
    "trace_id": TRACE, "cause_is_clear": True,
    "likely_cause": "The code reads a field that isn't there.",
    "code_file": "server/items.py", "code_line": 42,
    "needs_code_fix": True, "missing_information": [],
}


def result(**changes):
    values = {
        "subtype": "success", "duration_ms": 1, "duration_api_ms": 1, "is_error": False,
        "num_turns": 2, "session_id": "s", "total_cost_usd": 0.25,
        "usage": {"input_tokens": 100, "cache_read_input_tokens": 50, "output_tokens": 30},
        "structured_output": REPORT, **changes,
    }
    return ResultMessage(**values)


def fake_claude(final, tool_text=STACK, tool_failed=False):
    """Stands in for Claude, so the tests cost nothing."""
    calls = []

    async def ask(prompt, options):
        calls.append((prompt, options))
        call = ToolUseBlock(id="t1", name="mcp__grafana__get_tempo_trace", input={"trace_id": TRACE})
        yield AssistantMessage(content=[TextBlock(text="Reading.")], model="m", message_id="a")
        yield AssistantMessage(content=[call], model="m", message_id="a", usage={"input_tokens": 100})
        yield UserMessage(content=[
            ToolResultBlock("t1", [{"type": "text", "text": tool_text}], is_error=tool_failed)
        ])
        yield final

    ask.calls = calls
    return ask


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "example-claude-key")


@pytest.fixture
def incident(incidents, tracer):
    [problem] = active_problems(rule(alert()))
    return incidents.open(problem, f"00-{'a' * 32}-{'b' * 16}-01")


@pytest.fixture
def run(settings, incidents, tracer, incident):
    def go(ask, **options):
        investigate(settings, incidents, tracer, incident, ask=ask, **options)
        return incidents.all()[0]
    return go


def test_a_clear_cause_is_ready_for_a_fix(run, capsys):
    row = run(fake_claude(result()))
    assert row["status"] == "ready_for_fix" and row["spent_usd"] == 0.25
    assert json.loads(row["report"]) == REPORT
    shown = capsys.readouterr().out
    assert TRACE in shown and "server/items.py, line 42" in shown


def test_an_unclear_cause_stops_at_the_report(run, capsys):
    unclear = {**REPORT, "cause_is_clear": False, "missing_information": ["The trace"]}
    assert run(fake_claude(result(structured_output=unclear)))["status"] == "reported"
    assert "no fix will be tried" in capsys.readouterr().out


def test_an_error_raised_on_purpose_needs_no_fix(run):
    report = {**REPORT, "needs_code_fix": False}
    assert run(fake_claude(result(structured_output=report)))["status"] == "reported"


@pytest.mark.parametrize("wrong", [
    {"trace_id": "0" * 32}, {"trace_id": None}, {"code_line": 43},
    {"code_file": "server/users.py"}, {"code_file": None, "code_line": None}, {"evidence": []},
])
def test_a_clear_cause_that_grafana_does_not_back_up_becomes_unclear(run, wrong):
    row = run(fake_claude(result(structured_output={**REPORT, **wrong})))
    report = json.loads(row["report"])
    assert row["status"] == "reported"
    assert report["cause_is_clear"] is False and report["missing_information"]


def test_a_failed_tool_call_is_not_evidence(run):
    assert run(fake_claude(result(), tool_failed=True))["status"] == "reported"


@pytest.mark.parametrize("final,reason", [
    ({"subtype": "error_max_budget_usd", "is_error": True}, "spending limit"),
    ({"subtype": "error_max_turns", "is_error": True}, "all its steps"),
    ({"is_error": True, "api_error_status": 401}, "rejected ANTHROPIC_API_KEY"),
    ({"stop_reason": "refusal"}, "declined"),
    ({"structured_output": None}, "expected form"),
])
def test_a_failed_run_is_reported_and_counted(run, capsys, final, reason):
    row = run(fake_claude(result(**final)))
    assert row["status"] == "failed" and row["report"] is None and row["spent_usd"] == 0.25
    assert reason in capsys.readouterr().out


def test_a_crash_with_unknown_cost_uses_up_the_budget(run):
    async def ask(prompt, options):
        raise RuntimeError("connection lost")
        yield

    assert run(ask)["spent_usd"] == 5


def test_a_slow_run_is_stopped(run, monkeypatch, capsys):
    async def ask(prompt, options):
        await asyncio.sleep(5)
        yield result()

    monkeypatch.setattr(devops, "TIMEOUT", 0.05)
    assert run(ask)["status"] == "failed"
    assert "longer than" in capsys.readouterr().out


def test_the_budget_covers_the_whole_incident(run, incidents, incident, settings, tracer):
    ask = fake_claude(result(total_cost_usd=4.0))
    run(ask)
    run(ask, retry=True)
    assert [options.max_budget_usd for _, options in ask.calls] == [5, 1]
    run(ask, retry=True)  # $8 is spent, so nothing more runs.
    assert len(ask.calls) == 2


def test_the_limit_comes_from_the_setting(settings, incidents, tracer, incident):
    ask = fake_claude(result())
    investigate(replace(settings, max_usd_per_incident=0.5), incidents, tracer, incident, ask=ask)
    assert ask.calls[0][1].max_budget_usd == 0.5


def test_no_claude_key_means_no_call(run, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    ask = fake_claude(result())
    row = run(ask)
    assert not ask.calls and row["status"] == "failed" and row["spent_usd"] == 0
    assert "ANTHROPIC_API_KEY is not set" in capsys.readouterr().out


def test_an_incident_is_investigated_once(run, incidents, incident):
    ask = fake_claude(result())
    run(ask)
    run(ask)
    assert len(ask.calls) == 1


def test_the_agent_can_only_read_logs_and_traces(settings):
    options = options_for(settings, 5)
    assert options.tools == [] and options.permission_mode == "dontAsk"
    assert options.setting_sources == [] and options.strict_mcp_config
    assert options.allowed_tools == [
        "mcp__grafana__query_loki_logs", "mcp__grafana__get_tempo_trace",
        "mcp__grafana__search_tempo_traces",
    ]
    assert "--disable-write" in options.mcp_servers["grafana"]["args"]


def test_every_step_joins_the_incident_trace(run, spans):
    run(fake_claude(result()))
    finished = {s.name: s for s in spans.get_finished_spans()}
    agent = finished["invoke_agent devops-agent"]
    assert f"{agent.context.trace_id:032x}" == "a" * 32
    assert f"{agent.parent.span_id:016x}" == "b" * 16
    assert agent.attributes["agent.cost_usd"] == 0.25
    assert agent.attributes["gen_ai.usage.input_tokens"] == 150
    assert agent.attributes["incident.status"] == "ready_for_fix"
    tool = finished["execute_tool mcp__grafana__get_tempo_trace"]
    assert tool.parent.span_id == agent.context.span_id
    assert TRACE in tool.attributes["gen_ai.tool.call.arguments"]
    assert "KeyError" in tool.attributes["gen_ai.tool.call.result"]
    assert len([s for s in spans.get_finished_spans() if s.name == "chat m"]) == 1


def test_private_data_stays_out_of_the_report_and_trace(run, spans, capsys):
    private = "jo@example.com password=hunter22 example-claude-key"
    report = {**REPORT, "evidence": [{"source": "log", "fact": private}]}
    row = run(fake_claude(result(structured_output=report), tool_text=STACK + private))
    everything = (
        row["report"] + capsys.readouterr().out
        + "".join(s.to_json() for s in spans.get_finished_spans())
    )
    for secret in ("jo@example.com", "hunter22", "example-claude-key", "/Users/someone"):
        assert secret not in everything


@pytest.mark.parametrize("text", [
    "glsa_abc123DEF", "sk-ant-api03-abc_def", "ghp_abcdef123456", "Authorization: Basic Zm9vOmJhcjEyMw==",
    '{"password": "abc12345"}', '{\\"password\\": \\"abc12345\\"}', "4111 1111 1111 1111", "(555) 123-4567",
])
def test_redact_removes(text):
    assert "<" in redact(text)
    assert not any(part in redact(text) for part in ("abc", "Zm9v", "1111", "123-4567"))


@pytest.mark.parametrize("text", [
    TRACE, "2026-12-29T14:05:10+00:00", "1798553545934022000", 'File "server/items.py", line 42',
    "SELECT id FROM items WHERE id = ?", "sessions table is locked",
])
def test_redact_keeps_what_an_investigation_needs(text):
    assert redact_all({"a": [text]}) == {"a": [text]}


def test_an_older_database_is_upgraded(tmp_path):
    with sqlite3.connect(tmp_path / "incidents.db") as db:
        db.execute("""CREATE TABLE incidents (id INTEGER PRIMARY KEY, key TEXT, title TEXT, service TEXT,
            environment TEXT, method TEXT, route TEXT, error_type TEXT, status TEXT DEFAULT 'open',
            traceparent TEXT, opened_at TEXT, last_seen_at TEXT, closed_at TEXT)""")
        db.execute("INSERT INTO incidents (key, title) VALUES ('k', 'kept')")
    [row] = Incidents(tmp_path).all()
    assert (row["title"], row["spent_usd"], row["report"]) == ("kept", 0, None)


def test_the_watcher_investigates_one_at_a_time_and_flags_interrupted_ones(
    settings, incidents, tracer, monkeypatch, capsys
):
    for problem in active_problems(rule(alert(), alert(route="/b"), alert(route="/c"))):
        incidents.open(problem, "x")
    incidents.claim(1)  # As if the program was stopped halfway.
    order = []

    def fake_investigate(settings, incidents, tracer, incident_id):
        order.append(incident_id)
        incidents.finish(incident_id, "reported", 0, None)

    def fake_check(*_):
        order.append("check")

    def fake_sleep(_):
        if len(order) >= 5:
            raise KeyboardInterrupt

    monkeypatch.setattr(watch_module.devops, "investigate", fake_investigate)
    monkeypatch.setattr(watch_module, "check", fake_check)
    monkeypatch.setattr(watch_module.time, "sleep", fake_sleep)
    with pytest.raises(KeyboardInterrupt):
        watch_module.watch(settings, incidents, tracer)
    assert order == ["check", 2, "check", 3, "check"]
    assert "Incident 1 was interrupted" in capsys.readouterr().out
