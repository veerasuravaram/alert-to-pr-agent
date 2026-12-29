"""Runs the app's tests in a macOS sandbox, because an AI wrote part of what they run.

Everything a test starts is in the same sandbox. It has no network, except between programs on this
computer that a test started itself. It can only change a throwaway copy of the app, and it can't
read your home folder, apart from the app copy and the tools that the tests use.
"""

import os
import shlex
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

UV_PYTHON = Path.home() / ".local" / "share" / "uv" / "python"
SHARED = [Path(p) for p in (
    "/opt/homebrew", "/usr/local", "/Library/Java", "/Library/Frameworks", "/Library/Developer",
    "/Applications/Xcode.app", "/System/Library/Frameworks", "/usr/libexec/java_home",
)]
# Small standard programs that build and test tools start.
SYSTEM = ["/bin", *(f"/usr/bin/{name}" for name in (
    "ar", "arch", "awk", "basename", "cc", "c++", "clang", "clang++", "cut", "dirname", "env", "find", "git", "grep",
    "head", "id", "install_name_tool", "java", "javac", "ld", "make", "mktemp", "nm", "ranlib", "readlink", "ruby", "sed", "sort", "strip",
    "sw_vers", "tail", "tar", "touch", "tr", "true", "uname", "uniq", "wc", "which", "xargs", "xcode-select", "xcrun",
)), "/usr/sbin/sysctl"]
PICKED_PORTS = range(49152, 65536)  # macOS picks one of these for a server that doesn't ask for a fixed port.
# These could ask the system to start something outside the sandbox.
NEVER = ["/bin/launchctl", "/usr/bin/open", "/usr/bin/osascript"]


@dataclass(frozen=True)
class Outcome:
    code: int
    output: str


@dataclass(frozen=True)
class Rules:
    readable: tuple[Path, ...]
    writable: tuple[Path, ...]
    tools: tuple[Path, ...] = ()  # Folders and files of programs.
    local_network: bool = False
    local_ports: tuple[int, ...] = ()  # More ports that tests may use, besides the ones the system picks.
    closed_ports: tuple[int, ...] = ()  # Production and Grafana stay out of reach.


def _quoted(path) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _paths(paths) -> str:
    return " ".join(f"(subpath {_quoted(path)})" for path in paths)


def profile(rules: Rules) -> str:
    home = _quoted(Path.home().resolve())
    network = ""
    if rules.local_network:
        # Each open port must be listed. A rule for all of this computer's ports can't be combined
        # with a closed port: macOS then ignores the closed one. Reading the list takes some seconds.
        ports = [port for port in (*rules.local_ports, *PICKED_PORTS) if port not in rules.closed_ports]
        network = '(allow network-bind (local ip "*:*"))\n(allow network-inbound (local ip "*:*"))\n' + "\n".join(
            f"(allow network-outbound {' '.join(f'(remote ip "localhost:{port}")' for port in ports[start:start + 500])})"
            for start in range(0, len(ports), 500))
    return f"""(version 1)
(allow default)
(deny network*)
{network}
(deny appleevent-send)
(deny lsopen)
(deny process-exec*)
(allow process-exec* {_paths([*SYSTEM, *SHARED, UV_PYTHON, *rules.tools, *rules.readable, *rules.writable])})
(deny process-exec* {_paths(NEVER)})
(deny file-read* (subpath {home}))
(allow file-read-metadata (subpath {home}))
(allow file-read* {_paths([UV_PYTHON, *rules.tools, *rules.readable, *rules.writable])})
(deny file-write*)
(allow file-write* {_paths(rules.writable)} (literal "/dev/null") (literal "/dev/dtracehelper") (literal "/dev/tty"))
"""


def tool_folders(program: str) -> list[Path]:
    """What a program needs to run, without opening the rest of a folder such as ~/.cargo."""
    found = shutil.which(program)
    if not found:
        return []
    paths = []
    for path in {Path(found), Path(found).resolve()}:
        if path.parent.name != "bin" or path.parent.parent in (Path("/"), Path("/usr"), Path.home(), Path.home() / ".local"):
            paths.append(path)
        else:
            paths += [path.parent.parent / name for name in ("bin", "lib", "libexec", "share", "include", "toolchains")]
    return paths


def java_home() -> Path | None:
    """Where Java is installed. It can be inside the home folder, and /usr/bin/java only passes work on to it."""
    named = os.environ.get("JAVA_HOME")
    if not named and Path("/usr/libexec/java_home").exists():
        done = subprocess.run(["/usr/libexec/java_home"], capture_output=True, text=True, timeout=30)
        named = done.stdout.strip() if done.returncode == 0 else ""
    # Only a folder that really holds Java is opened to the tests.
    return Path(named) if named and (Path(named) / "bin" / "java").is_file() else None


def search_path(programs: list[str]) -> str:
    folders = [str(Path(found).parent) for program in programs if (found := shutil.which(program))]
    return ":".join(dict.fromkeys([*folders, "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]))


def run(command: str, cwd: Path, rules: Rules, env: dict, timeout: int) -> Outcome:
    if not shutil.which("sandbox-exec"):
        raise RuntimeError("macOS sandbox-exec is missing, so tests can't be run safely.")
    words = shlex.split(command)
    if "/" not in words[0]:
        found = shutil.which(words[0])
        if not found:
            return Outcome(127, f"{words[0]} is not installed on this computer.")
        words[0] = found
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
        scratch = Path(temporary).resolve()
        rules = Rules(
            tuple(p.resolve() for p in rules.readable), (scratch, *(p.resolve() for p in rules.writable)),
            tuple(p.resolve() for p in rules.tools), rules.local_network, rules.local_ports, rules.closed_ports,
        )
        # A fresh environment: none of your keys are passed in.
        given = {
            "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "CI": "true", "NO_COLOR": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            # Java and .NET reach their own servers through an IPv6 address that macOS doesn't count as local.
            "JAVA_TOOL_OPTIONS": "-Djava.net.preferIPv4Stack=true", "DOTNET_SYSTEM_NET_DISABLEIPV6": "1",
            **env, "HOME": str(scratch), "TMPDIR": str(scratch),
        }
        process = subprocess.Popen(
            ["sandbox-exec", "-p", profile(rules), *words], cwd=cwd, env=given, text=True, errors="replace",
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            output, _ = process.communicate(timeout=timeout + (30 if rules.local_network else 0))
            code = process.returncode
        except subprocess.TimeoutExpired:
            code = -1
            _stop(process)
            output, _ = process.communicate()
            output += f"\nStopped: the tests took longer than {timeout} seconds."
        _stop(process)  # Servers that a test left behind.
        return Outcome(code, output)


def _stop(process) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
