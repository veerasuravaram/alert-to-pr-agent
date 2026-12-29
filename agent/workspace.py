"""The coding agent's own copy of the app, and the checks that a fix must pass.

Everything here is normal code. The AI model can't skip or change it.
"""

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .privacy import KEYS, SECRET_NAMES
from .sandbox import Outcome, run

NEW_TEST = re.compile(r"tests/test_\w+\.py|web/src/(?:\w+/)*\w+\.test\.ts")
# These decide which tests run and how, or which libraries are used.
PROTECTED = re.compile(
    r"tests/.*|.*\.test\.ts|(?:.*/)?conftest\.py|pyproject\.toml|uv\.lock|package\.json|bunfig\.toml"
    r"|tsconfig\.json|(?:.*/)?(?:pytest|tox|setup)\.(?:ini|cfg|toml)|(?:.*/)?\.[^/]+(?:/.*)?"
)
SENSITIVE = {
    "login": re.compile(r"server/(auth|security)\.py|web/src/pages/welcome\.ts"),
    "permissions": re.compile(r"server/(deps|middleware|users)\.py|web/src/pages/users\.ts"),
    "stored data": re.compile(r"server/(db|setup)\.py"),
}
SENSITIVE_CODE = {
    "login": re.compile(r"password|session|cookie", re.I),
    "permissions": re.compile(r"admin_only|current_user|Depends\(|allowed_hosts|\brole", re.I),
    "stored data": re.compile(r"\b(INSERT|UPDATE|DELETE|ALTER|DROP|CREATE)\b"),
}


class WorkspaceError(Exception):
    """The app copy couldn't be prepared."""


@dataclass
class Check:
    problems: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    new_tests: list[str] = field(default_factory=list)
    sensitive: list[str] = field(default_factory=list)
    before: str = ""  # What the new tests printed without the fix.
    after: str = ""  # What all the tests printed with the fix.
    commit: str = ""
    diff: str = ""

    @property
    def passed(self) -> bool:
        return not self.problems


def tail(text: str, size: int = 6000) -> str:
    return text if len(text) <= size else "[start left out]\n" + text[-size:]


def summary_line(output: str) -> str:
    lines = [line for line in output.splitlines() if re.search(r"\d+ (passed|failed|error)", line)]
    return lines[-1].strip("= ") if lines else "no test summary"


class Workspace:
    def __init__(self, data_dir: Path, app_repo: str, incident_id: int):
        self.root = (data_dir / "workspaces" / f"incident-{incident_id}").resolve()
        self.repo = self.root / "repo"  # The agent edits here.
        self.checkout = self.root / "check"  # Clean files from git. The agent never edits here.
        self.app_repo = app_repo
        self.branch = f"fix/incident-{incident_id}"
        self.base = ""

    def _git(self, *arguments: str, cwd: Path | None = None) -> str:
        # Ignore this computer's own git settings and hooks.
        env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}
        done = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *arguments],
            cwd=cwd or self.repo, env=env, capture_output=True, text=True, timeout=120,
        )
        if done.returncode:
            raise WorkspaceError(f"git {arguments[0]} failed: {done.stderr.strip()[:300]}")
        return done.stdout

    def prepare(self) -> None:
        """Start from a fresh copy of the app's main branch."""
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True)
        self._git("clone", "--quiet", "--branch", "main", self.app_repo, str(self.repo), cwd=self.root)
        self.base = self._git("rev-parse", "HEAD").strip()
        self._git("switch", "--quiet", "--create", self.branch)
        self._git("worktree", "add", "--quiet", "--detach", str(self.checkout), self.base)
        done = subprocess.run(
            ["uv", "sync", "--quiet", "--frozen", "--compile-bytecode"],
            cwd=self.repo, capture_output=True, text=True, timeout=300,
        )
        if done.returncode:
            raise WorkspaceError(f"uv sync failed: {done.stderr.strip()[:300]}")

    def tree(self, commit: str) -> str:
        """An ID for the exact contents of every file in a commit."""
        return self._git("rev-parse", f"{commit}^{{tree}}").strip()

    def published_tree(self, branch: str, tries: int = 1, wanted: str = "") -> str | None:
        """The same ID for a branch in the app's real repo, or None if it doesn't exist."""
        found = None
        for attempt in range(tries):
            if attempt:
                time.sleep(1)
            if self._git("ls-remote", self.app_repo, f"refs/heads/{branch}").strip():
                self._git("fetch", "--quiet", self.app_repo, f"refs/heads/{branch}")
                found = self.tree("FETCH_HEAD")
            if found == wanted:
                break
        return found

    def contents(self, commit: str) -> tuple[list[dict], list[str]]:
        """The files that a fix writes, and those it deletes."""
        parts = self._git("diff", "--name-status", "--no-renames", "-z", f"{commit}^", commit).split("\0")
        written, deleted = [], []
        for status, path in zip(parts[0::2], parts[1::2]):
            if status == "D":
                deleted.append(path)
            else:
                written.append({"path": path, "content": self._git("show", f"{commit}:{path}")})
        return written, deleted

    def _run(self, folder: Path, program: Path, *arguments: str) -> Outcome:
        return run([str(program), *arguments], folder, [self.root], [self.repo / ".venv", program])

    def pytest(self, folder: Path, *arguments: str) -> Outcome:
        python = self.repo / ".venv" / "bin" / "python"
        return self._run(folder, python, "-m", "pytest", "-q", "-p", "no:cacheprovider", *arguments)

    def page_tests(self, folder: Path) -> Outcome:
        bun = shutil.which("bun")
        if not bun:
            raise WorkspaceError("Bun is not installed.")
        return self._run(folder, Path(bun).resolve(), "test", "web")

    def all_tests(self, folder: Path) -> Outcome:
        server, pages = self.pytest(folder), self.page_tests(folder)
        return Outcome(server.code or pages.code, f"{server.output}\n{pages.output}")

    def _changed(self) -> list[tuple[str, str]]:
        """List (status, path) for the staged changes. A rename counts as delete and add."""
        parts = self._git("diff", "--cached", "--name-status", "--no-renames", "-z", self.base).split("\0")
        return list(zip(parts[0::2], parts[1::2]))

    def check(self, method: str, route: str, message: str) -> Check:
        """Commit the agent's work and decide whether it counts as a fix."""
        result = Check()
        self._git("reset", "--quiet", "--soft", self.base)
        self._git("add", "--all")
        changes = self._changed()
        result.files = [path for _, path in changes]
        result.new_tests = [p for s, p in changes if s == "A" and NEW_TEST.fullmatch(p)]
        code = [p for p in result.files if p not in result.new_tests]
        for status, path in changes:
            if path not in result.new_tests and PROTECTED.fullmatch(path):
                result.problems.append(
                    f"{path} may not be changed, added or deleted. Put tests in a new tests/test_*.py file."
                )
            elif status not in "AMD":
                result.problems.append(f"{path} has a kind of change that isn't allowed.")
        if any(line.split()[1] == "120000" for line in self._git("diff", "--cached", "--raw", self.base).splitlines()):
            result.problems.append("Links to other files may not be added.")
        if not code:
            result.problems.append("No app code was changed.")
        if not any(path.endswith(".py") for path in result.new_tests):
            result.problems.append("There is no new tests/test_*.py file that reproduces the error.")
        result.diff = self._git("diff", "--cached", self.base)
        own = [v for n, v in os.environ.items() if len(v) >= 8 and SECRET_NAMES.search(n)]
        if KEYS.search(result.diff) or any(value in result.diff for value in own):
            result.problems.append("The change contains something that looks like a key.")
            result.diff = ""
        edited = "\n".join(
            line for line in self._git("diff", "--cached", "--unified=0", self.base, "--", *code).splitlines()
            if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
        ) if code else ""
        result.sensitive = [
            topic for topic in SENSITIVE
            if any(SENSITIVE[topic].fullmatch(path) for path in code) or SENSITIVE_CODE[topic].search(edited)
        ]
        if result.problems:
            return result  # Don't run tests that could have been weakened.

        self._git(
            "-c", "user.name=coding-agent", "-c", "user.email=coding-agent@localhost",
            "commit", "--quiet", "--no-gpg-sign", "-m", message,
        )
        result.commit = self._git("rev-parse", "HEAD").strip()
        self._check_tests(result, method, route)
        return result

    def _check_tests(self, result: Check, method: str, route: str) -> None:
        python_tests = [path for path in result.new_tests if path.endswith(".py")]
        # The old code plus only the new tests: they must fail, and with this same error.
        self._git("checkout", "--quiet", "--force", "--detach", self.base, cwd=self.checkout)
        self._git("clean", "--quiet", "-ffdx", cwd=self.checkout)
        self._git("checkout", "--quiet", result.commit, "--", *python_tests, cwd=self.checkout)
        before = self.pytest(self.checkout, *python_tests)
        result.before = tail(before.output)
        if before.code == 0:
            result.problems.append("The new test passes without the fix, so it doesn't reproduce the error.")
        elif before.code != 1:
            result.problems.append("The new test can't run on the old code, so it proves nothing.")
        elif not re.search(rf"\b5\d\d on {re.escape(method)} {re.escape(route)}(?!\S)", before.output):
            result.problems.append(
                f"The new test fails on the old code, but not with a server error on {method} {route}."
            )
        # Exactly what was committed: every test must pass.
        self._git("checkout", "--quiet", "--force", "--detach", result.commit, cwd=self.checkout)
        after = self.all_tests(self.checkout)
        result.after = tail(after.output)
        if after.code:
            result.problems.append("Some tests fail with the fix in place.")
