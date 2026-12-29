"""After your approval: merge, back up, restart, check, and go back if needed. No AI here."""

import json
import time
from datetime import UTC, datetime

from .approval import decide
from .config import Settings
from .github import GitHub, GitHubError
from .incidents import Incidents
from .notify import say
from .privacy import redact
from .production import Production, ProductionError
from .tracing import saved_context
from .workspace import Workspace, WorkspaceError


def _production(settings: Settings) -> Production:
    return Production(settings.prod_dir, settings.prod_url, settings.app_repo, settings.app.release, settings.app.branch)


def review(
    settings: Settings, incidents: Incidents, tracer, incident_id: int,
    connect=GitHub, make_workspace=Workspace, make_production=_production,
) -> bool:
    """Look at one pull request, and release it if you approved it. Return True if it was released."""
    incident = incidents.get(incident_id)
    if incident is None or incident["status"] != "pr_open":
        say(f"Incident {incident_id} has no open pull request.")
        return False
    try:
        github = connect(settings)
        pull, reviews = github.pull_with_reviews(incident["pr_number"])
    except (GitHubError, ValueError, KeyError) as error:
        _tell_once(incidents, incident, f"Can't check the pull request: {redact(str(error))[:300]}")
        return False
    verdict = decide(pull, reviews, settings.approver, incident["pr_commit"], settings.app.branch)
    if verdict.state in ("rejected", "merged", "changed"):
        # A merge by hand isn't released here: its result may differ from what was tested.
        if not incidents.claim(incident_id, "rejected" if verdict.state == "rejected" else "failed", ("pr_open",)):
            return False
    if verdict.state == "merged":
        _delete_branch(tracer, incident, github)
    if verdict.state != "approved":
        if _tell_once(incidents, incident, f"{verdict.state}: {verdict.reason}"):
            with _span(tracer, incident, "review", incident_id) as span:
                span.set_attributes({"review.decision": verdict.state, "review.reason": verdict.reason})
        return False
    if not settings.release_approved:
        _tell_once(incidents, incident, "approved, but RELEASE_APPROVED_PRS is not true, so nothing was merged")
        return False
    if incidents.claim(incident_id, "releasing", ("pr_open",)) is None:
        return False
    with _span(tracer, incident, "release", incident_id) as span:
        span.set_attributes({"review.decision": "approved", "review.reason": verdict.reason})
        status = "failed"
        try:
            status, message = _release(
                settings, tracer, incident, pull["head"]["ref"], github, make_workspace, make_production,
            )
        except Exception as error:
            message = f"The release stopped: {redact(str(error))[:300]}. Please check production"
        span.set_attributes({"incident.status": status, "release.result": message})
    if status == "deployed":
        incidents.set_deployed(incident_id)
    else:
        incidents.set_status(incident_id, status)
    say(f"Incident {incident_id}: {message}.")
    _delete_branch(tracer, incident, github)
    return status == "deployed"


def _delete_branch(tracer, incident, github) -> None:
    """Tidy up after a merge. A problem here never changes the result of the release."""
    with _span(tracer, incident, "delete_branch", incident["id"]) as span:
        try:
            branch = github.delete_merged_branch(incident["pr_number"])
            result = f"deleted {branch}" if branch else "nothing to delete"
            if branch:
                say(f"Deleted the merged branch {branch}.")
        except Exception as error:
            result = redact(str(error))[:300]
            say(f"The branch of incident {incident['id']} wasn't deleted: {result}")
        span.set_attribute("result", result)


def _span(tracer, incident, name, incident_id):
    return tracer.start_as_current_span(
        name, context=saved_context(incident["traceparent"]), attributes={"incident.id": incident_id}
    )


def _tell_once(incidents: Incidents, incident, text: str) -> bool:
    if incident["decision"] == text:
        return False
    incidents.set_decision(incident["id"], text)
    say(f"Pull request for incident {incident['id']}: {text}")
    return True


def _release(settings, tracer, incident, branch, github, make_workspace, make_production) -> tuple[str, str]:
    def step(name, work, *arguments):
        with tracer.start_as_current_span(name) as span:
            result = work(*arguments)
            if isinstance(result, str):
                span.set_attribute("result", result)
            return result

    # Everything that can be checked is checked before the merge.
    if not incident["fix"]:
        return "failed", "Not merged: this pull request was made for an earlier incident, so its tests aren't known here"
    fix = json.loads(incident["fix"])
    try:
        workspace = make_workspace(settings.data_dir, settings.app_repo, incident["id"], settings.app)
        tested = workspace.tree(fix["commit"])
        if workspace.published_tree(settings.app.branch) != workspace.tree(f"{fix['commit']}^"):
            return "failed", f"Not merged: {settings.app.branch} has changed since the tests, so the result would be untested"
        if workspace.published_tree(branch) != tested:
            return "failed", "Not merged: the pull request's files differ from the tested files"
        production = make_production(settings)
        previous = step("check_before", production.ready)
        merged = step("merge", github.merge_if_approved, incident["pr_number"], incident["pr_commit"])
    except (GitHubError, WorkspaceError, ProductionError, OSError, ValueError, KeyError) as error:
        return "failed", f"Not released: {redact(str(error))[:300]}. Production wasn't touched"
    say(f"Merged as {merged[:7]}. Updating production.")

    backup, stopped = None, False
    try:
        if production.fetch(merged) != tested:
            raise ProductionError("the merged files differ from the tested files")
        stopped = True
        step("stop", production.stop)
        backup = step("back_up", production.back_up)
        step("update", production.use, merged)
        step("start", production.start)
        step("check_after", production.check)
        return "deployed", f"The fix is in production as {merged[:7]}, and the app works"
    except Exception as error:
        problem = redact(str(error))[:300]
    note = f"{settings.app.branch} still holds the bad change {merged[:7]}, so please revert it"
    if not stopped:
        return "failed", f"Production wasn't touched: {problem}. {note}"

    say(f"The new version failed: {problem}. Going back to {previous[:7]}.")
    with tracer.start_as_current_span("roll_back") as span:
        try:
            production.stop()
            if backup:  # The new version may have damaged the data without anyone noticing.
                production.restore(backup)
            production.use(previous)
            production.start()
            production.check()
            span.set_attribute("result", "previous version works")
            kept = f" Its data is from just before the update; newer data is in {backup}-replaced." if backup else ""
            return "rolled_back", f"Production is back on {previous[:7]} and works.{kept} On GitHub, {note}"
        except Exception as error:
            again = redact(str(error))[:300]
        span.set_attribute("error.message", again)
    return "failed", f"PRODUCTION IS DOWN. Going back to {previous[:7]} failed too: {again}. {note}"


def follow_up(incidents: Incidents, active_keys: set[str]) -> None:
    """Ten minutes after a release, close the incident if its alert is gone. Speak up if it isn't.
    The alert looks back five minutes, so errors from before the release are out of it by then."""
    for incident_id in incidents.with_status("deployed"):
        incident = incidents.get(incident_id)
        if (datetime.now(UTC) - datetime.fromisoformat(incident["deployed_at"])).total_seconds() < 600:
            continue
        if incident["key"] not in active_keys:
            incidents.close(incident_id)
            say(f"Incident {incident_id} is closed: its alert is clear 10 minutes after the release.")
        else:
            incidents.set_status(incident_id, "failed")
            say(f"Incident {incident_id} needs you: the error still happens after the fix.")


class Reviews:
    """Looks at every open pull request, once per interval."""

    def __init__(self, seconds: int):
        self.seconds, self.last = seconds, 0.0

    def run_if_due(self, settings: Settings, incidents: Incidents, tracer) -> None:
        if self.last and time.monotonic() - self.last < self.seconds:
            return
        self.last = time.monotonic()
        for incident_id in incidents.with_status("pr_open"):
            review(settings, incidents, tracer, incident_id)
