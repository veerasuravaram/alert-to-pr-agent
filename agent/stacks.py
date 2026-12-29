"""How to install and test an app, whatever it is built with.

The commands come from app.toml if you wrote one. Otherwise they are worked out from the app's
own files. The AI never chooses them.
"""

import json
import re
import shlex
import tomllib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath


class StackError(Exception):
    """It isn't clear how to install or test the app."""


@dataclass(frozen=True)
class Stack:
    """One part of an app that is tested with one tool.

    Commands can use {file}, {dir}, {name} (the file without its ending) and {cache}. They are
    run without a shell, in `folder`.
    """
    name: str
    test: str
    test_one: str
    test_files: tuple[str, ...]  # Such as **/*_test.go
    install: tuple[str, ...] = ()
    folder: str = ""
    env: dict = field(default_factory=dict)
    local_network: bool = False  # Its tests start a server on this computer.
    local_ports: tuple[int, ...] = ()  # The fixed ports those servers use, if any.

    def owns(self, path: str) -> bool:
        """Is this the path of one of its test files? Only plain names are accepted."""
        if not re.fullmatch(r"(?:[\w@+][\w@+.-]*/)*[\w@+][\w@+.-]*", path):
            return False
        inside = PurePosixPath(path)
        if self.folder:
            if not inside.is_relative_to(self.folder):
                return False
            inside = inside.relative_to(self.folder)
        return any(re.fullmatch(_pattern(glob), str(inside)) for glob in self.test_files)

    def command_for(self, path: str) -> str:
        inside = PurePosixPath(path)
        if self.folder:
            inside = inside.relative_to(self.folder)
        return (self.test_one.replace("{file}", str(inside)).replace("{dir}", str(inside.parent))
                .replace("{name}", inside.name.split(".")[0]))


@dataclass(frozen=True)
class Release:
    """How the production copy is built, started, backed up and checked."""
    start: str
    build: tuple[str, ...] = ()
    data: tuple[str, ...] = ()  # Files and folders to back up.
    backups: str = "data/backups"
    log: str = "data/server.log"
    backup: str = ""  # A command, for data that isn't in files. It can use {backup}, a folder.
    restore: str = ""
    checks: dict = field(default_factory=lambda: {"/": 200})


@dataclass(frozen=True)
class App:
    stacks: tuple[Stack, ...] = ()
    branch: str = "main"  # Fixes start from this branch and go back into it.
    timeout: int = 300  # Seconds for one test command
    tools: tuple[str, ...] = ()  # More folders with programs that the tests need.
    release: Release | None = None

    def stack_for(self, path: str) -> Stack | None:
        return next((stack for stack in self.stacks if stack.owns(path)), None)

    def describe(self) -> str:
        lines = ["How this app is tested:"]
        for stack in self.stacks:
            where = f" in {stack.folder}/" if stack.folder else ""
            lines.append(f"- {stack.name}{where}: {stack.test}. Test files are named like {', '.join(stack.test_files)}")
        return "\n".join(lines)


def _pattern(glob: str) -> str:
    parts = re.split(r"(\*\*/|\*)", glob)
    return "".join({"**/": "(?:[^/]+/)*", "*": "[^/]*"}.get(part, re.escape(part)) for part in parts)


# Your own settings

def read(path: Path) -> App | None:
    """Read app.toml. A mistake in it stops the program."""
    if not path.is_file():
        return None
    try:
        given = tomllib.loads(path.read_text())
        stacks = tuple(
            Stack(**{"name": "tests", **part, "test_files": _list(part["test_files"]), "install": _list(part.get("install", ())),
                     "local_ports": tuple(part.get("local_ports", ()))})
            for part in given.pop("stack", [])
        )
        release = given.pop("release", None)
        if release is not None:
            release = Release(**{**release, "build": _list(release.get("build", ())), "data": _list(release.get("data", ()))})
            for name in (*release.data, release.backups, release.log):
                if PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts:
                    raise ValueError(f"{name} must be inside the app's folder")
            if any(PurePosixPath(release.backups).is_relative_to(name) for name in release.data):
                raise ValueError("backups can't be inside a folder that is backed up")
        app = App(stacks=stacks, release=release, **{**given, "tools": _list(given.get("tools", ()))})
        if type(app.timeout) is not int or app.timeout < 1:
            raise ValueError("timeout must be a whole number of seconds")
        if not re.fullmatch(r"\w[\w.-]*(?:/\w[\w.-]*)*", app.branch) or app.branch.startswith("fix/incident-"):
            raise ValueError("branch isn't a usable branch name")
        for stack in stacks:
            if not all(type(port) is int and 0 < port < 65536 for port in stack.local_ports):
                raise ValueError("local_ports must be port numbers")
            for command in (*stack.install, stack.test, stack.test_one):
                shlex.split(command)
        return app
    except (OSError, tomllib.TOMLDecodeError, TypeError, KeyError, ValueError) as error:
        raise StackError(f"{path.name} has a mistake: {error}") from None


def _list(value) -> tuple[str, ...]:
    return (value,) if isinstance(value, str) else tuple(value)


# Working it out from the app's files

def detect(folder: Path, files: list[str]) -> tuple[Stack, ...]:
    """Look in the app's main folder, then in folders up to two levels down."""
    found = _stacks_in(folder, files, "")
    if not found:
        folders = sorted({str(parent) for path in files for parent in PurePosixPath(path).parents
                          if str(parent) != "." and len(parent.parts) <= 2})
        for inside in folders:
            if not any(PurePosixPath(inside).is_relative_to(stack.folder) for stack in found):
                found += _stacks_in(folder, files, inside)
    if not found:
        raise StackError("it isn't clear how to test this app. Describe it in app.toml, as shown in app.example.toml")
    return tuple(found)


def _stacks_in(root: Path, files: list[str], folder: str) -> list[Stack]:
    prefix = f"{folder}/" if folder else ""
    own = [path.removeprefix(prefix) for path in files if path.startswith(prefix)]
    here = {path for path in own if "/" not in path}
    base = root / folder
    found = [make(base, here, own) for make in (_python, _javascript, _go, _java, _ruby, _php, _dotnet, _rust)]
    return [Stack(**{"folder": folder, **values}) for values in found if values]


def _text(folder: Path, *names: str) -> str:
    return "\n".join((folder / name).read_text(errors="replace") for name in names if (folder / name).is_file())


def _python(folder, here, own):
    if not here & {"pyproject.toml", "requirements.txt", "setup.py", "manage.py"}:
        return None
    python = ".venv/bin/python"
    if "uv.lock" in here:
        install = ("uv sync --quiet --frozen --compile-bytecode",)
    elif "poetry.lock" in here:
        install = ("poetry install --quiet --no-interaction",)
    else:
        lists = sorted(name for name in here if re.fullmatch(r"requirements[\w.-]*\.txt", name))
        wanted = " ".join(f"-r {name}" for name in lists) or "-e ."
        install = ("python3 -m venv .venv", f"{python} -m pip install --quiet {wanted}")
    values = {"name": "Python", "install": install, "env": {"POETRY_VIRTUALENVS_IN_PROJECT": "true"},
              "test_files": ("**/test_*.py", "**/*_test.py")}
    if "pytest" in _text(folder, *here & {"pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini", "uv.lock", "poetry.lock"},
                         *[name for name in here if name.startswith("requirements")]):
        return {**values, "test": f"{python} -m pytest -q", "test_one": f"{python} -m pytest -q {{file}}"}
    if "manage.py" in here:
        return {**values, "test": f"{python} manage.py test", "test_one": f"{python} manage.py test {{dir}} -p {{name}}.py"}
    return {**values, "test": f"{python} -m unittest discover", "test_one": f"{python} -m unittest {{file}}"}


JS = ("js", "jsx", "ts", "tsx", "mjs", "cjs", "mts", "cts")
JS_TESTS = tuple(f"**/*.{kind}.{end}" for kind in ("test", "spec") for end in JS) + tuple(
    f"**/{name}/**/*.{end}" for name in ("__tests__", "test") for end in JS)


def _javascript(folder, here, own):
    if "package.json" not in here:
        return None
    try:
        package = json.loads(_text(folder, "package.json"))
    except ValueError:
        raise StackError("package.json can't be read") from None
    script = (package.get("scripts") or {}).get("test", "")
    needs = {**(package.get("dependencies") or {}), **(package.get("devDependencies") or {})}
    if not script or "no test specified" in script:
        return None
    manager, install = "npm", "npm ci --no-audit --no-fund"
    if "pnpm-lock.yaml" in here:
        manager, install = "pnpm", "pnpm install --frozen-lockfile"
    elif "yarn.lock" in here:
        manager = "yarn"
        install = "yarn install --immutable" if ".yarnrc.yml" in here else "yarn install --frozen-lockfile"
    elif here & {"bun.lock", "bun.lockb"}:
        manager, install = "bun run", "bun install --frozen-lockfile"
    elif "package-lock.json" not in here:
        install = "npm install --no-audit --no-fund" if needs else ""
    values = {"name": "JavaScript", "install": (install,) if install else (), "test": f"{manager} test",
              "test_files": JS_TESTS, "local_network": True}
    local = "node_modules/.bin/"
    for tool, one in (("vitest", f"{local}vitest run {{file}}"), ("jest", f"{local}jest --runTestsByPath {{file}}"),
                      ("mocha", f"{local}mocha {{file}}")):
        if tool in script or tool in needs:
            return {**values, "test_one": one}
    if "bun test" in script:
        # Only its own test files: the script may also start another language's tests.
        tests = [path for path in own if re.search(r"\.(?:test|spec)\.\w+$", path)]
        folders = sorted({f"./{path.split('/')[0]}" for path in tests})
        if not folders:
            return None
        return {**values, "test": f"bun test {' '.join(folders)}", "test_one": "bun test ./{file}"}
    if "node" in script and "--test" in script:
        return {**values, "test_one": "node --test {file}"}
    raise StackError("package.json has a test script, but it isn't clear how to run one file. Describe it in app.toml")


def _go(folder, here, own):
    if "go.mod" not in here:
        return None
    return {"name": "Go", "install": ("go mod download", "go test -run ^$ ./..."),
            "test": "go test ./...", "test_one": "go test ./{dir}", "test_files": ("**/*_test.go",),
            "env": {"GOCACHE": "{cache}/go-build", "GOMODCACHE": "{cache}/go-mod", "GOFLAGS": "-modcacherw"},
            "local_network": True}


JVM_TESTS = tuple(f"**/src/test/**/*{kind}.{end}" for kind in ("Test", "Tests", "IT") for end in ("java", "kt", "scala", "groovy"))


def _java(folder, here, own):
    # Running the tests once is the only sure way to fetch everything they need.
    if "pom.xml" in here:
        tool = "./mvnw" if "mvnw" in here else "mvn"
        every = f"{tool} -B -ntp -Dmaven.repo.local={{cache}}/m2 -Dstyle.color=never"
        return {"name": "Java with Maven", "install": (f"{every} test",), "test": f"{every} -o test",
                "test_one": f"{every} -o test -Dtest={{name}} -Dsurefire.failIfNoSpecifiedTests=false",
                "test_files": JVM_TESTS, "local_network": True}
    if here & {"build.gradle", "build.gradle.kts"}:
        tool = "./gradlew" if "gradlew" in here else "gradle"
        every = f"{tool} --no-daemon --console=plain"
        return {"name": "Java with Gradle", "install": (f"{every} test",), "test": f"{every} --offline test",
                "test_one": f"{every} --offline test --tests *{{name}}", "test_files": JVM_TESTS,
                "env": {"GRADLE_USER_HOME": "{cache}/gradle"}, "local_network": True}
    return None


def _ruby(folder, here, own):
    if "Gemfile" not in here:
        return None
    values = {"name": "Ruby", "install": ("bundle install --quiet",), "env": {"BUNDLE_PATH": "{cache}/bundle", "RAILS_ENV": "test"},
              "local_network": True}
    if any(path.startswith("spec/") for path in own):
        return {**values, "test": "bundle exec rspec", "test_one": "bundle exec rspec {file}", "test_files": ("**/*_spec.rb",)}
    if "bin/rails" in own:
        return {**values, "test": "bundle exec rails test", "test_one": "bundle exec rails test {file}", "test_files": ("**/*_test.rb",)}
    return {**values, "test": "bundle exec rake test", "test_one": "bundle exec ruby -Itest -Ilib {file}",
            "test_files": ("**/*_test.rb", "**/test_*.rb")}


def _php(folder, here, own):
    if "composer.json" not in here:
        return None
    return {"name": "PHP", "install": ("composer install --quiet --no-interaction",), "test": "php vendor/bin/phpunit",
            "test_one": "php vendor/bin/phpunit {file}", "test_files": ("**/*Test.php",),
            "env": {"COMPOSER_HOME": "{cache}/composer"}}


def _dotnet(folder, here, own):
    if not any(path.endswith((".sln", ".slnx", ".csproj", ".fsproj")) for path in here):
        return None
    return {"name": ".NET", "install": ("dotnet build --nologo",), "test": "dotnet test --nologo --no-restore",
            "test_one": "dotnet test --nologo --no-restore --filter FullyQualifiedName~{name}",
            "test_files": ("**/*Test.cs", "**/*Tests.cs", "**/*Test.fs", "**/*Tests.fs"),
            "env": {"NUGET_PACKAGES": "{cache}/nuget", "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"},
            "local_network": True}


def _rust(folder, here, own):
    if "Cargo.toml" not in here:
        return None
    return {"name": "Rust", "install": ("cargo test --no-run",), "test": "cargo test --offline",
            "test_one": "cargo test --offline --test {name}", "test_files": ("tests/*.rs", "**/tests/*.rs"),
            "env": {"CARGO_HOME": "{cache}/cargo"}, "local_network": True}
