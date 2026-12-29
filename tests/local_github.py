"""GitHub's part, played by a git repo on this computer. The approval check in between is the real one."""

import json
import subprocess

from agent.github import MERGE_TOOL, GitHub, GitHubError


def git(folder, *arguments):
    return subprocess.run(
        ["git", "-c", "user.name=bot", "-c", "user.email=bot@localhost", *arguments],
        cwd=folder, check=True, capture_output=True, text=True,
    ).stdout.strip()


class LocalGitHub(GitHub):
    def __init__(self, settings, folder, branch):
        self.settings, self.folder, self.branch = settings, folder, branch
        self.reviews, self.state, self.merges, self.before_merge = [], "open", 0, lambda: None

    def head(self):
        return git(self.folder, "rev-parse", self.branch)

    def approve(self, by="owner", state="APPROVED", commit=None):
        self.reviews.append({
            "user": {"login": by}, "state": state, "commit_id": commit or self.head(),
            "submitted_at": f"2026-12-29T10:00:{len(self.reviews):02}Z",
        })

    def _run(self, name, arguments):
        if name == MERGE_TOOL:
            self.before_merge()
            if arguments["expectedHeadSha"] != self.head():
                raise GitHubError("Head branch was modified")
            git(self.folder, "merge", "--quiet", "--no-ff", "-m", "Merge", self.branch)
            self.merges += 1
            return json.dumps({"merged": True, "sha": git(self.folder, "rev-parse", "main")})
        if arguments["method"] == "get_reviews":
            return json.dumps(self.reviews if arguments["page"] == 1 else [])
        return json.dumps({
            "number": 1, "state": self.state, "merged": False, "draft": False, "user": {"login": "agent[bot]"},
            "head": {"ref": self.branch, "sha": self.head()}, "base": {"ref": "main"},
        })
