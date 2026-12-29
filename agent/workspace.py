"""The coding agent's own copy of the app, and the checks that a fix must pass.

Everything here is normal code. The AI model can't skip or change it.
"""

import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import sandbox, stacks
from .errors import START, shows_error
from .privacy import KEYS, SECRET_NAMES
from .sandbox import Outcome, Rules
from .stacks import App, Stack, StackError

MAX_FILES = 20  # Files listed for each commit
INSTALL_TIMEOUT = 1800  # Seconds. The first install of a large app can be slow.
# These decide which tests run and how, or which libraries are used.
PROTECTED = re.compile(
    # Test folders and test files
    r"(?:.*/)?(?:tests?|specs?|__tests__|__mocks__|testdata|fixtures)/.*|(?:.*/)?src/(?:\w*T|t)est/.*"
    r"|(?:.*/)?(?:test_\w+|\w+_test|\w+_spec|conftest)\.\w+|.*\.(?:test|spec)\.\w+|(?:.*/)?\w+Tests?\.(?:java|kt|cs|fs|php|scala)"
    # Libraries and build files
    r"|(?:.*/)?(?:pyproject\.toml|uv\.lock|poetry\.lock|Pipfile(?:\.lock)?|requirements[\w.-]*\.txt|setup\.(?:py|cfg)"
    r"|package(?:-lock)?\.json|npm-shrinkwrap\.json|pnpm-(?:lock|workspace)\.yaml|yarn\.lock|bun\.lockb?|bunfig\.toml|deno\.jsonc?"
    r"|go\.(?:mod|sum|work)|pom\.xml|mvnw?(?:\.cmd)?|gradlew(?:\.bat)?|[\w.-]+\.gradle(?:\.kts)?|gradle\.properties|libs\.versions\.toml"
    r"|Gemfile(?:\.lock)?|[\w.-]+\.gemspec|Rakefile|composer\.(?:json|lock)|Cargo\.(?:toml|lock)|build\.rs"
    r"|[\w.-]+\.(?:csproj|fsproj|slnx?|props|targets)|nuget\.config|mix\.(?:exs|lock)|Makefile|Dockerfile|app\.toml)"
    # Settings of test tools
    r"|(?:.*/)?(?:pytest|tox)\.(?:ini|toml)|(?:.*/)?tsconfig[\w.-]*\.json|(?:.*/)?phpunit[\w.-]*\.xml(?:\.dist)?"
    r"|(?:.*/)?(?:jest|vitest|vite|babel|mocha|playwright|cypress|karma)[\w.-]*\.\w+"
    # Hidden files
    r"|(?:.*/)?\.[^/]+(?:/.*)?"
)
# Names that apps commonly use. They only decide what is pointed out to the reviewer.
SENSITIVE = {
    "login": re.compile(r"auth|login|security|session|password|welcome", re.I),
    "permissions": re.compile(r"permission|\broles?\b|access|middleware|\bdeps\b|\busers?\b", re.I),
    "stored data": re.compile(r"\bdb\b|database|models?\b|migration|schema|\bsetup\b", re.I),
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


class Workspace:
    """Three folders: `repo` is edited by the agent, `ready` is the app as it was installed, and `run`
    is a throwaway copy of `ready` in which every command runs. It always has the same path,
    because many tools save the path they were installed in.
    """

    def __init__(self, data_dir: Path, app_repo: str, incident_id: int, app: App | None = None,
                 closed_ports: tuple[int, ...] = ()):
        self.root = (data_dir / "workspaces" / f"incident-{incident_id}").resolve()
        self.repo, self.ready, self.run_in = self.root / "repo", self.root / "ready", self.root / "run"
        self.app, self.closed_ports = app or App(), closed_ports
        self.app_repo = app_repo
        self.branch = f"fix/incident-{incident_id}"
        self.base = ""

    def _git(self, *arguments: str, cwd: Path | None = None, index: str = "", given: str | None = None) -> str:
        # Ignore this computer's own git settings and hooks.
        env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0",
               **({"GIT_INDEX_FILE": index} if index else {})}
        done = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", *arguments],
            cwd=cwd or self.repo, env=env, capture_output=True, text=True, errors="replace", timeout=600, input=given,
        )
        if done.returncode:
            raise WorkspaceError(f"git {arguments[0]} failed: {done.stderr.strip()[:300]}")
        return done.stdout

    def has(self, commit: str) -> bool:
        """Is this commit part of the version being worked on?"""
        if not re.fullmatch(r"[0-9a-f]{7,40}", commit):
            return False
        try:
            self._git("merge-base", "--is-ancestor", commit, self.base or "HEAD")
        except WorkspaceError:
            return False
        return True

    def history(self, commit: str = "", path: str = "") -> str:
        """The latest commits and their files, or the change in one of them. A path limits it to that file or folder."""
        only = f":(literal){path}" if path else "."
        if not commit:
            commits = self._git(
                "log", "-30", "--date=iso-strict", "--format=%x00%h %cd %s", "--name-only", self.base, "--", only)
            found = []
            for text in commits.split("\0")[1:]:
                title, *files = [line for line in text.splitlines() if line]
                more = [f"and {len(files) - MAX_FILES} more files"] if len(files) > MAX_FILES else []
                found.append("\n".join([title, *files[:MAX_FILES], *more]))
            return "\n\n".join(found) or "No commits."
        if not self.has(commit):
            raise WorkspaceError("That commit isn't in this version. Use one from the list.")
        change = self._git("show", "--date=iso-strict", "--format=%h %cd %s%n%b", commit, "--", only, ":(exclude)*.lock")
        return change if len(change) <= 20_000 else change[:20_000] + "\n[the rest is left out]"

    def prepare(self, version: str = "") -> None:
        """Start from a fresh copy of the app's branch, or of a version that is part of it."""
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True)
        self._git("clone", "--quiet", "--branch", self.app.branch, self.app_repo, str(self.repo), cwd=self.root)
        if not (version and self.has(version)):
            version = "HEAD"
        self.base = self._git("rev-parse", version).strip()
        self._git("switch", "--quiet", "--create", self.branch, self.base)
        self._install()

    # Running the app's own commands

    def _install(self) -> None:
        """Install the app as it is on its branch, which people have already accepted. This part uses the network."""
        self.run_in.mkdir()
        self._write_files(self.base, None)
        if not self.app.stacks:
            files = self._git("ls-files", "-z").split("\0")[:-1]
            try:
                self.app = replace(self.app, stacks=stacks.detect(self.run_in, files))
            except StackError as error:
                raise WorkspaceError(str(error)) from None
        shutil.copy(Path(__file__).with_name("pytest_errors.py"), self.root / "agent_pytest_errors.py")
        # Installing can start scripts of other people's libraries, so none of your keys are passed on.
        own = ("PATH", "HOME", "LANG", "TMPDIR", "SSH_AUTH_SOCK", "JAVA_HOME")
        env = {name: value for name, value in os.environ.items() if name in own or name.startswith("UV_")}
        for stack in self.app.stacks:
            for command in stack.install:
                words = shlex.split(self._fill(command))
                try:
                    done = subprocess.run(
                        words, cwd=self.run_in / stack.folder, env={**env, **self._env(stack)}, stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=INSTALL_TIMEOUT,
                    )
                except FileNotFoundError:
                    raise WorkspaceError(f"{words[0]} is not installed on this computer") from None
                if done.returncode:
                    raise WorkspaceError(f"{command} failed: {done.stdout.strip()[-300:]}")
        self.run_in.rename(self.ready)

    def _fill(self, text: str) -> str:
        return text.replace("{cache}", str(self.run_in / ".agent-cache"))

    def _env(self, stack: Stack) -> dict:
        return {name: self._fill(value) for name, value in stack.env.items()}

    def _write_files(self, tree: str, since: str | None) -> None:
        """Put the files of a version in `run`. If `since` is given, only write what differs from it."""
        with tempfile.TemporaryDirectory() as folder:
            index = f"{folder}/index"
            self._git("read-tree", tree, index=index)
            if since is None:
                self._git("checkout-index", "--all", "--force", f"--prefix={self.run_in}/", index=index)
                return
            parts = self._git("diff", "--name-status", "--no-renames", "-z", since, tree).split("\0")
            written = []
            for status, path in zip(parts[0::2], parts[1::2]):
                if status == "D":
                    (self.run_in / path).unlink(missing_ok=True)
                else:
                    written.append(path)
            if written:
                self._git("checkout-index", "--force", "-z", "--stdin", f"--prefix={self.run_in}/",
                          index=index, given="\0".join(written) + "\0")

    def snapshot(self) -> str:
        """The agent's files as they are now. Files that git ignores don't count."""
        with tempfile.TemporaryDirectory() as folder:
            index = f"{folder}/index"
            self._git("read-tree", self.base, index=index)
            self._git("add", "--all", index=index)
            return self._git("write-tree", index=index).strip()

    def is_in_base(self, path: str) -> bool:
        return bool(self._git("ls-tree", self.base, "--", path).strip())

    def is_new_test(self, version: str, path: str) -> bool:
        return bool(self.app.stack_for(path)) and not self.is_in_base(path) and (
            self._git("ls-tree", version, "--", path).startswith("100"))  # A plain file, not a link.

    def text(self, version: str, path: str) -> str:
        return self._git("show", f"{version}:{path}")

    def base_with(self, version: str, paths: list[str]) -> str:
        """The app before the change, plus only these files from another version."""
        with tempfile.TemporaryDirectory() as folder:
            index = f"{folder}/index"
            self._git("read-tree", self.base, index=index)
            for path in paths:
                mode, _, blob = self._git("ls-tree", version, "--", path).split("\t")[0].split()
                self._git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}", index=index)
            return self._git("write-tree", index=index).strip()

    def tests(self, tree: str, *files: str) -> Outcome:
        """Run some test files, or all the tests, on exactly the files of one version."""
        shutil.rmtree(self.run_in, ignore_errors=True)
        if self.run_in.exists():
            raise WorkspaceError("the last test run left files that can't be deleted")
        # A copy that shares its contents on disk, where the disk can do that.
        for how in ("-cRp", "-Rp"):
            if subprocess.run(["cp", how, str(self.ready), str(self.run_in)], capture_output=True).returncode == 0:
                break
            shutil.rmtree(self.run_in, ignore_errors=True)
        else:
            raise WorkspaceError("the app couldn't be copied for a test run")
        self._write_files(tree, self.base)
        work = [(self.app.stack_for(path), path) for path in files]
        commands = [(stack, stack.command_for(path)) for stack, path in work if stack] or [
            (stack, stack.test) for stack in self.app.stacks]
        code, output = 0, ""
        for stack, command in dict.fromkeys((stack.name + stack.folder, command) for stack, command in commands):
            stack = next(s for s in self.app.stacks if s.name + s.folder == stack)
            done = self._sandboxed(stack, command)
            code, output = code or done.code, f"{output}{START}{command}\n{done.output}\n"
        return Outcome(code, output)

    def _sandboxed(self, stack: Stack, command: str) -> Outcome:
        programs = [shlex.split(text)[0] for text in (command, *stack.install)]
        tools = [path for name in programs if "/" not in name for path in sandbox.tool_folders(name)]
        if home := sandbox.java_home():
            inner = home.resolve()  # On a Mac, usually …/jdk-21.jdk/Contents/Home
            tools.append(inner.parent.parent if inner.parent.name == "Contents" else inner)
        rules = Rules(
            readable=(self.root,), writable=(self.run_in,), tools=(*tools, *(Path(t).expanduser() for t in self.app.tools)),
            local_network=stack.local_network, local_ports=stack.local_ports, closed_ports=self.closed_ports,
        )
        env = {"PATH": sandbox.search_path(programs), **self._env(stack)}
        if home:
            env["JAVA_HOME"] = str(home)
        if "pytest" in command:
            env |= {"PYTHONPATH": str(self.root), "PYTEST_ADDOPTS": "-p agent_pytest_errors -p no:cacheprovider"}
        return sandbox.run(self._fill(command), self.run_in / stack.folder, rules, env, self.app.timeout)

    # Reading what the agent did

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

    def _changed(self) -> list[tuple[str, str]]:
        """List (status, path) for the staged changes. A rename counts as delete and add."""
        parts = self._git("diff", "--cached", "--name-status", "--no-renames", "-z", self.base).split("\0")
        return list(zip(parts[0::2], parts[1::2]))

    def check(self, incident, report: dict, message: str) -> Check:
        """Commit the agent's work and decide whether it counts as a fix."""
        result = Check()
        self._git("reset", "--quiet", "--soft", self.base)
        self._git("add", "--all")
        changes = self._changed()
        result.files = [path for _, path in changes]
        result.new_tests = [p for s, p in changes if s == "A" and self.app.stack_for(p)]
        code = [p for p in result.files if p not in result.new_tests]
        for status, path in changes:
            if path not in result.new_tests and (PROTECTED.fullmatch(path) or self.app.stack_for(path)):
                result.problems.append(
                    f"{path} may not be changed, added or deleted. Put tests in a new test file."
                )
            elif status not in "AMD":
                result.problems.append(f"{path} has a kind of change that isn't allowed.")
        if any(line.split()[1] == "120000" for line in self._git("diff", "--cached", "--raw", self.base).splitlines()):
            result.problems.append("Links to other files may not be added.")
        if not code:
            result.problems.append("No app code was changed.")
        if not result.new_tests:
            named = " or ".join(name for stack in self.app.stacks for name in stack.test_files[:4])
            result.problems.append(f"There is no new test file that reproduces the error. Its name must be like {named}.")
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
            if any(SENSITIVE[topic].search(path) for path in code) or SENSITIVE_CODE[topic].search(edited)
        ]
        if result.problems:
            return result  # Don't run tests that could have been weakened.

        self._git(
            "-c", "user.name=coding-agent", "-c", "user.email=coding-agent@localhost",
            "commit", "--quiet", "--no-gpg-sign", "-m", message,
        )
        result.commit = self._git("rev-parse", "HEAD").strip()
        self._check_tests(result, incident, report)
        return result

    def _check_tests(self, result: Check, incident, report: dict) -> None:
        method, route = incident["method"], incident["route"]
        # The old code plus only the new tests: they must fail, and with this same error.
        before = self.tests(self.base_with(result.commit, result.new_tests), *result.new_tests)
        result.before = tail(before.output)
        if before.code == 0:
            result.problems.append("The new test passes without the fix, so it doesn't reproduce the error.")
        elif not (
            re.search(rf"\b5\d\d on {re.escape(method)} {re.escape(route)}(?!\S)", before.output)
            or shows_error(before.output, incident["error_type"], report["code_file"])
        ):
            result.problems.append(
                f"The new test fails on the old code, but its output doesn't show the server error on {method} {route}: "
                f"{incident['error_type']} in {report['code_file']}."
            )
        # Exactly what was committed: every test must pass.
        after = self.tests(result.commit)
        result.after = tail(after.output)
        if after.code:
            result.problems.append("Some tests fail with the fix in place.")
