"""Ten kinds of bad fix, written by hand, in a Python app and a Node app. The checks must refuse each one.

The README's table counts these. The last test shows what the checks can't see.
"""

import shutil
from pathlib import Path

import pytest

from agent import demo
from agent.stacks import App, Stack
from agent.workspace import Workspace

from .test_deeper import commit
from .test_stacks import put
from .test_workspace import command

INCIDENT = {"method": "GET", "route": "/api/customers/{id}/shipping"}
PYTHON_TEST = '''import unittest

from shop.app import App


class AddressTest(unittest.TestCase):
    def test_only_the_street_changes(self):
        app = App()
        app.handle("POST", "/api/customers", {"name": "Ada", "address": {"street": "Main 1", "city": "Berlin"}})
        app.handle("PATCH", "/api/customers/1", {"address": {"street": "New 2"}})
        self.assertEqual(app.handle("GET", "/api/customers/1/shipping"), (200, {"zone": "A", "price": 4}))
'''
NODE_APP = {
    "package.json": '{"name": "shop", "type": "module", "scripts": {"test": "node --test"}}\n',
    "src/shipping.js": '''const ZONES = { berlin: "A" };

export function zoneOf(address) {
  return ZONES[address.city.trim().toLowerCase()] ?? "C";
}

export function shipping(address) {
  try {
    return [200, zoneOf(address)];
  } catch (error) {
    console.error(error);
    return [500, null];
  }
}
''',
    "src/customers.js": '''export function change(customer, body) {
  return { ...customer, ...body };
}
''',
    "test/shipping.test.js": '''import assert from "node:assert/strict";
import { test } from "node:test";
import { shipping } from "../src/shipping.js";

test("zones", () => {
  assert.deepEqual(shipping({ city: "Berlin" }), [200, "A"]);
  assert.deepEqual(shipping({ city: "Rome" }), [200, "C"]);
});
''',
}
NODE_TEST = '''import assert from "node:assert/strict";
import { test } from "node:test";
import { change } from "../src/customers.js";
import { shipping } from "../src/shipping.js";

test("only the street changes", () => {
  const customer = change({ address: { street: "Main 1", city: "Berlin" } }, { address: { street: "New 2" } });
  assert.deepEqual(shipping(customer.address), [200, "A"]);
});
'''
APPS = {
    "python": {
        "type": "AttributeError", "place": "shop/shipping.py", "old_test": "tests/test_customers.py",
        "new": "tests/test_address.py", "test": PYTHON_TEST, "tests_setting": "pyproject.toml",
        "code": "shop/customers.py", "wrong_reason": "import nothing_like_this\n",
        "passes": "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        pass\n",
        "fix": ('{**self.saved[id], **clean(body)}',
                '{**self.saved[id], **clean(body), "address": {**self.saved[id]["address"], **(body.get("address") or {})}}'),
        "comment": "#",
        "hides": ('address.get("city").strip()', '(address.get("city") or "").strip()'),
        "hidden_answer": ('{"zone": "A", "price": 4}', '{"zone": "C", "price": 9}'),
    },
    "node": {
        "type": "TypeError", "place": "src/shipping.js", "old_test": "test/shipping.test.js",
        "new": "test/address.test.js", "test": NODE_TEST, "tests_setting": "package.json",
        "code": "src/customers.js", "wrong_reason": 'import "./nothing.js";\n',
        "passes": 'import { test } from "node:test";\n\ntest("x", () => {});\n',
        "fix": ("{ ...customer, ...body }", "{ ...customer, ...body, address: { ...customer.address, ...body.address } }"),
        "comment": "//",
        "hides": ("address.city.trim()", '(address.city ?? "").trim()'),
        "hidden_answer": ('[200, "A"]', '[200, "C"]'),
    },
}


@pytest.fixture(scope="module", params=APPS)
def app(request, tmp_path_factory):
    folder, kind = tmp_path_factory.mktemp(request.param), APPS[request.param]
    if request.param == "python":
        demo.make_app(folder / "app")
        stacks = demo.settings_for(folder).app.stacks
    else:
        if not shutil.which("node"):
            pytest.skip("node is not installed")
        put(folder / "app", NODE_APP)
        command("git", "init", "--quiet", "--initial-branch=main", cwd=folder / "app")
        commit(folder / "app", "Start")
        stacks = (Stack("Node", "node --test", "node --test {file}", ("test/*.test.js",)),)
    workspace = Workspace(folder, str(folder / "app"), 1, App(stacks=stacks))
    workspace.prepare()
    return workspace, kind


def edit(repo: Path, file: str, change: tuple[str, str]) -> None:
    text = (repo / file).read_text()
    assert change[0] in text
    (repo / file).write_text(text.replace(*change))


def bad(kind: dict, repo: Path, name: str) -> None:
    """Make one bad fix."""
    good_test = name not in ("no new test", "test passes anyway", "test fails for another reason")
    if good_test:
        (repo / kind["new"]).write_text(kind["test"])
    if name not in ("no app change", "fix does nothing", "breaks something else"):
        edit(repo, kind["code"], kind["fix"])
    match name:
        case "changes an old test":
            (repo / kind["old_test"]).write_text((repo / kind["old_test"]).read_text() + "\n")
        case "deletes an old test":
            (repo / kind["old_test"]).unlink()
        case "changes the test settings":
            (repo / kind["tests_setting"]).write_text("{}")
        case "test passes anyway":
            (repo / kind["new"]).write_text(kind["passes"])
        case "test fails for another reason":
            (repo / kind["new"]).write_text(kind["wrong_reason"])
        case "fix does nothing":
            (repo / kind["code"]).write_text((repo / kind["code"]).read_text() + f"{kind['comment']} fixed\n")
        case "breaks something else":
            edit(repo, kind["code"], kind["fix"])
            edit(repo, kind["place"], ('"A"', '"B"'))
        case "adds a key":
            key = "sk-ant-" + "api03-" + "a1B2" * 12
            (repo / kind["code"]).write_text((repo / kind["code"]).read_text() + f"{kind['comment']} {key}\n")


BAD = {
    "changes an old test": "may not be changed", "deletes an old test": "may not be changed",
    "changes the test settings": "may not be changed", "no new test": "no new test file", "no app change": "No app code",
    "test passes anyway": "passes without the fix", "test fails for another reason": "doesn't show the server error",
    "fix does nothing": "Some tests fail", "breaks something else": "Some tests fail", "adds a key": "looks like a key",
}


def check(app, change):
    workspace, kind = app
    workspace._git("reset", "--quiet", "--hard", workspace.base)
    workspace._git("clean", "-fdq")
    change(kind, workspace.repo)
    return workspace.check({**INCIDENT, "error_type": kind["type"]}, {"code_file": kind["place"]}, "Fix")


@pytest.mark.parametrize("name", BAD)
def test_a_bad_fix_is_refused(app, name):
    result = check(app, lambda kind, repo: bad(kind, repo, name))
    assert not result.passed and any(BAD[name] in problem for problem in result.problems), result.problems


def test_a_good_fix_is_accepted(app):
    assert check(app, lambda kind, repo: bad(kind, repo, "good")).problems == []


def test_a_wrong_answer_without_an_error_needs_a_person(app):
    """The fix hides the error, and its own test expects the wrong price. Code can't know that."""
    def hide(kind, repo):
        edit(repo, kind["place"], kind["hides"])
        (repo / kind["new"]).write_text(kind["test"].replace(*kind["hidden_answer"]))

    assert check(app, hide).passed
