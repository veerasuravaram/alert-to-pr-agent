"""Replays a recorded incident, so you can see the agents work without any keys or services.

Claude's answers are a recording of a real run on the app in demo/app. Everything else really
happens: the tests run in the sandbox, and the same code as always checks the cause and the fix.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

from claude_agent_sdk import AssistantMessage, ResultMessage, ToolResultBlock, ToolUseBlock, UserMessage
from opentelemetry.sdk.trace import TracerProvider

from . import coding, deeper, devops, pulls
from .alerts import Problem
from .approval import decide
from .config import ROOT, Settings
from .incidents import Incidents
from .stacks import App, Stack
from .tracing import traceparent

DEMO = ROOT / "demo"
WHO = {"GIT_AUTHOR_NAME": "Demo", "GIT_AUTHOR_EMAIL": "demo@localhost", "GIT_AUTHOR_DATE": "2026-12-28T09:00:00Z"}
WORDS = {  # What each tool does, for people
    "query_loki_logs": "searches the logs", "get_tempo_trace": "opens a trace", "search_tempo_traces": "searches the traces",
    "Read": "reads", "Grep": "searches the code", "Glob": "lists files", "Write": "writes", "Edit": "edits",
    "run_test": "runs its test", "run_tests": "runs the tests", "recent_changes": "reads the git history",
}


def make_app(folder: Path) -> None:
    """Put the demo app in a git repo. Its commit is always the same, as in the recording."""
    shutil.copytree(DEMO / "app", folder, ignore=shutil.ignore_patterns("__pycache__"))
    env = {
        **os.environ, **WHO, **{name.replace("AUTHOR", "COMMITTER"): value for name, value in WHO.items()},
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }
    for command in ("init --quiet --initial-branch=main", "add --all", "commit --quiet --no-gpg-sign --message Start"):
        subprocess.run(["git", *command.split()], cwd=folder, env=env, check=True)


def settings_for(folder: Path) -> Settings:
    python = shlex.quote(str(Path(sys.executable).resolve()))
    stack = Stack(
        "Python", f"{python} -m unittest discover -s tests -t .", f"{python} -m unittest {{file}}", ("tests/test_*.py",),
    )
    return Settings(
        max_usd_per_incident=5, max_usd_per_day=20, max_fix_attempts=3, grafana_url="http://localhost:3000",
        grafana_token="", alert_rule_uid="", poll_seconds=60, otlp_endpoint="http://localhost:4318",
        data_dir=folder / "data", model="claude-opus-5-6", app_repo=str(folder / "app"), create_prs=False,
        github_app_id="", github_key_path=folder / "none", github_server=folder / "none", approver="owner",
        release_approved=False, prod_dir=folder / "app", prod_url="http://127.0.0.1:8100", app=App(stacks=(stack,)),
    )


# Written by hand, not by Claude: it hides the error, and changes an existing test.
BAD_FIX = {
    "shop/shipping.py": ('address.get("city").strip()', '(address.get("city") or "").strip()'),
    "tests/test_customers.py": ('{"zone": "A", "price": 4}', '{"zone": "C", "price": 9}'),
}


class Replay:
    """Stands in for Claude: gives the recorded answers, and writes the files that Claude wrote."""

    def __init__(self, recording: dict, show, pause: float, log: Path):
        self.steps, self.show, self.pause = {step["name"]: step for step in recording["steps"]}, show, pause
        self.tried_bad_fix, self.log = False, log

    def step(self, name: str):
        async def ask(prompt, options):
            step = self.steps[name]
            repo = Path(options.cwd) if options.cwd else None
            if name == "coding" and not self.tried_bad_fix:
                self.tried_bad_fix = True
                for file, (old, new) in BAD_FIX.items():
                    (repo / file).write_text((repo / file).read_text().replace(old, new))
                self.show("First, a bad fix written by hand. It hides the error and changes an existing test.")
                yield self.result({**step["output"], "title": "Hide the error"}, 0, 1)
                return
            if name == "coding":
                for file in BAD_FIX:
                    shutil.copy(DEMO / "app" / file, repo / file)
                sys.stdout.flush()
                refused = [line for line in self.log.read_text().splitlines() if "was refused: " in line]
                self.show(f"Refused by the checks: {refused[0].split('was refused: ')[1]}")
                self.show("\nNow Claude's own fix:")
            for number, tool in enumerate(step["tools"]):
                self.show(f"  {describe(tool)}", self.pause)
                yield AssistantMessage(
                    content=[ToolUseBlock(str(number), tool["name"], tool["input"])], model="recorded", message_id=str(number))
                yield UserMessage(content=[ToolResultBlock(str(number), tool["result"], tool["failed"])])
            for file, text in step["files"].items():
                (repo / file).parent.mkdir(parents=True, exist_ok=True)
                (repo / file).write_text(text)
            yield self.result(step["output"], step["cost_usd"], step["turns"])

        return ask

    def result(self, output: dict, cost: float, turns: int) -> ResultMessage:
        return ResultMessage(
            subtype="success", duration_ms=0, duration_api_ms=0, is_error=False, num_turns=turns,
            session_id="demo", total_cost_usd=cost, structured_output=output,
        )


def describe(tool: dict) -> str:
    name, given = tool["name"].split("__")[-1], tool["input"]
    about = given.get("file_path") or given.get("pattern") or given.get("file") or ""
    return f"{WORDS.get(name, name)} {about}".rstrip()


def reviews(commit: str) -> list[tuple[str, list[dict]]]:
    def said(who, on):
        return [{"user": {"login": who}, "state": "APPROVED", "commit_id": on, "submitted_at": "2026-12-29T12:00:00Z"}]

    return [
        ("Nobody has reviewed it", []),
        ("A stranger approves it", said("stranger", commit)),
        ("The owner approved an older version", said("owner", "0" * 40)),
        ("The owner approves exactly this version", said("owner", commit)),
    ]


def run(folder: Path = ROOT / "data" / "demo", pause: float | None = None) -> bool:
    """Return True if the replay ended as recorded."""
    pause = (0.4 if sys.stdout.isatty() else 0) if pause is None else pause
    if not shutil.which("sandbox-exec"):
        print("The demo needs a Mac, because it runs the tests in the macOS sandbox. The README shows a recording.")
        return False
    screen, started = sys.stdout, time.monotonic()

    def show(text: str = "", wait: float = 0) -> None:
        print(text, file=screen, flush=True)
        time.sleep(wait or (pause * 2 if text else 0))

    def title(text: str) -> None:
        show(f"\n{text}\n{'-' * len(text)}")

    recording = json.loads((DEMO / "recording.json").read_text())
    seconds = sum(step["seconds"] for step in recording["steps"])
    cost = sum(step["cost_usd"] for step in recording["steps"])
    show("Alert to PR agent: a replay of a real run. It needs no keys and costs nothing.")
    show("Claude's steps are recorded. The tests, the checks and the decisions really run now.")

    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    make_app(folder / "app")
    settings, replay = settings_for(folder), Replay(recording, show, pause, folder / "full-log.txt")
    settings.data_dir.mkdir()
    incidents, tracer = Incidents(settings.data_dir), TracerProvider().get_tracer("demo")
    os.environ["ANTHROPIC_API_KEY"] = "not-used-in-the-demo"
    problem = Problem(**recording["problem"])

    def now() -> dict:
        return dict(incidents.get(number))

    def report() -> dict:
        return json.loads(now()["report"])

    with open(folder / "full-log.txt", "w") as log, redirect_stdout(log):
        title("1. An alert arrives")
        with tracer.start_as_current_span("incident") as span:
            number = incidents.open(problem, traceparent(span))
        show(f"{problem.error_type} on {problem.method} {problem.route}")

        title("2. The DevOps agent looks at the logs and traces")
        devops.investigate(settings, incidents, tracer, number, ask=replay.step("devops"))
        show(f"Result: {now()['status']}. It knows the line, {report()['code_file']}:{report()['code_line']}, but not the reason. It doesn't guess.")

        title("3. The deeper investigation reads the code and tests its theories")
        deeper.look(settings, incidents, tracer, number, ask=replay.step("deeper"))
        proof = report().get("reproduction")
        if now()["status"] != "ready_for_fix" or not proof:
            show(f"This differs from the recording: {' '.join(report()['missing_information'])}")
            return False
        show("Checked just now, in the sandbox: its test causes the same error on the same line as in production.")
        show(f"Cause: {'. '.join(report()['likely_cause'].split('. ')[:3])}.")

        title("4. The coding agent writes a test and a fix")
        coding.fix(settings, incidents, tracer, number, ask=replay.step("coding"))
        if now()["status"] != "fix_ready":
            show(f"This differs from the recording. See {folder / 'full-log.txt'}")
            return False
        fix = json.loads(now()["fix"])
        show("Claude's fix passed the checks, just now in the sandbox:")
        for line in fix["tests"].removesuffix(".").split(". "):
            show(f"- {line}")

        title("5. The pull request")
        pulls.open_pull(settings, incidents, tracer, number)
        show(f"{pulls.title_for(fix)}")
        for change in fix["changes"]:
            show(f"- {change}")
        show(f"It also names {len(fix['risks'])} risks for the reviewer. It isn't opened in this demo.")

        title("6. A person decides. These reviews are made up, but the code that judges them is real")
        pull = {"state": "open", "base": {"ref": "main"}, "head": {"sha": fix["commit"]}, "user": {"login": "agent"}}
        for name, given in reviews(fix["commit"]):
            verdict = decide(pull, given, settings.approver, fix["commit"])
            show(f"- {name}: {'may be merged' if verdict.state == 'approved' else 'not merged, because ' + verdict.reason}")

    show(f"\nDone in {time.monotonic() - started:.0f} seconds. The recorded run took {seconds} seconds and cost ${cost:.2f}.")
    show(f"The full reports and the pull request: {folder / 'full-log.txt'}")
    show(f"The change itself: git -C '{fix['folder']}' show")
    return True
