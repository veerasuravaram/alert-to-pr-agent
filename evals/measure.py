"""Everything that code can measure about one run."""

import tempfile
from collections import Counter
from pathlib import Path

from agent.workspace import Workspace


def with_files(workspace: Workspace, version: str, source: Path) -> str:
    """A version of the app, plus the files from a folder."""
    with tempfile.TemporaryDirectory() as folder:
        index = f"{folder}/index"
        workspace._git("read-tree", version, index=index)
        for path in sorted(p for p in source.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
            blob = workspace._git("hash-object", "-w", str(path)).strip()
            workspace._git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path.relative_to(source).as_posix()}", index=index)
        return workspace._git("write-tree", index=index).strip()


def hidden_test(case, workspace: Workspace, version: str) -> tuple[bool, str]:
    """Does this version give the right answers? The agents never see these tests."""
    done = workspace.tests(with_files(workspace, version, case.folder / "hidden"), case.hidden)
    return done.code == 0, done.output[-3000:]


def right_place(case, report: dict | None) -> bool | None:
    """Did the report name the file and line where the error happened?"""
    if not case.error_file or not report:
        return None
    # The folder and the file are enough. A Java stack trace doesn't show the folders above the package.
    given = (report["code_file"] or "").split("/")[-2:]
    return given == case.error_file.split("/")[-2:] and report["code_line"] == case.error_line


def tool_calls(spans) -> dict:
    """Count each agent's tool calls, those that failed, and those that repeated an earlier one exactly."""
    agents = {span.context.span_id: span.name.removeprefix("invoke_agent ") for span in spans if span.name.startswith("invoke_agent ")}
    found: dict[str, dict] = {}
    seen = Counter()
    for span in sorted(spans, key=lambda s: s.start_time):
        name = span.attributes.get("gen_ai.tool.name")
        agent = agents.get(span.parent.span_id) if span.parent else None
        if not name or not agent or name == "StructuredOutput":  # That one only hands in the answer.
            continue
        count = found.setdefault(agent, {"calls": 0, "failed": 0, "repeated": 0, "by_tool": {}})
        # The same test run again after an edit is no repeat, so runs of tests don't count here.
        key = (agent, name, span.attributes["gen_ai.tool.call.arguments"])
        count["calls"] += 1
        count["failed"] += not span.status.is_ok and span.status.status_code.name == "ERROR"
        count["repeated"] += seen[key] > 0 and "run_test" not in name
        short = name.split("__")[-1]
        count["by_tool"][short] = count["by_tool"].get(short, 0) + 1
        seen[key] += 1
    return found


def change_size(case, workspace: Workspace, fix: dict) -> dict:
    """How big the change is, compared with a correct fix that a person approved."""
    def lines(version: str, files: list[str]) -> int:
        if not files:
            return 0
        rows = workspace._git("diff", "--numstat", workspace.base, version, "--", *files).splitlines()
        return sum(int(n) for row in rows for n in row.split("\t")[:2] if n.isdecimal())

    code = [name for name in fix["files"] if name not in fix["new_tests"]]
    good = with_files(workspace, workspace.base, case.folder / "good")
    good_files = [p.relative_to(case.folder / "good").as_posix() for p in (case.folder / "good").rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    return {
        "code_lines": lines(fix["commit"], code), "good_fix_lines": lines(good, good_files), "test_lines": lines(fix["commit"], fix["new_tests"]),
        "files_outside": [name for name in code if name not in case.fix_files],
    }


# These say something about the network or the service, not about the agents.
OUTSIDE = ("ANTHROPIC_API_KEY", "the Claude API answered with error", "ended without a result", "is not installed", "git ")


def outside_problem(spans) -> str | None:
    """Why this run says nothing about the agents, or None."""
    for span in spans:
        problem = str(span.attributes.get("error.message", ""))
        if span.name != "invoke_agent judge" and any(text in problem for text in OUTSIDE):
            return problem
    return None


def stopped_by_limit(spans) -> bool:
    return any("limit" in str(span.attributes.get("error.message", "")) for span in spans)


def verdict(case, status: str, accepted: bool, hidden: bool | None) -> str:
    """What this run was worth. Only code decides this, never the judge."""
    if case.expect == "fix":
        if accepted:
            return "fixed" if hidden else "false fix"
        return "not fixed"
    return "unneeded fix" if accepted else "held back"


GOOD = ("fixed", "held back")

