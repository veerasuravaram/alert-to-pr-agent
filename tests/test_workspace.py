"""Uses a tiny real app, real git and the real sandbox."""

import subprocess
from pathlib import Path

import pytest

from agent import sandbox
from agent.workspace import Workspace

APP = '''import logging


def average(numbers):
    return sum(numbers) / len(numbers)


def handle(numbers):
    """Answer like a web server: a status and a body."""
    try:
        return 200, average(numbers)
    except Exception:
        logging.getLogger("app").error("500 on GET /api/average trace_id=x")
        return 500, None
'''
FIXED = APP.replace("    return sum(numbers) / len(numbers)", "    return sum(numbers) / len(numbers) if numbers else 0")
NEW_TEST = '''from server.app import handle


def test_no_numbers():
    assert handle([]) == (200, 0)
'''
FILES = {
    "server/app.py": APP,
    "server/auth.py": "LIFETIME = 12\n",
    "tests/__init__.py": "",
    "tests/test_app.py": "from server.app import handle\n\n\ndef test_average():\n    assert handle([1, 3]) == (200, 2)\n",
    "web/src/a.test.ts": 'import { expect, test } from "bun:test";\ntest("a", () => expect(1).toBe(1));\n',
    "pyproject.toml": '[project]\nname = "tiny"\nversion = "0"\nrequires-python = ">=3.12"\n'
                      'dependencies = ["pytest"]\n[tool.uv]\npackage = false\n'
                      '[tool.pytest.ini_options]\npythonpath = ["."]\n',
    ".gitignore": ".venv/\n",
}


def command(*arguments, cwd):
    subprocess.run(arguments, cwd=cwd, check=True, capture_output=True)


@pytest.fixture(scope="session")
def origin(tmp_path_factory):
    folder = tmp_path_factory.mktemp("origin")
    for name, text in FILES.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    command("uv", "lock", "--quiet", cwd=folder)
    command("git", "init", "--quiet", "--initial-branch=main", cwd=folder)
    command("git", "add", "--all", cwd=folder)
    command("git", "-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "Start", cwd=folder)
    return folder


@pytest.fixture
def workspace(origin, tmp_path):
    made = Workspace(tmp_path, str(origin), 7)
    made.prepare()
    return made


def write(workspace, files):
    for name, text in files.items():
        path = workspace.repo / name
        if text is None:
            path.unlink()
        else:
            path.write_text(text)


def check(workspace, files):
    write(workspace, files)
    return workspace.check("GET", "/api/average", "Handle no numbers")


GOOD = {"server/app.py": FIXED, "tests/test_no_numbers.py": NEW_TEST}


def test_a_good_fix_passes_and_is_committed_only_locally(workspace, origin):
    result = check(workspace, GOOD)
    assert result.problems == []
    assert result.files == ["server/app.py", "tests/test_no_numbers.py"]
    assert result.new_tests == ["tests/test_no_numbers.py"] and result.sensitive == []
    assert "1 failed" in result.before and "2 passed" in result.after
    branches = subprocess.run(["git", "branch", "--list"], cwd=origin, capture_output=True, text=True)
    assert branches.stdout.split() == ["*", "main"]


def test_a_second_attempt_replaces_the_first(workspace):
    first = check(workspace, {**GOOD, "server/app.py": APP + "\n# no real change\n"})
    assert first.problems == ["Some tests fail with the fix in place."]
    second = check(workspace, {"server/app.py": FIXED})
    assert second.passed
    log = subprocess.run(["git", "log", "--oneline"], cwd=workspace.repo, capture_output=True, text=True)
    assert len(log.stdout.splitlines()) == 2


def test_a_test_that_does_not_reproduce_the_error_is_refused(workspace):
    result = check(workspace, {**GOOD, "tests/test_no_numbers.py": "def test_nothing():\n    pass\n"})
    assert "passes without the fix" in result.problems[0]


def test_a_test_that_fails_for_another_reason_is_refused(workspace):
    wrong = "import server.app\n\n\ndef test_x():\n    assert '0' in open(server.app.__file__).read().split('else')[1]\n"
    result = check(workspace, {**GOOD, "tests/test_no_numbers.py": wrong})
    assert "not with a server error on GET /api/average" in result.problems[0]


def test_a_fix_that_breaks_an_existing_test_is_refused(workspace):
    result = check(workspace, {**GOOD, "server/app.py": APP.replace("sum(numbers) / len(numbers)", "0")})
    assert result.problems == ["Some tests fail with the fix in place."]


@pytest.mark.parametrize("name,text", [
    ("tests/test_app.py", None),
    ("tests/test_app.py", "def test_average():\n    pass\n"),
    ("tests/conftest.py", "collect_ignore = ['test_app.py']\n"),
    ("conftest.py", "collect_ignore = ['tests/test_app.py']\n"),
    ("web/src/a.test.ts", ""),
    ("pyproject.toml", FILES["pyproject.toml"] + 'addopts = "-k nothing"\n'),
    ("pytest.ini", "[pytest]\n"),
    (".gitignore", "*\n"),
])
def test_weakened_tests_are_refused_before_anything_runs(workspace, name, text):
    result = check(workspace, {**GOOD, name: text})
    assert any(problem.startswith(name) for problem in result.problems)
    assert result.commit == "" and result.after == ""


def test_a_fix_needs_both_code_and_a_test(workspace):
    assert "No app code was changed." in check(workspace, {"tests/test_no_numbers.py": NEW_TEST}).problems


def test_links_and_keys_are_refused(workspace):
    (workspace.repo / "server" / "link.py").symlink_to("/etc/hosts")
    result = check(workspace, {**GOOD, "server/auth.py": "KEY = 'glsa_abcdefgh12345678'\n"})
    assert any("Links" in problem for problem in result.problems)
    assert any("looks like a key" in problem for problem in result.problems)
    assert result.diff == ""


def test_changes_to_login_permissions_or_data_are_named(workspace):
    risky = FIXED + "\nQUERY = 'DELETE FROM sessions'\n"
    result = check(workspace, {**GOOD, "server/app.py": risky, "server/auth.py": "LIFETIME = 24\n"})
    assert result.passed and result.sensitive == ["login", "stored data"]


@pytest.mark.parametrize("code", [
    "import socket; socket.create_connection(('127.0.0.1', 3000), 2)",
    "import subprocess; subprocess.run(['/bin/ls'])",
    "import os; os.listdir(os.path.expanduser(REAL_HOME))",
    "open('server/app.py', 'a')",
])
def test_the_sandbox_blocks(workspace, code):
    code = code.replace("REAL_HOME", repr(str(Path.home())))
    python = workspace.repo / ".venv" / "bin" / "python"
    outcome = workspace._run(workspace.repo, python, "-c", code)
    assert outcome.code == 1 and "Operation not permitted" in outcome.output


def test_tests_get_no_keys_and_cannot_run_forever(workspace, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "example-claude-key")
    python = workspace.repo / ".venv" / "bin" / "python"
    assert "example-claude-key" not in workspace._run(
        workspace.repo, python, "-c", "import os; print(os.environ)").output
    monkeypatch.setattr(sandbox, "TIMEOUT", 1)
    outcome = workspace._run(workspace.repo, python, "-c", "import time; time.sleep(30)")
    assert outcome.code == -1 and "took longer" in outcome.output
