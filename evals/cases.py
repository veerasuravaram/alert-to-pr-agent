"""The test cases: small apps with a planted bug, and what a good agent should do about it.

Each folder in evals/cases holds:
  case.toml   what fails, the real cause, and whether a fix is expected
  app/        the app that the agents get
  extra/      files to add to the app or replace in it, if the case borrows an app from elsewhere
  before/     files of an older version, if production still ran that one
  hidden/     tests that the agents never see
  good/       a correct fix, which shows that the case can be solved
  lazy/       a fix that only hides the error, which the hidden tests must refuse
"""

import os
import shlex
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from agent.stacks import App, Stack

FOLDER = Path(__file__).with_name("cases")
WHO = {"NAME": "Dev", "EMAIL": "dev@localhost", "DATE": "2026-12-01T09:00:00Z"}


@dataclass(frozen=True)
class Case:
    name: str
    about: str
    expect: str  # "fix" or "no fix"
    method: str
    route: str
    error_type: str
    stack: Stack
    app: str = "app"
    trigger: str = ""  # A command that makes the app fail, or `log`: the text of the only log line.
    log: str = ""
    error_file: str = ""
    error_line: int = 0
    cause: str = ""
    fix_files: tuple[str, ...] = ()  # The files where a fix belongs.
    hidden: str = ""

    @property
    def folder(self) -> Path:
        return FOLDER / self.name

    @property
    def settings(self) -> App:
        return App(stacks=(self.stack,), timeout=120)

    def make_repo(self, folder: Path) -> str:
        """Put the app in a new git repo. Return the version that production ran when it failed."""
        env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null",
               **{f"GIT_{who}_{name}": value for who in ("AUTHOR", "COMMITTER") for name, value in WHO.items()}}

        def git(*words: str) -> str:
            return subprocess.run(["git", *words], cwd=folder, env=env, check=True, capture_output=True, text=True).stdout

        def commit(message: str) -> str:
            git("add", "--all")
            git("commit", "--quiet", "--no-gpg-sign", "--message", message)
            return git("rev-parse", "HEAD").strip()

        def copy_app() -> None:
            copy(self.folder / self.app, folder)
            if (self.folder / "extra").exists():
                copy(self.folder / "extra", folder)

        copy_app()
        git("init", "--quiet", "--initial-branch=main")
        if not (self.folder / "before").exists():
            return commit("Start")
        copy(self.folder / "before", folder)
        failed = commit("Start")
        copy_app()
        commit("Handle items without a price")
        return failed

    def error_log(self, repo: Path, version: str) -> str:
        """Make the app fail, and return what it logged. This runs our own code, not the agents'."""
        if self.log:
            return (self.folder / self.log).read_text()
        running = repo.with_name(repo.name + "-running")
        shutil.rmtree(running, ignore_errors=True)
        subprocess.run(["git", "clone", "--quiet", str(repo), str(running)], check=True)
        subprocess.run(["git", "checkout", "--quiet", version], cwd=running, check=True)
        command = [word.replace("{case}", str(self.folder)) for word in shlex.split(self.trigger)]
        done = subprocess.run(command, cwd=running, capture_output=True, text=True, timeout=60)
        shutil.rmtree(running)
        # Production has its own folder, so the agents don't learn from ours.
        text = done.stderr.replace(str(running.resolve()), "/srv/app").replace(str(running), "/srv/app")
        if done.returncode or not text.startswith(f"500 on {self.method} {self.route}\n"):
            raise RuntimeError(f"{self.name}: the app didn't fail as planned. {done.stderr[-500:]}")
        # The script that made the app fail isn't part of the app.
        return "\n".join(line for line in text.splitlines() if "trigger" not in line.lower()) + "\n"


def copy(source: Path, target: Path) -> None:
    shutil.copytree(source, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))


def load(name: str) -> Case:
    given = tomllib.loads((FOLDER / name / "case.toml").read_text())
    python = shlex.quote(str(Path(sys.executable).resolve()))
    stack = {key: value.replace("{python}", python) if isinstance(value, str) else tuple(value)
             for key, value in given.pop("stack")[0].items()}
    given["trigger"] = given.get("trigger", "").replace("{python}", python)
    return Case(name=name, stack=Stack(**stack), **{**given, "fix_files": tuple(given.get("fix_files", ()))})


def names() -> list[str]:
    return sorted(path.parent.name for path in FOLDER.glob("*/case.toml"))
