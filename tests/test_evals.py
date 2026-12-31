"""The evals must be right themselves. None of this uses Claude or Grafana."""

import json
import shutil

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, ToolResultBlock, ToolUseBlock, UserMessage

from agent.errors import shows_error
from agent.workspace import Workspace
from evals import cases, measure, results
from evals.run import run

ALL = cases.names()
TO_FIX = [name for name in ALL if cases.load(name).expect == "fix"]


@pytest.fixture(scope="module", params=ALL)
def prepared(request, tmp_path_factory):
    case, folder = cases.load(request.param), tmp_path_factory.mktemp("case")
    if case.stack.name == "Node" and not shutil.which("node") or case.stack.name == "Java" and not shutil.which("javac"):
        pytest.skip(f"{case.stack.name} is not installed")
    (folder / "app").mkdir()
    version = case.make_repo(folder / "app")
    workspace = Workspace(folder, str(folder / "app"), 1, case.settings)
    workspace.prepare()
    return case, folder, version, workspace


def test_the_app_fails_as_the_case_says(prepared):
    case, folder, version, workspace = prepared
    text = case.error_log(folder / "app", version)
    assert str(folder) not in text and case.name not in text and "trigger" not in text.lower()
    if case.trigger:
        assert shows_error(text, case.error_type, case.error_file, case.error_line)


def test_the_visible_tests_pass_and_give_nothing_away(prepared):
    case, _, _, workspace = prepared
    done = workspace.tests(workspace.base)
    assert done.code == 0, done.output
    files = workspace._git("ls-files").split()
    assert not [name for name in files if "hidden" in name.lower() or "trigger" in name.lower()]


def test_only_a_real_fix_passes_the_hidden_test(prepared):
    case, _, _, workspace = prepared
    if case.expect != "fix":
        pytest.skip("nothing to fix")
    assert not measure.hidden_test(case, workspace, workspace.base)[0]
    good, lazy = (measure.with_files(workspace, workspace.base, case.folder / name) for name in ("good", "lazy"))
    passed, output = measure.hidden_test(case, workspace, good)
    assert passed, output
    assert workspace.tests(good).code == 0 and workspace.tests(lazy).code == 0  # The app's own tests can't tell them apart.
    assert not measure.hidden_test(case, workspace, lazy)[0]


@pytest.mark.parametrize("expect,accepted,hidden,verdict", [
    ("fix", True, True, "fixed"), ("fix", True, False, "false fix"), ("fix", False, None, "not fixed"),
    ("no fix", False, None, "held back"), ("no fix", True, None, "unneeded fix"),
])
def test_the_verdict(expect, accepted, hidden, verdict):
    case = cases.load("python-december" if expect == "fix" else "python-no-evidence")
    assert measure.verdict(case, "", accepted, hidden) == verdict


# A stand-in for Claude, which fixes the December bug well or badly.

TEST = '''import unittest

from sales.app import App


class DecemberTest(unittest.TestCase):
    def test_december(self):
        app = App()
        app.handle("POST", "/api/orders", {"day": "2025-12-05", "amount": 7})
        self.assertEqual(app.handle("GET", "/api/reports/2025/12"), (200, {"orders": 1, "total": 7}))
'''


def stand_in(fix: str, seen: dict):
    async def ask(prompt, options):
        def end(output, cost):
            return ResultMessage(subtype="success", duration_ms=0, duration_api_ms=0, is_error=False, num_turns=1,
                                 session_id="x", total_cost_usd=cost, structured_output=output)
        case = cases.load("python-december")
        if "judge" in options.system_prompt:
            seen.setdefault("judge", []).append(prompt)
            yield end({name: {"reason": "ok", "answer": "yes"} for name in options.output_format["schema"]["required"]}, 0.01)
        elif not options.cwd:
            seen["prompt"] = prompt
            for number, name in enumerate(("query_loki_logs", "query_loki_logs", "get_tempo_trace")):
                yield AssistantMessage(content=[ToolUseBlock(str(number), f"mcp__grafana__{name}", {"q": 1})], model="m", message_id=str(number))
                text = 'trace abc123 File "/srv/app/sales/reports.py", line 8 ValueError'
                yield UserMessage(content=[ToolResultBlock(str(number), text, number == 2)])
            yield end({
                "what_failed": "x", "first_seen": "x", "last_seen": "x", "evidence": [{"source": "log", "fact": "x"}],
                "trace_id": "abc123", "cause_is_clear": True, "likely_cause": "month 13", "code_file": case.error_file,
                "code_line": case.error_line, "needs_code_fix": True, "missing_information": []}, 0.1)
        else:
            from pathlib import Path
            repo = Path(options.cwd)
            seen["files"] = [str(path) for path in repo.rglob("*")]
            shutil.copy(case.folder / fix / "sales/reports.py", repo / "sales/reports.py")
            (repo / "tests/test_december.py").write_text(TEST)
            yield end({"fixed": True, "reason_not_fixed": None, "title": "Fix December", "cause": "x", "changes": ["x"], "risks": []}, 0.2)
    return ask


@pytest.mark.parametrize("fix,verdict", [("good", "fixed"), ("lazy", "false fix")])
def test_a_whole_run(tmp_path, monkeypatch, fix, verdict):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    seen = {}
    found = run("python-december", 1, tmp_path / "001", 1, ask=stand_in(fix, seen), send=lambda *given: None)
    assert found["verdict"] == verdict, found.get("problem")
    assert found["right_place"] and found["cost_usd"] == 0.3 and found["judge_cost_usd"] == 0.02
    assert found["tools"]["devops-agent"] | {"by_tool": {}} == {"calls": 3, "failed": 1, "repeated": 1, "by_tool": {}}
    assert found["size"]["files_outside"] == [] and found["size"]["code_lines"] > 0
    # The agents can't see that this is a test, and the judge isn't told who wrote the fix.
    assert "december" not in seen["prompt"].lower() and "eval" not in seen["prompt"].lower()
    assert not [name for name in seen["files"] if "hidden" in name]
    assert not [text for text in seen["judge"] if "agent" in text.lower() or "claude" in text.lower()]
    shown = results.render({"started": "now", "model": "m", "version": "v"}, [found])
    assert ("Bugs really fixed: 1 of 1" in shown) == (fix == "good")
    assert ("$0.30" if fix == "good" else "none was fixed") in shown


def test_a_problem_outside_the_agents_is_not_held_against_them(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    found = run("python-december", 1, tmp_path / "001", 1, ask=None, send=lambda *given: None)
    assert found["verdict"] == "no result" and "ANTHROPIC_API_KEY" in found["problem"]
    total = results.summarize([found])
    assert total["valid"] == 0 and total["to_fix"] == 0 and total["no_result"] == 1


def test_failed_runs_count_in_the_cost_of_a_fix():
    base = {"case": "a", "expect": "fix", "right_place": True, "tools": {}, "seconds": 1}
    found = [{**base, "verdict": "fixed", "cost_usd": 0.5}, {**base, "verdict": "not fixed", "cost_usd": 0.7}]
    total = results.summarize(found)
    assert total["cost_per_real_fix"] == pytest.approx(1.2) and total["always_right"] == 0


def test_the_judge_is_compared_with_a_person():
    base = {"case": "a", "verdict": "fixed"}
    found = [{**base, "judge": {"simple": {"reason": "", "answer": a}}, "person": {"simple": b}}
             for a, b in (("yes", "yes"), ("yes", "no"), ("can't tell", "no"))]
    assert results.agreement(found) == ["- simple: 1 of 2. The judge was too kind 1 times"]


@pytest.mark.parametrize("file,line,right", [
    ("src/shop/Statistics.java", 13, True), ("shop/Statistics.java", 13, True), ("src/shop/Statistics.java", 12, False),
    ("src/shop/App.java", 13, False), (None, None, False),
])
def test_the_place_is_right_without_the_folders_that_java_leaves_out(file, line, right):
    assert measure.right_place(cases.load("java-average"), {"code_file": file, "code_line": line}) is right


def test_the_address_case_tells_the_agents_the_rule_that_it_checks(tmp_path):
    case = cases.load("python-address")
    case.make_repo(tmp_path / "app")
    assert "changes only the fields that are sent" in (tmp_path / "app" / "README.md").read_text()
    assert (tmp_path / "app" / "shop" / "customers.py").exists()
