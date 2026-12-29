"""Apps built with different technologies. The ones with a program on this computer really run."""

import shutil
import socket
import subprocess
from dataclasses import replace

import pytest

from agent import stacks
from agent.config import ROOT, ConfigError, Settings
from agent.errors import names_line, shows_error, summary
from agent.report import doubts
from agent.sandbox import tool_folders
from agent.stacks import Stack, StackError
from agent.workspace import PROTECTED, Workspace, WorkspaceError

from .test_deeper import commit
from .test_devops import REPORT
from .test_workspace import command

# What each kind of app is recognised by, one of its test files, and how that file is run.
KINDS = [
    ({"pyproject.toml": "pytest", "uv.lock": ""}, "tests/test_a.py", ".venv/bin/python -m pytest -q tests/test_a.py"),
    ({"requirements.txt": "flask\npytest"}, "tests/test_a.py", ".venv/bin/python -m pytest -q tests/test_a.py"),
    ({"manage.py": "", "requirements.txt": "django"}, "shop/tests/test_a.py", ".venv/bin/python manage.py test shop/tests -p test_a.py"),
    ({"package.json": '{"scripts": {"test": "jest"}}', "package-lock.json": ""}, "src/a.test.js", "node_modules/.bin/jest --runTestsByPath src/a.test.js"),
    ({"package.json": '{"scripts": {"test": "vitest run"}}', "pnpm-lock.yaml": ""}, "src/a.spec.ts", "node_modules/.bin/vitest run src/a.spec.ts"),
    ({"package.json": '{"scripts": {"test": "mocha"}}'}, "test/a.js", "node_modules/.bin/mocha test/a.js"),
    ({"package.json": '{"scripts": {"test": "node --test"}}'}, "test/a.mjs", "node --test test/a.mjs"),
    ({"package.json": '{"scripts": {"test": "bun test"}}', "src/b.test.ts": ""}, "src/a.test.ts", "bun test ./src/a.test.ts"),
    ({"go.mod": ""}, "internal/api/a_test.go", "go test ./internal/api"),
    ({"pom.xml": ""}, "src/test/java/shop/OrdersTest.java", "mvn -B -ntp -Dmaven.repo.local={cache}/m2 -Dstyle.color=never -o test -Dtest=OrdersTest -Dsurefire.failIfNoSpecifiedTests=false"),
    ({"build.gradle.kts": "", "gradlew": ""}, "src/test/kotlin/OrdersTest.kt", "./gradlew --no-daemon --console=plain --offline test --tests *OrdersTest"),
    ({"Gemfile": "", "spec/a_spec.rb": ""}, "spec/orders_spec.rb", "bundle exec rspec spec/orders_spec.rb"),
    ({"Gemfile": "", "bin/rails": ""}, "test/models/order_test.rb", "bundle exec rails test test/models/order_test.rb"),
    ({"composer.json": ""}, "tests/OrdersTest.php", "php vendor/bin/phpunit tests/OrdersTest.php"),
    ({"shop.sln": ""}, "Shop.Tests/OrdersTests.cs", "dotnet test --nologo --no-restore --filter FullyQualifiedName~OrdersTests"),
    ({"Cargo.toml": ""}, "tests/orders.rs", "cargo test --offline --test orders"),
]


def put(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)
    return list(files)


@pytest.mark.parametrize("files,test,wanted", KINDS, ids=[test for _, test, _ in KINDS])
@pytest.mark.parametrize("inside", ["", "services/api/"])
def test_each_kind_of_app_is_recognised(tmp_path, files, test, wanted, inside):
    names = put(tmp_path, {inside + name: text for name, text in files.items()})
    [stack] = stacks.detect(tmp_path, names)
    assert stack.folder == inside.rstrip("/") and stack.owns(inside + test)
    assert stack.command_for(inside + test) == wanted
    assert PROTECTED.fullmatch(inside + test)  # Once it exists, it can't be changed.


def test_an_app_can_have_several_parts(tmp_path):
    names = put(tmp_path, {"api/go.mod": "", "web/package.json": '{"scripts": {"test": "jest"}}', "docs/a.md": ""})
    assert [(s.name, s.folder) for s in stacks.detect(tmp_path, names)] == [("Go", "api"), ("JavaScript", "web")]


@pytest.mark.parametrize("files", [
    {"main.zig": ""}, {"package.json": '{"scripts": {"test": "echo no test specified"}}'},
    {"package.json": '{"scripts": {"test": "./check-everything"}}'},
])
def test_an_unknown_app_asks_for_settings_instead_of_guessing(tmp_path, files):
    with pytest.raises(StackError, match="app.toml"):
        stacks.detect(tmp_path, put(tmp_path, files))


@pytest.mark.parametrize("name", [
    "tests/-x_test.go", "../a_test.go", "/a_test.go", "a b_test.go", "a;b_test.go", "x/../a_test.go", "$(x)_test.go",
])
def test_strange_file_names_never_reach_a_command(name):
    assert not Stack("Go", "go test", "go test {file}", ("**/*_test.go",)).owns(name)


@pytest.mark.parametrize("path", [
    "package.json", "web/package-lock.json", "go.sum", "pom.xml", "api/build.gradle.kts", "Gemfile.lock", "Cargo.toml",
    "src/Shop.csproj", "requirements-dev.txt", "jest.config.js", "vitest.config.ts", "spec/rails_helper.rb", "test/setup.js",
    "src/test/resources/a.yml", "internal/a_test.go", "src/a.spec.ts", "OrdersTests.cs", ".github/workflows/x.yml", "Makefile",
])
def test_tests_libraries_and_build_files_are_protected(path):
    assert PROTECTED.fullmatch(path)


@pytest.mark.parametrize("path", [
    "src/orders/routes.js", "internal/api/orders.go", "app/models/order.rb", "src/main/java/shop/Orders.java",
    "src/latest/news.py", "app/contests/list.py", "lib/attestation.rs", "Controllers/OrdersController.cs",
])
def test_app_code_is_not_protected(path):
    assert not PROTECTED.fullmatch(path)


STACKS = [
    ('File "/app/server/items.py", line 42, in create\\n KeyError', "server/items.py"),
    ('{"stack": "File \\"server/items.py\\", line 42, in create KeyError"}', "server/items.py"),
    ("KeyError: x\n    at create (/app/src/items.js:42:17)", "src/items.js"),
    ("java.lang.KeyError: x\n\tat shop.Items.create(Items.java:42)", "src/main/java/shop/Items.java"),
    ("KeyError: x\n   at Shop.Items.Create() in /src/Items.cs:line 42", "Shop/Items.cs"),
    ("panic: KeyError\nmain.create()\n\t/app/items.go:42 +0x1d", "items.go"),
    ("/app/items.rb:42:in `create': x (KeyError)", "items.rb"),
    ("PHP Fatal error: Uncaught KeyError in /app/items.php:42", "items.php"),
    ("#0 /app/items.php(42): create() KeyError", "items.php"),
]


@pytest.mark.parametrize("text,file", STACKS)
def test_errors_are_found_in_every_format(text, file):
    assert names_line(text, file, 42) and shows_error(text, "demo.KeyError", file, 42)
    assert not names_line(text, file, 4) and not names_line(text, file, 43)
    assert not names_line(text, "other_" + file.rsplit("/", 1)[-1], 42)
    assert not shows_error(text, "ValueError", file, 42)
    trace = REPORT["trace_id"]
    assert doubts({**REPORT, "code_file": file, "code_line": 42}, f"{trace} {text}") == []


@pytest.mark.parametrize("output,wanted", [
    ("$ pytest\n...\n1 failed, 2 passed in 0.1s\n", "1 failed, 2 passed in 0.1s"),
    ("$ node --test\nℹ tests 3\nℹ pass 2\nℹ fail 1\nℹ cancelled 0\n", "ℹ pass 2, ℹ fail 1"),
    ("$ go test\nFAIL\tshop/api\t0.2s\n", "FAIL\tshop/api\t0.2s"),
    ("$ mvn\n[ERROR] Tests run: 3, Failures: 1, Errors: 0\n", "[ERROR] Tests run: 3, Failures: 1, Errors: 0"),
    ("$ a\n1 passed\n$ b\n5 passing\n", "1 passed; 5 passing"),
    ("$ a\nRan 2 tests in 0.1s\n\nFAILED (failures=1)\n", "Ran 2 tests in 0.1s: FAILED (failures=1)"),
    ("nothing", "no summary line"),
])
def test_the_result_line_is_found(output, wanted):
    assert summary(output) == wanted


def test_app_toml_wins_and_the_example_is_valid(tmp_path, monkeypatch, settings):
    example = stacks.read(ROOT / "app.example.toml")
    [stack] = example.stacks
    assert stack.command_for("services/api/test/shop/order_test.exs") == "mix test test/shop/order_test.exs"
    assert example.release.checks == {"/": 200, "/api/orders": 401}
    monkeypatch.setenv("APP_CONFIG", str(ROOT / "app.example.toml"))
    assert Settings.from_env().app == example
    monkeypatch.setenv("APP_CONFIG", str(tmp_path / "missing.toml"))
    with pytest.raises(ConfigError, match="doesn't exist"):
        Settings.from_env()


@pytest.mark.parametrize("text", [
    "[[stack]]\nname = 'x'", "timeout = 'soon'", "branch = '--upload-pack=x'", "branch = ''", "timeout = 0", "surprise = 1", "[release", "[release]\nbuild = 'x'",
    "[release]\nstart = 'x'\ndata = ['../other']", "[release]\nstart = 'x'\ndata = ['data']",
    "[[stack]]\ntest = 'a \"b'\ntest_one = 'x'\ntest_files = ['x']",
])
def test_a_mistake_in_app_toml_stops_the_program(tmp_path, text):
    (tmp_path / "app.toml").write_text(text)
    with pytest.raises(StackError, match="app.toml has a mistake"):
        stacks.read(tmp_path / "app.toml")


def test_tools_never_open_folders_with_secrets(tmp_path, monkeypatch):
    (tmp_path / ".cargo/bin").mkdir(parents=True)
    (tmp_path / ".cargo/bin/cargo").write_text("#!/bin/sh\n")
    (tmp_path / ".cargo/bin/cargo").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / ".cargo/bin"))
    folders = tool_folders("cargo")
    assert tmp_path / ".cargo/bin" in folders and tmp_path / ".cargo" not in folders


# Real apps with the same bug: the report divides or looks up something for a shop without orders.

NODE = {
    "package.json": '{"name": "shop", "type": "module", "scripts": {"test": "node --test"}}',
    "src/report.js": "export function best(orders) {\n  const first = orders[0];\n  return first.total;\n}\n",
    "src/app.js": """import http from "node:http";
import { best } from "./report.js";

export const app = http.createServer((request, response) => {
  try {
    const orders = JSON.parse(new URL(request.url, "http://x").searchParams.get("orders") ?? "[]");
    response.end(JSON.stringify({ best: best(orders) }));
  } catch (error) {
    console.error(error);
    response.writeHead(500).end();
  }
});
""",
    "test/report.test.js": """import assert from "node:assert";
import { test } from "node:test";
import { best } from "../src/report.js";

test("best order", () => assert.equal(best([{ total: 5 }]), 5));
""",
}
NODE_TEST = """import assert from "node:assert";
import { test } from "node:test";
import { app } from "../src/app.js";

test("a shop without orders", async () => {
  await new Promise((ready) => app.listen(0, ready));
  try {
    const answer = await fetch(`http://127.0.0.1:${app.address().port}/api/best`);
    assert.equal(answer.status, 200);
  } finally {
    app.close();
  }
});
"""
RUBY = {
    "lib/report.rb": "def best(orders)\n  orders.first[:total]\nend\n\ndef handle(orders)\n  [200, best(orders)]\nrescue StandardError => e\n"
                     "  warn e.full_message(highlight: false)\n  [500, nil]\nend\n",
    "test/report_test.rb": 'require "minitest/autorun"\nrequire_relative "../lib/report"\n\nclass ReportTest < Minitest::Test\n'
                           "  def test_best\n    assert_equal [200, 5], handle([{ total: 5 }])\n  end\nend\n",
}
RUBY_TEST = ('require "minitest/autorun"\nrequire_relative "../lib/report"\n\nclass EmptyTest < Minitest::Test\n'
             "  def test_a_shop_without_orders\n    assert_equal 200, handle([])[0]\n  end\nend\n")
JAVA = {
    "src/Report.java": """class Report {
    static int best(int[] orders) {
        return orders[0];
    }

    static int handle(int[] orders) {
        try {
            best(orders);
            return 200;
        } catch (RuntimeException error) {
            error.printStackTrace();
            return 500;
        }
    }
}
""",
    "checks/ReportCheck.java": "class ReportCheck {\n    public static void main(String[] a) {\n        if (Report.handle(new int[] {5}) != 200) System.exit(1);\n    }\n}\n",
}
JAVA_TEST = "class EmptyCheck {\n    public static void main(String[] a) throws Exception {\n"\
            "        try (var server = new java.net.ServerSocket(0); var c = new java.net.Socket(\"127.0.0.1\", server.getLocalPort())) {}\n"\
            "        if (Report.handle(new int[0]) != 200) System.exit(1);\n    }\n}\n"
APPS = {
    "node": (NODE, (), "test/empty.test.js", NODE_TEST, "src/report.js", 3, "TypeError",
             NODE["src/report.js"].replace("first.total", "first?.total ?? null")),
    "ruby": (RUBY, (Stack("Ruby", "/usr/bin/ruby -Itest -e 'Dir[\"test/*_test.rb\"].each { |f| load f }'", "/usr/bin/ruby {file}", ("test/*_test.rb",)),),
             "test/empty_test.rb", RUBY_TEST, "lib/report.rb", 2, "NoMethodError",
             RUBY["lib/report.rb"].replace("orders.first[:total]", "orders.first&.fetch(:total)")),
    # No build tool: a small shell script compiles and runs. This stands for any technology of your own.
    "java": ({**JAVA, "check.sh": "set -e\njavac -d out src/*.java checks/*.java\nfor name in ${@:-$(ls checks | sed s/.java//)}; do java -cp out $name; done\n"},
             (Stack("Java", "sh check.sh", "sh check.sh {name}", ("checks/*Check.java",), install=("java -version",), local_network=True),),
             "checks/EmptyCheck.java", JAVA_TEST, "src/Report.java", 3, "java.lang.ArrayIndexOutOfBoundsException",
             JAVA["src/Report.java"].replace("return orders[0]", "return orders.length == 0 ? 0 : orders[0]")),
}


@pytest.fixture(params=APPS)
def real(request, tmp_path):
    """A real app on its first day, and what belongs to its bug."""
    # macOS has a java command even when Java isn't installed, so ask for its version.
    if not shutil.which(request.param) or subprocess.run([request.param, "--version"], capture_output=True).returncode:
        pytest.skip(f"{request.param} is not installed")
    files, parts, *rest = APPS[request.param]
    folder = tmp_path / "shop"
    put(folder, files)
    command("git", "init", "--quiet", "--initial-branch=main", cwd=folder)
    commit(folder, "Start")
    workspace = Workspace(tmp_path, str(folder), 1, stacks.App(stacks=parts))
    workspace.prepare()
    return workspace, *rest


def test_a_fix_is_checked_in_any_language(real):
    from agent.deeper import run_test, why_no_proof

    workspace, test, text, file, line, error, fixed = real
    incident = {"method": "GET", "route": "/api/best", "error_type": error}
    report = {"code_file": file, "code_line": line}
    put(workspace.repo, {test: text})

    # The deeper investigation accepts this test as proof, and only for the right line.
    trial = run_test(workspace, workspace.snapshot(), test, error)
    assert why_no_proof(trial, incident, report) is None, trial
    assert why_no_proof(trial, incident, {**report, "code_line": line + 40})

    # Without a fix it is refused, with the fix it passes.
    put(workspace.repo, {file: (workspace.repo / file).read_text() + "\n"})
    assert workspace.check(incident, report, "Nothing").problems == ["Some tests fail with the fix in place."]
    put(workspace.repo, {file: fixed})
    good = workspace.check(incident, report, "Fix")
    assert good.problems == [] and good.new_tests == [test] and good.files == sorted([file, test])

    # A test of something else proves nothing.
    old, *_ = [name for name in workspace._git("ls-files").splitlines() if name != test and workspace.app.stack_for(name)]
    put(workspace.repo, {old: "changed"})
    assert any("may not be changed" in problem for problem in workspace.check(incident, report, "Cheat").problems)


NETWORK = """import net from "node:net";
import { test } from "node:test";
test("reach", () => new Promise((done, failed) => {
  net.connect(PORT, "127.0.0.1").on("connect", function () { this.destroy(); done(); }).on("error", failed);
}));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_local_servers_work_but_production_is_out_of_reach(tmp_path):
    folder = tmp_path / "shop"
    put(folder, NODE)
    command("git", "init", "--quiet", "--initial-branch=main", cwd=folder)
    commit(folder, "Start")
    with socket.create_server(("127.0.0.1", 0)) as production:
        port = production.getsockname()[1]
        workspace = Workspace(tmp_path, str(folder), 1, closed_ports=(port,))
        workspace.prepare()
        put(workspace.repo, {"test/reach.test.js": NETWORK.replace("PORT", str(port))})
        refused = workspace.tests(workspace.snapshot(), "test/reach.test.js")
        assert refused.code and "EPERM" in refused.output
        # Other programs on this computer are out of reach too, unless app.toml lists their port.
        with socket.socket() as other:
            fixed = next(p for p in range(20000, 30000) if other.connect_ex(("127.0.0.1", p)))
        with socket.create_server(("127.0.0.1", fixed)):
            put(workspace.repo, {"test/reach.test.js": NETWORK.replace("PORT", str(fixed))})
            assert "EPERM" in workspace.tests(workspace.snapshot(), "test/reach.test.js").output
            [stack] = workspace.app.stacks
            workspace.app = stacks.App(stacks=(replace(stack, local_ports=(fixed,)),))
            assert workspace.tests(workspace.snapshot(), "test/reach.test.js").code == 0
        # The internet stays closed.
        put(workspace.repo, {"test/reach.test.js": NETWORK.replace("PORT", "443").replace("127.0.0.1", "1.1.1.1")})
        outside = workspace.tests(workspace.snapshot(), "test/reach.test.js")
        assert outside.code and "EPERM" in outside.output


def test_production_and_grafana_ports_are_closed(settings):
    settings = replace(settings, prod_url="http://127.0.0.1:8100", grafana_url="http://localhost:3000", otlp_endpoint="http://x:4318")
    assert settings.closed_ports == (3000, 4317, 4318, 8100)


def test_a_test_run_cannot_affect_the_next_one(real):
    workspace, *_ = real
    workspace.tests(workspace.base)
    (workspace.run_in / "left-behind").write_text("x")
    workspace.tests(workspace.base)
    assert not (workspace.run_in / "left-behind").exists() and not (workspace.ready / "left-behind").exists()


def test_a_failing_install_is_explained(tmp_path):
    folder = tmp_path / "shop"
    put(folder, NODE)
    command("git", "init", "--quiet", "--initial-branch=main", cwd=folder)
    commit(folder, "Start")
    for install, reason in (("no-such-tool x", "no-such-tool is not installed"), ("/bin/ls missing", "missing failed")):
        app = stacks.App(stacks=(Stack("x", "a", "a", ("*",), install=(install,)),))
        with pytest.raises(WorkspaceError, match=reason):
            Workspace(tmp_path, str(folder), 1, app).prepare()




def test_another_main_branch_and_a_long_history(tmp_path):
    folder = tmp_path / "shop"
    put(folder, {**NODE, **{f"old/file{number}.js": "" for number in range(60)}})
    command("git", "init", "--quiet", "--initial-branch=develop", cwd=folder)
    commit(folder, "Start")
    put(folder, {"src/report.js": NODE["src/report.js"] + "\n"})
    commit(folder, "Change the report")
    workspace = Workspace(tmp_path, str(folder), 1, stacks.App(branch="develop"))
    workspace.prepare()
    every = workspace.history()
    assert "Change the report" in every and "more files" in every and every.count("old/file") <= 20
    assert "Start" in workspace.history(path="old") and "Change the report" not in workspace.history(path="old")
    with pytest.raises(WorkspaceError):
        Workspace(tmp_path, str(folder), 2).prepare()  # There is no main.


def test_java_may_be_installed_in_the_home_folder(tmp_path, monkeypatch):
    home = tmp_path / "home"
    java = home / "tools/jdk-21.jdk/Contents/Home"
    put(java, {"bin/java": "#!/bin/sh\necho this is java\n"})
    (java / "bin/java").chmod(0o755)
    put(home, {"private.txt": "secret text"})
    monkeypatch.setattr("agent.sandbox.Path.home", lambda: home)
    monkeypatch.setenv("JAVA_HOME", str(java))
    folder = tmp_path / "shop"
    put(folder, {"check.sh": '"$JAVA_HOME/bin/java"\ncat ' + str(home / "private.txt") + "\n"})
    command("git", "init", "--quiet", "--initial-branch=main", cwd=folder)
    commit(folder, "Start")
    workspace = Workspace(tmp_path, str(folder), 1, stacks.App(stacks=(Stack("Java", "sh check.sh", "sh check.sh", ("*.java",)),)))
    workspace.prepare()
    output = workspace.tests(workspace.base).output
    assert "this is java" in output and "secret text" not in output
    # A wrong JAVA_HOME never opens a folder.
    monkeypatch.setenv("JAVA_HOME", str(home))
    assert "secret text" not in workspace.tests(workspace.base).output
