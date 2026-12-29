"""Decides whether you approved a pull request. Plain code: no AI and no network."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Verdict:
    state: str  # approved, waiting, changes_requested, rejected, merged or changed
    reason: str


def decide(pull: dict, reviews: list[dict], approver: str, commit: str, branch: str = "main") -> Verdict:
    """Only the approver's latest review counts, and only for the exact commit that was tested."""
    if not approver:
        return Verdict("waiting", "APPROVER is not set")
    if not commit:
        return Verdict("waiting", "the tested commit is unknown")
    if pull.get("merged"):
        return Verdict("merged", "it was already merged on GitHub")
    if pull.get("state") != "open":
        return Verdict("rejected", "the pull request was closed")
    if (pull.get("base") or {}).get("ref") != branch:
        return Verdict("changed", f"it no longer goes into {branch}")
    if (pull.get("head") or {}).get("sha") != commit:
        return Verdict("changed", "it was changed after its tests, so the new version is untested")
    if (pull.get("user") or {}).get("login", "").lower() == approver.lower():
        return Verdict("waiting", "the approver can't approve their own pull request")
    # Comments don't approve or refuse anything. GitHub lists reviews from old to new.
    mine = [
        review for review in reviews
        if (review.get("user") or {}).get("login", "").lower() == approver.lower()
        and review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")
    ]
    if not mine:
        return Verdict("waiting", f"{approver} hasn't approved it yet")
    latest = max(enumerate(mine), key=lambda item: (item[1].get("submitted_at") or "", item[0]))[1]
    if latest["state"] == "CHANGES_REQUESTED":
        return Verdict("changes_requested", f"{approver} asked for changes")
    if latest["state"] != "APPROVED":
        return Verdict("waiting", "the approval was withdrawn")
    if latest.get("commit_id") != commit:
        return Verdict("waiting", "the approval is for another version")
    if pull.get("draft"):
        return Verdict("waiting", "the pull request is still a draft")
    return Verdict("approved", f"{approver} approved commit {commit[:7]}")
