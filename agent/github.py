"""Uses GitHub through its official MCP server, signed in as the GitHub App.

The server is started with one tool at a time. The merge tool is used in one place only,
merge_if_approved, right after that function has checked the approval itself.
"""

import json
import re
import time
import urllib.error
import urllib.request

import jwt
from mcp import StdioServerParameters

from .approval import decide
from .config import Settings
from .mcp_tools import ToolError, call_tool

READ_TOOLS = ["list_pull_requests", "pull_request_read"]
WRITE_TOOLS = ["create_branch", "push_files", "delete_file", "create_pull_request", "update_pull_request"]
MERGE_TOOL = "merge_pull_request"
OWN_BRANCH = re.compile(r"fix/incident-\d+-[0-9a-f]{7}")


class GitHubError(Exception):
    """GitHub couldn't be used. The message never includes a key."""


def repo_name(address: str) -> tuple[str, str] | None:
    """Read owner and name from a github.com address. None for any other place."""
    found = re.fullmatch(
        r"(?:https://github\.com/|git@github\.com:)([\w.-]+)/([\w.-]+?)(?:\.git)?/?", address.strip()
    )
    return (found[1], found[2]) if found else None


class GitHub:
    def __init__(self, settings: Settings):
        self.settings = settings
        name = repo_name(settings.app_repo)
        if not name:
            raise GitHubError("APP_REPO is not a github.com address")
        self.owner, self.repo = name
        if not settings.github_app_id.isdecimal():
            raise GitHubError("GITHUB_APP_ID is not set")
        if not settings.github_key_path.is_file():
            raise GitHubError(f"the GitHub App key is not at {settings.github_key_path}")
        if not settings.github_server.is_file():
            raise GitHubError(f"GitHub's MCP server is not at {settings.github_server}")
        self._login = ""
        self._installation = ""

    def _app_token(self) -> str:
        now = int(time.time())
        try:
            return jwt.encode(
                {"iat": now - 60, "exp": now + 300, "iss": self.settings.github_app_id},
                self.settings.github_key_path.read_text(), algorithm="RS256",
            )
        except Exception:
            raise GitHubError("the GitHub App key can't be read") from None

    def _sign_in(self) -> None:
        """Look up the app's own name and its access to this repo. MCP has no tool for this."""
        if self._installation:
            return
        token = self._app_token()
        app = self._api("/app", token)
        installation = self._api(f"/repos/{self.owner}/{self.repo}/installation", token)
        self._login, self._installation = f"{app['slug']}[bot]", str(installation["id"])

    def _api(self, path: str, token: str, method: str = "GET", body: dict | None = None) -> dict:
        data = json.dumps(body).encode() if body else None
        request = urllib.request.Request("https://api.github.com" + path, data, method=method, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "User-Agent": "alert-to-pr-agent",
        })
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read() or "{}")
        except urllib.error.HTTPError as error:
            reason = {401: "refused the app's ID or key"}
            if path.endswith("/installation"):
                reason[404] = "says the app isn't installed on this repo"
            raise GitHubError(f"GitHub {reason.get(error.code, f'answered with {error.code}')}") from None
        except OSError:
            raise GitHubError("GitHub can't be reached") from None

    def server(self, tools: list[str]) -> StdioServerParameters:
        return StdioServerParameters(
            command=str(self.settings.github_server),
            args=[
                "stdio", "--tools", ",".join(tools),
                "--app-id", self.settings.github_app_id,
                "--app-installation-id", self._installation,
                "--app-private-key-path", str(self.settings.github_key_path),
            ],
        )

    def call(self, name: str, **arguments) -> str:
        if name not in READ_TOOLS + WRITE_TOOLS:
            raise GitHubError(f"{name} is not an allowed tool")
        if name in WRITE_TOOLS and not self.settings.create_prs:
            raise GitHubError("CREATE_PRS is not true, so nothing may be written")
        return self._run(name, arguments)

    def _run(self, name: str, arguments: dict) -> str:
        self._sign_in()
        try:
            return call_tool(
                self.server([name]), name, {"owner": self.owner, "repo": self.repo, **arguments}
            )
        except ToolError as error:
            raise GitHubError(f"{name} failed: {str(error)[:300]}") from None

    def own_open_pulls(self) -> list[dict]:
        """Open pull requests made by this app from this repo. Anyone can open one on a
        public repo, so others must not be able to make the agents skip a problem."""
        found = []
        for page in range(1, 11):
            answer = json.loads(self.call(
                "list_pull_requests", state="open", base=self.settings.app.branch, perPage=100, page=page,
            )) or []
            pulls = answer if isinstance(answer, list) else answer["pull_requests"]
            found += pulls
            if len(pulls) < 100:
                break
        full_name = f"{self.owner}/{self.repo}".lower()
        return [
            pull for pull in found
            if pull["user"]["login"] == self._login
            and ((pull["head"].get("repo") or {}).get("full_name") or full_name).lower() == full_name
        ]

    def pull_with_reviews(self, number: int) -> tuple[dict, list[dict]]:
        pull = json.loads(self.call("pull_request_read", method="get", pullNumber=number))
        reviews: list[dict] = []
        for page in range(1, 11):
            found = json.loads(self.call(
                "pull_request_read", method="get_reviews", pullNumber=number, page=page, perPage=100,
            )) or []
            reviews += found
            if len(found) < 100:
                return pull, reviews
        raise GitHubError(f"pull request {number} has too many reviews to check")

    def merge_if_approved(self, number: int, commit: str) -> str:
        """The only way to merge. Reads the approval again, just before merging."""
        if not self.settings.release_approved:
            raise GitHubError("RELEASE_APPROVED_PRS is not true, so nothing may be merged")
        pull, reviews = self.pull_with_reviews(number)
        verdict = decide(pull, reviews, self.settings.approver, commit, self.settings.app.branch)
        if verdict.state != "approved":
            raise GitHubError(f"not merged: {verdict.reason}")
        # GitHub itself refuses if the pull request changes between this check and the merge.
        answer = json.loads(self._run(MERGE_TOOL, {
            "pullNumber": number, "expectedHeadSha": commit, "merge_method": "merge",
        }))
        answer = answer.get("result", answer)
        if not answer.get("merged") or not re.fullmatch(r"[0-9a-f]{40}", answer.get("sha") or ""):
            raise GitHubError("GitHub didn't confirm the merge")
        return answer["sha"]

    def delete_merged_branch(self, number: int) -> str | None:
        """Delete the branch of a merged pull request. Return its name, or None if there is
        nothing to delete. The official MCP server has no tool for this, so it asks GitHub's API."""
        if not self.settings.create_prs:
            raise GitHubError("CREATE_PRS is not true, so nothing may be deleted")
        self._sign_in()
        pull = json.loads(self.call("pull_request_read", method="get", pullNumber=number))
        if not pull.get("merged"):
            return None
        branch, commit = pull["head"]["ref"], pull["head"]["sha"]
        if pull["user"]["login"] != self._login or not OWN_BRANCH.fullmatch(branch):
            raise GitHubError(f"{branch} isn't a branch that the agents made")
        repo = f"/repos/{self.owner}/{self.repo}"
        token = self._api(
            f"/app/installations/{self._installation}/access_tokens", self._app_token(), "POST",
            {"repositories": [self.repo], "permissions": {"contents": "write"}},
        )["token"]
        # An empty list means that it is already gone.
        found = [ref for ref in self._api(f"{repo}/git/matching-refs/heads/{branch}", token)
                 if ref["ref"] == f"refs/heads/{branch}"]
        if not found:
            return None
        if found[0]["object"]["sha"] != commit:
            raise GitHubError(f"{branch} has commits that weren't merged")
        self._api(f"{repo}/git/refs/heads/{branch}", token, "DELETE")
        return branch
