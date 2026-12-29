"""Updates, restarts and checks the production copy of the app on this computer."""

import os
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


class ProductionError(Exception):
    """A step in production failed."""


class Production:
    def __init__(self, folder: Path | None, url: str, app_repo: str):
        if folder is None:
            raise ProductionError("PROD_DIR is not set")
        address = urlsplit(url)
        if address.scheme != "http" or address.hostname not in ("127.0.0.1", "localhost") or not address.port:
            raise ProductionError("PROD_URL must be on this computer, such as http://127.0.0.1:8100")
        self.folder, self.port, self.app_repo = folder.resolve(), address.port, app_repo
        self.data = self.folder / "data"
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
        if len(set(found)) != 1 or f"n{self.folder}" not in folder.splitlines():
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
        target = self.data / "backups" / f"{datetime.now():%Y%m%d-%H%M%S-%f}"
        target.mkdir(parents=True, mode=0o700)
        self._copy_data(self.data, target)
        return target

    def restore(self, backup: Path) -> None:
        """Put a backup back, and keep the newer data beside it."""
        self._copy_data(self.data, Path(f"{backup}-replaced"))
        for extra in ("app.db-wal", "app.db-shm"):
            (self.data / extra).unlink(missing_ok=True)
        self._copy_data(backup, self.data)

    @staticmethod
    def _copy_data(source: Path, target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        if (source / "app.db").exists():
            copy = target / "app.db.new"
            copy.unlink(missing_ok=True)
            with closing(sqlite3.connect(source / "app.db")) as old, closing(sqlite3.connect(copy)) as new:
                old.backup(new)
            os.chmod(copy, 0o600)
            copy.replace(target / "app.db")
        if (source / "uploads").is_dir():
            shutil.copytree(source / "uploads", target / "uploads", dirs_exist_ok=True)

    def fetch(self, commit: str) -> str:
        """Get a version from the app's repo, and return the ID of its exact contents."""
        self._git("fetch", "--quiet", self.app_repo, "refs/heads/main")
        self._git("merge-base", "--is-ancestor", commit, "FETCH_HEAD")
        return self._git("rev-parse", f"{commit}^{{tree}}")

    def use(self, commit: str) -> None:
        """Switch the files to a version. Files that git doesn't track, such as data, stay."""
        self._git("reset", "--quiet", "--hard", commit)
        self._command("uv", "sync", "--quiet", "--frozen", "--no-dev")
        self._command("bun", "run", "build")

    def start(self) -> None:
        self.data.mkdir(exist_ok=True)
        with open(self.data / "server.log", "a") as log:
            self.started = subprocess.Popen(
                [str(self.folder / ".venv" / "bin" / "python"), "-m", "server"], cwd=self.folder,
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
        """The app must serve its page and script, reach its database, and refuse visitors."""
        wanted = {"/": 200, "/static/main.js": 200, "/api/items": 401}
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
