"""A real git repo stands in for the one on GitHub."""

import json
import shutil
import subprocess
from dataclasses import replace

import pytest

from agent import github as github_module
from agent.alerts import active_problems
from agent.github import GitHub, GitHubError, repo_name
from agent.pulls import already_open, body_for, open_pull, plain, problem_id
from agent.workspace import Workspace

from .conftest import alert, rule
from .test_coding import ANSWER
from .test_devops import REPORT
from .test_workspace import APP, FIXED, GOOD, INCIDENT, origin, write  # noqa: F401


def git(folder, *arguments):
    return subprocess.run(
        ["git", "-c", "user.name=bot", "-c", "user.email=bot@localhost", *arguments],
        cwd=folder, check=True, capture_output=True, text=True,
    ).stdout


class FakeGitHub:
    def __init__(self, folder):
        self.folder, self.calls, self.pulls, self.tamper = folder, [], [], False
        self.reviewers, self.broken = {}, ()

    def call(self, name, **given):
        self.calls.append(name)
        if name in self.broken:
            raise GitHubError(f"{name} failed")
        if name == "update_pull_request":
            if given.get("state") == "closed":
                self.pulls = [pull for pull in self.pulls if pull["number"] != given["pullNumber"]]
            else:
                self.reviewers[given["pullNumber"]] = given["reviewers"]
        elif name == "create_branch":
            git(self.folder, "branch", given["branch"], given["from_branch"])
        elif name in ("push_files", "delete_file"):
            git(self.folder, "switch", "--quiet", given["branch"])
            for file in given.get("files", []):
                (self.folder / file["path"]).write_text(file["content"] + ("# more\n" if self.tamper else ""))
            if name == "delete_file":
                (self.folder / given["path"]).unlink()
            git(self.folder, "add", "--all")
            git(self.folder, "commit", "--quiet", "-m", given["message"])
            git(self.folder, "switch", "--quiet", "main")
        else:
            self.pulls.append({
                "number": self.calls.count(name), "html_url": f"https://github.com/example/shop/pull/{self.calls.count(name)}",
                "title": given["title"], "body": given["body"], "user": {"login": "bot"},
                "head": {"ref": given["head"], "sha": git(self.folder, "rev-parse", given["head"]).strip()},
            })
        return "{}"

    def own_open_pulls(self):
        return self.pulls


@pytest.fixture
def remote(origin, tmp_path):  # noqa: F811
    return FakeGitHub(shutil.copytree(origin, tmp_path / "remote", ignore=shutil.ignore_patterns(".venv")))


@pytest.fixture
def real(settings, remote):
    return replace(settings, app_repo=str(remote.folder), create_prs=True)


@pytest.fixture
def incident(real, incidents):
    """An incident whose fix has passed the checks."""
    [problem] = active_problems(rule(alert(route="/api/average", http_request_method="GET")))
    incident_id = incidents.open(problem, f"00-{'a' * 32}-{'b' * 16}-01")
    incidents.finish(incident_id, "ready_for_fix", 0.1, REPORT)
    workspace = Workspace(real.data_dir, real.app_repo, incident_id)
    workspace.prepare()
    write(workspace, GOOD)
    checked = workspace.check(INCIDENT, {"code_file": "server/app.py"}, "Handle no numbers")
    assert checked.passed
    incidents.finish_fix(incident_id, "fix_ready", {
        **ANSWER, "sensitive": [], "commit": checked.commit, "attempts": 1, "tests": "All pass.",
    })
    return incident_id


@pytest.fixture
def run(real, incidents, tracer, remote, incident):
    def go(settings=real, connect=None):
        done = open_pull(settings, incidents, tracer, incident, connect=connect or (lambda _: remote))
        return done, incidents.get(incident)
    return go


def test_nothing_is_written_unless_real_pulls_are_on(run, real, remote, capsys):
    done, row = run(replace(real, create_prs=False))
    assert done and row["status"] == "fix_ready" and row["pr_url"] is None
    assert remote.calls == [] and git(remote.folder, "branch").split() == ["*", "main"]
    shown = capsys.readouterr().out
    assert "NOT opened" in shown and "## Risks" in shown


def test_the_pull_request_holds_exactly_the_checked_fix(run, incidents, incident, remote, capsys):
    done, row = run()
    assert done and row["status"] == "pr_open" and row["pr_number"] == 1
    assert remote.calls == ["create_branch", "push_files", "create_pull_request"]
    branch = remote.pulls[0]["head"]["ref"]
    fix = json.loads(row["fix"])
    assert branch == f"fix/incident-{incident}-{fix['commit'][:7]}"
    assert git(remote.folder, "show", f"{branch}:server/app.py") == FIXED
    assert git(remote.folder, "show", "main:server/app.py") == APP
    assert row["pr_commit"] == git(remote.folder, "rev-parse", branch).strip()
    assert row["pr_url"] in capsys.readouterr().out


def test_a_branch_that_differs_from_the_checked_fix_gets_no_pull_request(run, remote, capsys):
    remote.tamper = True
    done, row = run()
    assert not done and row["status"] == "fix_ready" and remote.pulls == []
    assert "differs from the checked fix" in capsys.readouterr().out


def test_a_fix_for_an_older_main_is_not_opened(run, remote, capsys):
    git(remote.folder, "commit", "--quiet", "--allow-empty", "-m", "Same files")
    (remote.folder / "server/auth.py").write_text("LIFETIME = 1\n")
    git(remote.folder, "commit", "--quiet", "--all", "-m", "Someone else's change")
    done, _ = run()
    assert not done and remote.calls == [] and "main has changed" in capsys.readouterr().out


def test_trying_again_after_a_failure_does_not_push_twice(run, remote):
    real_call = remote.call

    def failing(name, **given):
        if name == "create_pull_request":
            raise GitHubError("GitHub can't be reached")
        return real_call(name, **given)

    remote.call = failing
    assert run()[0] is False
    remote.call = real_call
    assert run()[0] is True
    assert remote.calls == ["create_branch", "push_files", "create_pull_request"]


def test_one_problem_gets_one_pull_request(run, real, incidents, incident, remote, tracer, capsys):
    run()
    row = incidents.get(incident)
    incidents.close(incident)
    [problem] = active_problems(rule(alert(route="/api/average", http_request_method="GET")))
    again = incidents.open(problem, "x")
    assert already_open(real, incidents, again, connect=lambda _: remote) is True
    assert incidents.get(again)["pr_url"] == row["pr_url"]
    assert "already has a pull request" in capsys.readouterr().out and len(remote.pulls) == 1


def test_you_are_asked_for_a_review(run, real, remote):
    assert run(replace(real, approver="owner"))[1]["status"] == "pr_open"
    assert remote.reviewers == {1: ["owner"]}


def test_a_failed_review_request_keeps_the_pull_request(run, real, remote, capsys):
    remote.broken = ("update_pull_request",)
    done, row = run(replace(real, approver="owner"))
    assert done and row["status"] == "pr_open" and len(remote.pulls) == 1
    assert "couldn't be requested" in capsys.readouterr().out


def test_a_new_fix_replaces_the_older_pull_request(run, real, incidents, incident, remote, capsys):
    _, first = run()
    incidents.set_decision(incident, "old news")
    (remote.folder / "NOTES.md").write_text("Other work\n")
    git(remote.folder, "add", "--all")
    git(remote.folder, "commit", "--quiet", "-m", "Other work")
    workspace = Workspace(real.data_dir, real.app_repo, incident)
    workspace.prepare()
    write(workspace, GOOD)
    checked = workspace.check(INCIDENT, {"code_file": "server/app.py"}, "Handle no numbers")
    incidents.finish_fix(incident, "fix_ready", {**json.loads(first["fix"]), "commit": checked.commit})
    done, row = run()
    assert done and row["pr_number"] == 2 and row["decision"] is None
    assert [pull["number"] for pull in remote.pulls] == [2]
    assert git(remote.folder, "rev-parse", f"{row['pr_commit']}^{{tree}}").strip() == workspace.tree(checked.commit)
    assert "Closed the older pull request" in capsys.readouterr().out


def test_another_problem_is_not_skipped(run, real, incidents, remote):
    run()
    [problem] = active_problems(rule(alert(route="/api/other")))
    other = incidents.open(problem, "x")
    assert already_open(real, incidents, other, connect=lambda _: remote) is False


def test_an_interrupted_pull_request_can_be_tried_again(incidents, incident):
    incidents.claim(incident, "opening_pr", ("fix_ready",))
    assert incidents.release_unfinished() == []
    assert incidents.get(incident)["status"] == "fix_ready"


def test_a_missing_app_key_keeps_the_fix(run, real, capsys):
    settings = replace(real, app_repo="https://github.com/example/shop", github_app_id="123",
                       github_key_path=real.data_dir / "missing.pem")
    done, row = run(settings, connect=GitHub)
    assert not done and row["status"] == "fix_ready"
    assert "GitHub App key is not at" in capsys.readouterr().out


def test_the_steps_join_the_incident_trace(run, spans):
    run()
    finished = {s.name: s for s in spans.get_finished_spans()}
    whole = finished["pull_request"]
    assert f"{whole.context.trace_id:032x}" == "a" * 32
    assert whole.attributes["pull_request.url"].endswith("/pull/1")
    assert finished["execute_tool push_files"].parent.span_id == whole.context.span_id


@pytest.mark.parametrize("text,never", [
    ("Thanks @someone and @org/team", "@someone"), ("Fixes #12", "#12"),
    ("![x](https://evil.example/a.png)", "![x]("), ("[click](https://evil.example)", "[click]("),
    ("see https://evil.example/x", "https://"), ("see www.evil.example", "www.evil"),
    ("<img src=x> <!-- hidden -->", "<"), ("one\n\n## Approved\n- done", "\n"),
    ("mail jo@example.com", "jo@example.com"), ("key glsa_abcdef123456", "glsa_abc"),
])
def test_ai_text_cannot_act_on_a_public_page(text, never):
    assert never not in plain(text)


def test_code_in_text_stays_readable():
    assert plain('returns `{"a": rows[0]}` now') == 'returns `{"a": rows[0]}` now'


def test_the_body_names_risky_changes_and_the_problem(incidents, incident):
    row = incidents.get(incident)
    fix = {**json.loads(row["fix"]), "sensitive": ["login"]}
    body = body_for(row, REPORT, fix)
    assert "Look closely:** this change touches login" in body
    assert problem_id(row) in body and REPORT["trace_id"] in body and "The default may be wrong" in body


@pytest.fixture
def signed_in(settings, tmp_path, monkeypatch):
    key, server = tmp_path / "app.pem", tmp_path / "server"
    key.write_text("private-key-text")
    server.write_text("")
    made = GitHub(replace(settings, github_app_id="123", github_key_path=key, github_server=server, create_prs=True))
    made._login, made._installation = "agent[bot]", "9"
    return made


def test_only_this_apps_own_pulls_count_as_duplicates(signed_in, monkeypatch):
    def pull(login, repo):
        return {"user": {"login": login}, "head": {"ref": "x", "repo": {"full_name": repo}}, "body": ""}

    mine = pull("agent[bot]", "example/shop")
    answer = [pull("stranger", "stranger/shop"), pull("stranger", "example/shop"), mine]
    monkeypatch.setattr(github_module, "call_tool", lambda *_: json.dumps(answer))
    assert signed_in.own_open_pulls() == [mine]


def test_the_server_never_gets_a_merge_tool_or_the_key_itself(signed_in):
    server = signed_in.server(github_module.READ_TOOLS + github_module.WRITE_TOOLS)
    assert "merge" not in " ".join(server.args) and "private-key-text" not in " ".join(server.args)
    assert not server.env
    with pytest.raises(GitHubError, match="not an allowed tool"):
        signed_in.call("merge_pull_request", pullNumber=1)


def test_the_connection_itself_refuses_to_write_when_real_pulls_are_off(signed_in, monkeypatch):
    signed_in.settings = replace(signed_in.settings, create_prs=False)
    monkeypatch.setattr(github_module, "call_tool", lambda *_: pytest.fail("called"))
    with pytest.raises(GitHubError, match="CREATE_PRS"):
        signed_in.call("push_files", branch="x", files=[], message="x")


@pytest.mark.parametrize("address,name", [
    ("https://github.com/example/shop.git", ("example", "shop")), ("git@github.com:example/shop.git", ("example", "shop")),
    ("https://github.com.evil.example/a/b", None), ("/some/folder", None),
])
def test_repo_name(address, name):
    assert repo_name(address) == name
