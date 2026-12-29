"""Runs the app's tests in a macOS sandbox, because an AI wrote part of what they run.

Inside it there is no network, no way to start other programs, no way to change files
outside a temporary folder, and nothing to read in the home folder except the app copy.
"""

import os
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

TIMEOUT = 300  # Seconds. The suite takes about 5, but the computer may be busy.
UV_PYTHON = Path.home() / ".local" / "share" / "uv" / "python"


@dataclass(frozen=True)
class Outcome:
    code: int
    output: str


def _quoted(path: Path) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def profile(readable: list[Path], writable: Path, programs: list[Path]) -> str:
    read = " ".join(f"(subpath {_quoted(path)})" for path in [*readable, writable, UV_PYTHON])
    run = " ".join(f"(subpath {_quoted(path)})" for path in [*programs, UV_PYTHON])
    return f"""(version 1)
(allow default)
(deny network*)
(deny appleevent-send)
(deny lsopen)
(deny process-exec*)
(allow process-exec* {run})
(deny file-read* (subpath {_quoted(Path.home().resolve())}))
(allow file-read-metadata (subpath {_quoted(Path.home().resolve())}))
(allow file-read* {read})
(deny file-write*)
(allow file-write* (subpath {_quoted(writable)}) (literal "/dev/null"))
"""


def run(command: list[str], cwd: Path, readable: list[Path], programs: list[Path]) -> Outcome:
    if not shutil.which("sandbox-exec"):
        raise RuntimeError("macOS sandbox-exec is missing, so tests can't be run safely.")
    with tempfile.TemporaryDirectory() as temporary:
        scratch = Path(temporary).resolve()
        rules = profile([path.resolve() for path in readable], scratch, [p.resolve() for p in programs])
        # A fresh environment: none of your keys are passed in.
        env = {
            "PATH": "/usr/bin:/bin", "HOME": str(scratch), "TMPDIR": str(scratch),
            "LANG": "en_US.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
        }
        process = subprocess.Popen(
            ["sandbox-exec", "-p", rules, *command], cwd=cwd, env=env, text=True, errors="replace",
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            output, _ = process.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            output, _ = process.communicate()
            return Outcome(-1, output + f"\nStopped: the tests took longer than {TIMEOUT} seconds.")
        return Outcome(process.returncode, output)
