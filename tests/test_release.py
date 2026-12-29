import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from agent.alerts import active_problems
from agent.approval import decide
from agent.github import GitHubError
from agent.production import Production, ProductionError
from agent.release import follow_up, review
from agent.stacks import Release
from agent.workspace import Workspace

from .conftest import alert, rule
from .local_github import LocalGitHub, git
from .test_coding import ANSWER
from .test_devops import REPORT
from .test_workspace import FIXED, origin  # noqa: F401

SHA = "a" * 40
BRANCH = "fix/incident-1-1234567"
PULL = {"state": "open", "merged": False, "draft": False, "user": {"login": "agent[bot]"},
        "head": {"sha": SHA}, "base": {"ref": "main"}}


def said(state="APPROVED", by="owner", commit=SHA, at="2026-12-29T10:00:00Z"):
    return {"user": {"login": by}, "state": state, "commit_id": commit, "submitted_at": at}


LATER = "2026-12-29T11:00:00Z"


@pytest.mark.parametrize("pull,reviews,state", [
    ({}, [said()], "approved"),
    ({}, [said(by="OWNER")], "approved"),
    ({}, [], "waiting"),
    ({}, [said(by="stranger")], "waiting"),
    ({}, [said(by="owner2")], "waiting"),
    ({}, [said("COMMENTED")], "waiting"),
    ({}, [said("PENDING")], "waiting"),
    ({}, [said(commit="b" * 40)], "waiting"),
    ({}, [said(commit=None)], "waiting"),
    ({}, [said(), said("CHANGES_REQUESTED", at=LATER)], "changes_requested"),
    ({}, [said(at=LATER), said("CHANGES_REQUESTED")], "approved"),
    ({}, [said("CHANGES_REQUESTED"), said(at=LATER)], "approved"),
    ({}, [said(), said("DISMISSED", at=LATER)], "waiting"),
    ({}, [said(), said("COMMENTED", at=LATER)], "approved"),
    ({}, [said("CHANGES_REQUESTED"), said(by="stranger", at=LATER)], "changes_requested"),
    ({"draft": True}, [said()], "waiting"),
    ({"head": {"sha": "b" * 40}}, [said()], "changed"),
    ({"base": {"ref": "other"}}, [said()], "changed"),
    ({"state": "closed"}, [said()], "rejected"),
    ({"state": "closed", "merged": True}, [said()], "merged"),
    ({"user": {"login": "owner"}}, [said()], "waiting"),
])
def test_only_the_approvers_latest_word_on_the_tested_commit_counts(pull, reviews, state):
    assert decide({**PULL, **pull}, reviews, "owner", SHA).state == state


def test_without_an_approver_or_commit_nothing_is_approved():
    assert decide(PULL, [said(by="")], "", SHA).state == "waiting"
    assert decide(PULL, [said()], "owner", SHA, "develop").state == "changed"
    assert decide({**PULL, "head": {"sha": None}}, [said(commit=None)], "owner", None).state == "waiting"


class FakeProduction:
    def __init__(self, folder, fail=()):
        self.folder, self.fail, self.steps = folder, list(fail), []

    def _do(self, name, result=None):
        self.steps.append(name)
        if name in self.fail:
            self.fail.remove(name)
            raise ProductionError(f"{name} broke")
        return result

    def ready(self):
        return self._do("ready", "0" * 40)

    def fetch(self, commit):
        return self._do("fetch", git(self.folder, "rev-parse", f"{commit}^{{tree}}"))

    def back_up(self):
        return self._do("back_up", "backup")

    def use(self, commit):
        self._do("use old" if commit == "0" * 40 else "use new")

    def stop(self):
        self._do("stop")

    def start(self):
        self._do("start")

    def check(self):
        self._do("check")

    def restore(self, _):
        self._do("restore")


@pytest.fixture
def case(settings, incidents, tracer, origin, tmp_path):  # noqa: F811
    """An open pull request that holds exactly the tested fix."""
    folder = shutil.copytree(origin, tmp_path / "remote", ignore=shutil.ignore_patterns(".venv"))
    settings = replace(settings, app_repo=str(folder), approver="owner", create_prs=True, release_approved=True)
    [problem] = active_problems(rule(alert()))
    incident_id = incidents.open(problem, f"00-{'a' * 32}-{'b' * 16}-01")
    git(folder, "switch", "--quiet", "-c", BRANCH)
    (folder / "server/app.py").write_text(FIXED)
    git(folder, "commit", "--quiet", "--all", "-m", "Fix")
    git(folder, "switch", "--quiet", "main")
    workspace = Workspace(settings.data_dir, str(folder), incident_id)
    workspace.prepare()
    workspace.published_tree(BRANCH)  # Brings the commit into the agent's own copy.
    github = LocalGitHub(settings, folder, BRANCH)
    incidents.finish(incident_id, "ready_for_fix", 0.1, REPORT)
    incidents.finish_fix(incident_id, "fix_ready", {**ANSWER, "sensitive": [], "commit": github.head(), "attempts": 1})
    incidents.link_pull(incident_id, {"html_url": "https://github.com/example/shop/pull/1", "number": 1,
                                      "head": {"sha": github.head()}})

    class Case:
        remote, production, id = github, FakeProduction(folder), incident_id

        def go(self, **changes):
            changed = replace(settings, **changes)
            self.remote.settings = changed
            done = review(changed, incidents, tracer, incident_id,
                          connect=lambda _: self.remote, make_production=lambda _: self.production)
            return done, incidents.get(incident_id)["status"]
    return Case()


NORMAL = ["ready", "fetch", "stop", "back_up", "use new", "start", "check"]


def test_an_approved_pull_request_is_released(case, capsys):
    case.remote.approve()
    assert case.go() == (True, "deployed")
    assert case.remote.merges == 1 and case.production.steps == NORMAL
    assert "The fix is in production" in capsys.readouterr().out


@pytest.mark.parametrize("reviews", [
    [], [{"by": "stranger"}], [{"state": "COMMENTED"}], [{"commit": "b" * 40}], [{}, {"state": "CHANGES_REQUESTED"}],
])
def test_an_unapproved_pull_request_is_never_merged(case, reviews):
    for given in reviews:
        case.remote.approve(**given)
    assert case.go() == (False, "pr_open")
    assert case.remote.merges == 0 and case.production.steps == []
    with pytest.raises(GitHubError, match="not merged"):  # The merge function checks for itself too.
        case.remote.merge_if_approved(1, case.remote.head())
    assert case.remote.merges == 0


def test_an_approval_is_not_enough_while_releases_are_off(case):
    case.remote.approve()
    assert case.go(release_approved=False) == (False, "pr_open")
    with pytest.raises(GitHubError, match="RELEASE_APPROVED_PRS"):
        case.remote.merge_if_approved(1, case.remote.head())
    assert case.remote.merges == 0


def test_a_commit_added_after_the_approval_is_not_merged(case):
    case.remote.approve()
    git(case.remote.folder, "switch", "--quiet", BRANCH)
    git(case.remote.folder, "commit", "--quiet", "--allow-empty", "-m", "Sneaky")
    git(case.remote.folder, "switch", "--quiet", "main")
    assert case.go() == (False, "failed") and case.remote.merges == 0


def test_an_approval_withdrawn_at_the_last_moment_counts(case):
    case.remote.approve()
    normal = case.production.ready
    case.production.ready = lambda: (case.remote.approve(state="CHANGES_REQUESTED"), normal())[1]
    assert case.go() == (False, "failed") and case.remote.merges == 0


def test_a_change_on_main_since_the_tests_stops_the_merge(case, capsys):
    case.remote.approve()
    (case.remote.folder / "server/auth.py").write_text("LIFETIME = 1\n")
    git(case.remote.folder, "commit", "--quiet", "--all", "-m", "Other work")
    assert case.go() == (False, "failed") and case.remote.merges == 0
    assert "main has changed" in capsys.readouterr().out


def test_a_change_on_main_during_the_merge_leaves_production_alone(case, capsys):
    def other_work():
        (case.remote.folder / "server/auth.py").write_text("LIFETIME = 1\n")
        git(case.remote.folder, "commit", "--quiet", "--all", "-m", "Other work")

    case.remote.approve()
    case.remote.before_merge = other_work
    assert case.go() == (False, "failed")
    assert case.production.steps == ["ready", "fetch"]
    assert "please revert it" in capsys.readouterr().out


def test_nothing_is_merged_if_production_is_not_ready(case):
    case.remote.approve()
    case.production.fail = ["ready"]
    assert case.go() == (False, "failed") and case.remote.merges == 0


@pytest.mark.parametrize("broken", ["back_up", "use new", "start", "check"])
def test_a_failed_release_goes_back(case, broken, capsys):
    case.remote.approve()
    case.production.fail = [broken]
    assert case.go() == (False, "rolled_back")
    back = ["stop", "use old", "start", "check"] if broken == "back_up" else ["stop", "restore", "use old", "start", "check"]
    assert case.production.steps == NORMAL[:NORMAL.index(broken) + 1] + back
    assert "is back on 0000000 and works" in capsys.readouterr().out


def test_it_says_so_if_going_back_fails(case, capsys):
    case.remote.approve()
    case.production.fail = ["start", "use old"]
    assert case.go() == (False, "failed")
    assert "PRODUCTION IS DOWN" in capsys.readouterr().out


def test_the_branch_is_deleted_after_the_merge(case, capsys):
    git(case.remote.folder, "branch", BRANCH + "8")  # A longer name must not match.
    case.remote.approve()
    assert case.go() == (True, "deployed")
    assert case.remote.deleted == [BRANCH]
    assert f"Deleted the merged branch {BRANCH}" in capsys.readouterr().out
    assert case.remote.delete_merged_branch(1) is None  # Already gone.


def test_the_branch_is_deleted_after_a_rollback_too(case):
    case.remote.approve()
    case.production.fail = ["check"]
    assert case.go() == (False, "rolled_back") and case.remote.deleted == [BRANCH]


def test_the_branch_is_deleted_after_a_merge_by_hand(case):
    git(case.remote.folder, "merge", "--quiet", "--no-ff", "-m", "Merge", BRANCH)
    case.remote.merged_head, case.remote.merges = case.remote.head(), 1
    assert case.go() == (False, "failed") and case.remote.deleted == [BRANCH]


@pytest.mark.parametrize("state", ["open", "closed"])
def test_the_branch_of_an_unmerged_pull_request_stays(case, state):
    case.remote.state = state
    case.go()
    assert case.remote.delete_merged_branch(1) is None and case.remote.deleted == []


@pytest.mark.parametrize("spoil,reason", [
    (lambda r: git(r.folder, "branch", "-f", BRANCH, "main"), "weren't merged"),
    (lambda r: setattr(r, "author", "someone"), "isn't a branch that the agents made"),
    (lambda r: setattr(r, "branch", "main"), "isn't a branch that the agents made"),
])
def test_only_the_agents_own_merged_commits_are_deleted(case, spoil, reason):
    case.remote.approve()
    case.remote.delete_merged_branch, delete = lambda _: None, case.remote.delete_merged_branch
    case.go()
    spoil(case.remote)
    with pytest.raises(GitHubError, match=reason):
        delete(1)
    assert case.remote.deleted == []


def test_a_branch_that_cannot_be_deleted_does_not_spoil_the_release(case, capsys):
    def broken(_):
        raise GitHubError("GitHub can't be reached")

    case.remote.approve()
    case.remote.delete_merged_branch = broken
    assert case.go() == (True, "deployed")
    assert "wasn't deleted" in capsys.readouterr().out


def test_a_closed_pull_request_is_rejected(case, spans):
    case.remote.state = "closed"
    assert case.go() == (False, "rejected")
    [span] = [s for s in spans.get_finished_spans() if s.name == "review"]
    assert span.attributes["review.decision"] == "rejected"


def test_the_same_news_is_told_once(case, capsys):
    case.go()
    case.go()
    assert capsys.readouterr().out.count("hasn't approved") == 1


def test_the_release_joins_the_incident_trace(case, spans):
    case.remote.approve()
    case.go()
    finished = {s.name: s for s in spans.get_finished_spans()}
    assert f"{finished['release'].context.trace_id:032x}" == "a" * 32
    assert finished["release"].attributes["review.decision"] == "approved"
    assert finished["merge"].parent.span_id == finished["release"].context.span_id


def test_an_interrupted_release_is_not_repeated(case, incidents):
    incidents.claim(case.id, "releasing", ("pr_open",))
    assert incidents.release_unfinished() == [case.id]
    assert incidents.get(case.id)["status"] == "failed"


@pytest.mark.parametrize("minutes,active,status", [
    (1, False, "deployed"), (1, True, "deployed"), (11, False, "closed"), (11, True, "failed"),
])
def test_what_happens_after_a_release(case, incidents, minutes, active, status):
    incidents.set_deployed(case.id)
    then = (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()
    incidents._run(lambda db: db.execute("UPDATE incidents SET deployed_at = ?", (then,)))
    follow_up(incidents, {incidents.get(case.id)["key"]} if active else set())
    assert incidents.get(case.id)["status"] == status


# The real production steps, on a tiny app

TINY = '''
import http.server, pathlib
class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401 if self.path == "/api/items" else 200); self.end_headers()
    def log_message(self, *_): pass
http.server.HTTPServer(("127.0.0.1", int(pathlib.Path(".env").read_text())), Page).serve_forever()
'''


RELEASE = Release(
    start=".venv/bin/python -m server", data=("data/app.db", "data/uploads"),
    checks={"/": 200, "/static/main.js": 200, "/api/items": 401},
)


@pytest.fixture
def prod(tmp_path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    folder = tmp_path / "prod"
    (folder / "server").mkdir(parents=True)
    (folder / "server/__main__.py").write_text(TINY)
    (folder / ".gitignore").write_text("data/\n.env\n.venv/\n__pycache__/\n")
    (folder / ".env").write_text(str(port))
    (folder / ".venv/bin").mkdir(parents=True)
    (folder / ".venv/bin/python").symlink_to(sys.executable)
    git(folder, "init", "--quiet", "--initial-branch=main")
    git(folder, "add", "--all")
    git(folder, "commit", "--quiet", "-m", "Start")
    (folder / "data/uploads").mkdir(parents=True)
    with sqlite3.connect(folder / "data/app.db") as db:
        db.execute("CREATE TABLE items (name)")
        db.execute("INSERT INTO items VALUES ('before')")
    made = Production(folder, f"http://127.0.0.1:{port}", str(folder), RELEASE)
    yield made
    try:
        if process := made.running():
            os.kill(process, signal.SIGKILL)
    except ProductionError:
        pass


def test_start_check_and_stop(prod):
    prod.start()
    prod.check()
    assert prod.ready() == git(prod.folder, "rev-parse", "HEAD")
    prod.stop()
    assert prod.running() is None
    with pytest.raises(ProductionError, match="no answer"):
        prod.check(tries=1)


def test_a_crash_at_the_start_is_noticed_at_once(prod):
    (prod.folder / "server/__main__.py").write_text("raise SystemExit(1)")
    prod.start()
    with pytest.raises(ProductionError, match="stopped by itself"):
        prod.check()


def test_a_folder_with_changes_is_not_ready(prod):
    (prod.folder / "server/__main__.py").write_text("changed")
    with pytest.raises(ProductionError, match="aren't in git"):
        prod.ready()


def test_another_program_on_the_port_is_never_stopped(prod, tmp_path):
    other = subprocess.Popen([sys.executable, "-m", "http.server", str(prod.port), "--bind", "127.0.0.1"],
                             cwd=tmp_path, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        with pytest.raises(ProductionError, match="another program"):
            for _ in range(100):
                prod.stop()
                time.sleep(0.1)
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_a_backup_brings_the_data_back_and_keeps_the_newer_data(prod):
    (prod.folder / "data/uploads/a.png").write_text("old picture")
    backup = prod.back_up()
    with sqlite3.connect(prod.folder / "data/app.db") as db:
        db.execute("UPDATE items SET name = 'after'")
    prod.restore(backup)

    def name(folder):
        return sqlite3.connect(folder / "data/app.db").execute("SELECT name FROM items").fetchone()[0]

    assert name(prod.folder) == "before" and name(backup.with_name(backup.name + "-replaced")) == "after"
    assert (backup / "data/uploads/a.png").read_text() == "old picture"
    assert (backup / "data/app.db").stat().st_mode & 0o077 == 0


def test_the_app_never_gets_the_agents_keys(prod, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("GRAFANA_SERVICE_ACCOUNT_TOKEN", "x")
    assert not {"ANTHROPIC_API_KEY", "GRAFANA_SERVICE_ACCOUNT_TOKEN"} & set(prod._env())


@pytest.mark.parametrize("url", ["https://example.com:443", "http://10.0.0.5:8100", "http://127.0.0.1"])
def test_production_must_be_on_this_computer(tmp_path, url):
    with pytest.raises(ProductionError, match="on this computer"):
        Production(tmp_path, url, "x", RELEASE)


def test_any_app_can_be_built_started_and_backed_up(prod):
    """Not Python: a shell build, a config file as data, and a database command."""
    prod.release = Release(
        start="/bin/sleep 30", build=("/bin/mkdir built",), data=("data/settings.json",),
        backup="/bin/cp data/server.sql {backup}/dump", restore="/bin/cp {backup}/dump data/server.sql",
    )
    (prod.folder / "data/settings.json").write_text("old")
    (prod.folder / "data/server.sql").write_text("old rows")
    prod.use("HEAD")
    assert (prod.folder / "built").is_dir()
    backup = prod.back_up()
    (prod.folder / "data/settings.json").write_text("new")
    (prod.folder / "data/server.sql").write_text("new rows")
    prod.restore(backup)
    assert (prod.folder / "data/settings.json").read_text() == "old"
    assert (prod.folder / "data/server.sql").read_text() == "old rows"
    prod.start()
    assert prod.started.args == ["/bin/sleep", "30"]
    prod.started.kill()
    prod.started.wait()


def test_without_release_settings_nothing_is_released(tmp_path):
    with pytest.raises(ProductionError, match=r"no \[release\] section"):
        Production(tmp_path, "http://127.0.0.1:8100", "x", None)
