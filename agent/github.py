"""Uses GitHub through its official MCP server, signed in as the GitHub App.

The server is started with only the tools listed here. None of them can merge.
"""

import json
import re
import time
import urllib.error
import urllib.request

import jwt
from mcp import StdioServerParameters

from .config import Settings
from .mcp_tools import ToolError, call_tool

READ_TOOLS = ["list_pull_requests"]
WRITE_TOOLS = ["create_branch", "push_files", "delete_file", "create_pull_request"]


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

    def _sign_in(self) -> None:
        """Look up the app's own name and its access to this repo. MCP has no tool for this."""
        if self._installation:
            return
        now = int(time.time())
        try:
            token = jwt.encode(
                {"iat": now - 60, "exp": now + 300, "iss": self.settings.github_app_id},
                self.settings.github_key_path.read_text(), algorithm="RS256",
            )
        except Exception:
            raise GitHubError("the GitHub App key can't be read") from None
        app = self._api("/app", token)
        installation = self._api(f"/repos/{self.owner}/{self.repo}/installation", token)
        self._login, self._installation = f"{app['slug']}[bot]", str(installation["id"])

    def _api(self, path: str, token: str) -> dict:
        request = urllib.request.Request("https://api.github.com" + path, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "User-Agent": "alert-to-pr-agent",
        })
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            reason = {401: "refused the app's ID or key", 404: "says the app isn't installed on this repo"}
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
        self._sign_in()
        if name not in READ_TOOLS + WRITE_TOOLS:
            raise GitHubError(f"{name} is not an allowed tool")
        if name in WRITE_TOOLS and not self.settings.create_prs:
            raise GitHubError("CREATE_PRS is not true, so nothing may be written")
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
                "list_pull_requests", state="open", base="main", perPage=100, page=page,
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
