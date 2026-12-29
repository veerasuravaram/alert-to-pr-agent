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
        self.owner, self.repo, self._login, self._installation = "example", "shop", "agent[bot]", "9"
        self.commit, self.author, self.deleted = self.head(), "agent[bot]", []
        self.reviews, self.state, self.merges, self.before_merge = [], "open", 0, lambda: None
        self.merged_head = None

    def head(self):
        try:
            self.commit = git(self.folder, "rev-parse", "--verify", f"refs/heads/{self.branch}")
        except subprocess.CalledProcessError:
            pass  # The branch is gone, but GitHub still remembers its last commit.
        return self.commit

    def _app_token(self):
        return "app-token"

    def _api(self, path, token, method="GET", body=None):
        if path.endswith("/access_tokens"):
            assert body == {"repositories": ["shop"], "permissions": {"contents": "write"}}
            return {"token": "short-lived"}
        assert token == "short-lived"
        name = path.split("/heads/")[1]
        if method == "DELETE":
            git(self.folder, "branch", "-D", name)
            self.deleted.append(name)
            return {}
        listed = git(self.folder, "for-each-ref", "--format=%(refname) %(objectname)", f"refs/heads/{name}*")
        return [{"ref": line.split()[0], "object": {"sha": line.split()[1]}} for line in listed.splitlines()]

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
            self.merged_head = self.head()
            return json.dumps({"merged": True, "sha": git(self.folder, "rev-parse", "main")})
        if arguments["method"] == "get_reviews":
            return json.dumps(self.reviews if arguments["page"] == 1 else [])
        return json.dumps({
            "number": 1, "state": self.state, "merged": self.merges > 0, "draft": False, "user": {"login": self.author},
            "head": {"ref": self.branch, "sha": self.merged_head or self.head()}, "base": {"ref": "main"},
        })
