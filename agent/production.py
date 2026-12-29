"""Updates, restarts and checks the production copy of the app on this computer."""

import os
import shlex
import shutil
import signal
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from .stacks import Release


class ProductionError(Exception):
    """A step in production failed."""


class Production:
    def __init__(self, folder: Path | None, url: str, app_repo: str, release: Release | None, branch: str = "main"):
        if folder is None:
            raise ProductionError("PROD_DIR is not set")
        if release is None:
            raise ProductionError("app.toml has no [release] section, so it isn't known how to start the app")
        address = urlsplit(url)
        if address.scheme != "http" or address.hostname not in ("127.0.0.1", "localhost") or not address.port:
            raise ProductionError("PROD_URL must be on this computer, such as http://127.0.0.1:8100")
        self.folder, self.port, self.app_repo = folder.resolve(), address.port, app_repo
        self.branch = branch
        self.release, self.log = release, self.folder / release.log
        self.started: subprocess.Popen | None = None

    def _env(self) -> dict:
        """The app reads its own .env. None of the agents' keys are passed on."""
        return {name: os.environ[name] for name in ("PATH", "HOME", "LANG", "TMPDIR", "SSH_AUTH_SOCK") if name in os.environ}

    def _command(self, *arguments: str, timeout: int = 300) -> str:
        try:
            done = subprocess.run(
                arguments, cwd=self.folder, env=self._env(), capture_output=True, text=True, timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ProductionError(f"{arguments[0]} couldn't finish: {type(error).__name__}") from None
        if done.returncode:
            raise ProductionError(f"{' '.join(arguments[:2])} failed: {done.stderr.strip()[-300:]}")
        return done.stdout.strip()

    def _git(self, *arguments: str) -> str:
        return self._command("git", "-c", "core.hooksPath=/dev/null", *arguments)

    # What runs now

    def running(self) -> int | None:
        """The process that serves production. Refuse to touch any other program on that port."""
        found = subprocess.run(
            ["lsof", "-tnP", f"-iTCP:{self.port}", "-sTCP:LISTEN"], capture_output=True, text=True,
        ).stdout.split()
        if not found:
            return None
        folder = subprocess.run(
            ["lsof", "-a", "-p", found[0], "-d", "cwd", "-Fn"], capture_output=True, text=True,
        ).stdout
        if len(set(found)) != 1 or not any(
            line == f"n{self.folder}" or line.startswith(f"n{self.folder}/") for line in folder.splitlines()
        ):
            raise ProductionError(f"port {self.port} is used by another program")
        return int(found[0])

    def ready(self) -> str:
        """Check that a release can start. Return the version to go back to."""
        if not (self.folder / ".git").exists():
            raise ProductionError(f"{self.folder} is not a git copy of the app")
        if self._git("status", "--porcelain"):
            raise ProductionError(f"{self.folder} has changes that aren't in git")
        self.running()
        self.check(tries=1)
        return self._git("rev-parse", "HEAD")

    # Steps

    def stop(self) -> None:
        process, self.started = self.running(), None
        if process is None:
            return
        for signal_to_send in (signal.SIGINT, signal.SIGTERM):
            os.kill(process, signal_to_send)
            for _ in range(50):
                if self.running() is None:
                    return
                time.sleep(0.2)
        raise ProductionError("the app didn't stop")

    def back_up(self) -> Path:
        """Copy the data while the app is stopped, so that the copy is complete."""
        target = self.folder / self.release.backups / f"{datetime.now():%Y%m%d-%H%M%S-%f}"
        target.mkdir(parents=True, mode=0o700)
        self._copy_data(self.folder, target)
        self._data_command(self.release.backup, target)
        return target

    def restore(self, backup: Path) -> None:
        """Put a backup back, and keep the newer data beside it."""
        self._copy_data(self.folder, Path(f"{backup}-replaced"))
        self._copy_data(backup, self.folder)
        self._data_command(self.release.restore, backup)

    def _data_command(self, command: str, backup: Path) -> None:
        if command:
            self._command(*(word.replace("{backup}", str(backup)) for word in shlex.split(command)), timeout=3600)

    def _copy_data(self, source: Path, target: Path) -> None:
        for name in self.release.data:
            old, new = source / name, target / name
            new.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if old.is_dir():
                shutil.copytree(old, new, dirs_exist_ok=True)
            elif old.is_file():
                copy = new.with_name(f"{new.name}.new")
                copy.unlink(missing_ok=True)
                if _is_sqlite(old):  # This also saves changes that are still in the files beside it.
                    with closing(sqlite3.connect(old)) as db, closing(sqlite3.connect(copy)) as saved:
                        db.backup(saved)
                    for extra in ("-wal", "-shm"):
                        new.with_name(new.name + extra).unlink(missing_ok=True)
                else:
                    shutil.copy2(old, copy)
                os.chmod(copy, 0o600)
                copy.replace(new)

    def fetch(self, commit: str) -> str:
        """Get a version from the app's repo, and return the ID of its exact contents."""
        self._git("fetch", "--quiet", self.app_repo, f"refs/heads/{self.branch}")
        self._git("merge-base", "--is-ancestor", commit, "FETCH_HEAD")
        return self._git("rev-parse", f"{commit}^{{tree}}")

    def use(self, commit: str) -> None:
        """Switch the files to a version. Files that git doesn't track, such as data, stay."""
        self._git("reset", "--quiet", "--hard", commit)
        for command in self.release.build:
            self._command(*shlex.split(command), timeout=1800)

    def start(self) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "a") as log:
            self.started = subprocess.Popen(
                shlex.split(self.release.start), cwd=self.folder,
                env=self._env(), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                start_new_session=True,  # It keeps running when the agents stop.
            )

    def _status(self, path: str) -> int:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(f"http://127.0.0.1:{self.port}{path}", timeout=5) as answer:
                return answer.status
        except urllib.error.HTTPError as error:
            return error.code
        except OSError:
            return 0

    def check(self, tries: int = 60) -> None:
        """Each address in app.toml must give the expected status."""
        wanted = self.release.checks
        for attempt in range(tries):
            if attempt:
                time.sleep(0.5)
            if self.started and self.started.poll() is not None:
                raise ProductionError("the app stopped by itself right after it started")
            wrong = {path: code for path, wish in wanted.items() if (code := self._status(path)) != wish}
            if not wrong and self.running():
                return
        shown = ", ".join(f"{path} gave {code or 'no answer'}" for path, code in wrong.items())
        raise ProductionError(f"the app isn't working: {shown or 'no process is running'}")


def _is_sqlite(path: Path) -> bool:
    with open(path, "rb") as file:
        return file.read(16) == b"SQLite format 3\0"
