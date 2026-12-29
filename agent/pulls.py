"""Turns a checked fix into a pull request. All of this is normal code, not the AI."""

import hashlib
import json
import re
import time

from .config import Settings
from .github import GitHub, GitHubError
from .incidents import Incidents
from .notify import pull_ready, say
from .privacy import redact
from .tracing import record_tool, saved_context
from .workspace import Workspace, WorkspaceError


def problem_id(incident) -> str:
    """The same for every incident with the same problem."""
    return hashlib.sha256(incident["key"].encode()).hexdigest()[:16]


def plain(text: str) -> str:
    """Text from an AI, on a public page: no mentions, links, pictures, HTML or issue commands."""
    parts = re.split(r"(`[^`\n]+`)", " ".join(redact(text).split()))
    for index in range(0, len(parts), 2):  # Text inside `code` is already shown as it is.
        part = parts[index].replace("&", "&amp;").replace("<", "&lt;").replace("`", "'")
        part = re.sub(r"([\[\]!*_|~\\])", r"\\\1", part)
        part = re.sub(r"([@#])(?=\w)", "\\1\u200b", part)
        parts[index] = re.sub(r"(?i)(://|\bwww\.)", lambda found: found[0][0] + "\u200b" + found[0][1:], part)
    return "".join(parts)


def title_for(fix: dict) -> str:
    return re.sub(r"([@#])(?=\w)", "\\1\u200b", " ".join(redact(fix["title"]).split()))[:100]


def body_for(incident, report: dict, fix: dict) -> str:
    def bullets(items):
        return [f"- {plain(item)}" for item in items]

    lines = ["> Opened by an AI agent. A person must review it before it is merged.", ""]
    if fix["sensitive"]:
        lines += [f"> **Look closely:** this change touches {', '.join(fix['sensitive'])}.", ""]
    lines += [
        "## Cause", "", plain(fix["cause"]), "",
        "## Evidence", "",
        f"- Error: `{redact(incident['title']).replace('`', '')}`",
        f"- First seen {plain(report['first_seen'])}, last seen {plain(report['last_seen'])}",
        f"- Trace ID: `{re.sub(r'[^0-9a-f]', '', report['trace_id'] or '')}`",
        *bullets(f"{item['source'].capitalize()}: {item['fact']}" for item in report["evidence"]),
        *_proof(report), "",
        "## Changes", "", *bullets(fix["changes"]), "",
        "## Test results", "",
        "Checked by code on exactly this commit:", "",
        f"- {plain(fix['tests'])}",
        "- The new test fails on the old code with this same server error.",
        "- No existing test, test setting or library was changed.", "",
        "## Risks", "", *(bullets(fix["risks"]) or ["- None named by the agent."]), "",
        "---",
        f"Incident {incident['id']} · Problem ID: `{problem_id(incident)}` · Fix attempts: {fix['attempts']}",
    ]
    return "\n".join(lines)


def _proof(report: dict) -> list[str]:
    """What the deeper investigation adds, if there was one."""
    lines = []
    if report.get("reproduction"):
        lines.append(f"- Proof: before the fix, code checked that a test causes the same error on the same line of "
                     f"version `{report['version']}`.")
    if report.get("introduced_by"):
        lines.append(f"- Came in with commit {report['introduced_by']}")
    return lines


def find_existing(github: GitHub, incident) -> dict | None:
    marker = f"Problem ID: `{problem_id(incident)}`"
    return next((pull for pull in github.own_open_pulls() if marker in (pull.get("body") or "")), None)


def already_open(settings: Settings, incidents: Incidents, incident_id: int, connect=GitHub) -> bool:
    """Skip a problem that already has an open pull request, before anything is spent on it."""
    if not settings.create_prs:
        return False
    incident = incidents.get(incident_id)
    try:
        pull = find_existing(connect(settings), incident)
    except GitHubError as error:
        # The report is still useful, and this is checked again before a pull request is opened.
        say(f"Can't look for an earlier pull request: {error}")
        return False
    if not pull:
        return False
    incidents.link_pull(incident_id, pull)
    say(f"Incident {incident_id} is skipped, because it already has a pull request: {pull['html_url']}")
    return True


def open_pull(
    settings: Settings, incidents: Incidents, tracer, incident_id: int,
    connect=GitHub, make_workspace=Workspace,
) -> bool:
    """Open the pull request for a checked fix, or print it if real ones are off."""
    incident = incidents.claim(incident_id, "opening_pr", ("fix_ready",))
    if incident is None:
        say(f"Incident {incident_id} has no checked fix waiting for a pull request.")
        return False
    report, fix = json.loads(incident["report"]), json.loads(incident["fix"])
    title, body = title_for(fix), body_for(incident, report, fix)
    with tracer.start_as_current_span(
        "pull_request", context=saved_context(incident["traceparent"]),
        attributes={"incident.id": incident_id, "pull_request.title": title, "pull_request.real": settings.create_prs},
    ) as span:
        if not settings.create_prs:
            incidents.set_status(incident_id, "fix_ready")
            say(f"This pull request was NOT opened, because CREATE_PRS is not true:\n\n# {title}\n\n{body}\n")
            return True
        try:
            pull = _open(connect(settings), tracer, incident, fix, title, body, make_workspace, settings)
        except (GitHubError, WorkspaceError, OSError, ValueError, KeyError) as error:
            reason = redact(str(error))[:300]
            span.set_attribute("error.message", reason)
            incidents.set_status(incident_id, "fix_ready")
            say(f"Incident {incident_id} has a fix, but no pull request: {reason}. "
                f"To try again: python -m agent pr {incident_id}")
            return False
        incidents.link_pull(incident_id, pull)
        span.set_attributes({
            "pull_request.url": pull["html_url"], "pull_request.commit": pull["head"]["sha"],
            "incident.status": "pr_open",
        })
    pull_ready(title, pull["html_url"])
    return True


def _open(github, tracer, incident, fix, title, body, make_workspace, settings) -> dict:
    def call(name, **arguments):
        start, answer = time.time_ns(), None
        try:
            answer = github.call(name, **arguments)
        finally:
            record_tool(tracer, name, arguments, answer or "failed", start, time.time_ns(), answer is None)

    existing = find_existing(github, incident)
    main = settings.app.branch
    workspace = make_workspace(settings.data_dir, settings.app_repo, incident["id"], settings.app)
    commit = fix["commit"]
    branch = f"fix/incident-{incident['id']}-{commit[:7]}"
    wanted = workspace.tree(commit)
    if existing and workspace.published_tree(existing["head"]["ref"]) == wanted:
        return existing
    if workspace.published_tree(branch) != wanted:
        if workspace.published_tree(main) != workspace.tree(f"{commit}^"):
            raise GitHubError(f"{main} has changed since the fix was checked, so run the fix again")
        if workspace.published_tree(branch) is None:
            call("create_branch", branch=branch, from_branch=main)
        written, deleted = workspace.contents(commit)
        call("push_files", branch=branch, message=title, files=written)
        for path in deleted:
            call("delete_file", branch=branch, message=f"Delete {path}", path=path)
        # What is on GitHub must be, byte for byte, what passed the checks.
        if workspace.published_tree(branch, tries=5, wanted=wanted) != wanted:
            raise GitHubError(f"branch {branch} on GitHub differs from the checked fix, so no pull request was opened")
    call("create_pull_request", title=title, body=body, head=branch, base=main, maintainer_can_modify=False)
    for _ in range(5):
        for pull in github.own_open_pulls():
            if pull["head"]["ref"] == branch:
                _after_opening(call, settings, pull, existing)
                return pull
        time.sleep(1)
    raise GitHubError("the pull request was created but can't be found yet")


def _after_opening(call, settings, pull, replaced) -> None:
    """Extras. If one fails, the pull request still stands."""
    if settings.approver:  # GitHub then notifies you itself.
        try:
            call("update_pull_request", pullNumber=pull["number"], reviewers=[settings.approver])
        except GitHubError as error:
            say(f"The pull request is open, but your review couldn't be requested: {redact(str(error))[:300]}")
    if replaced:  # One problem keeps one open pull request.
        try:
            call("update_pull_request", pullNumber=replaced["number"], state="closed")
            say(f"Closed the older pull request, because this one replaces it: {replaced['html_url']}")
        except GitHubError as error:
            say(f"Please close the older pull request {replaced['html_url']}: {redact(str(error))[:300]}")
