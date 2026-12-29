"""Settings, read from environment variables and an optional .env file."""

import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from . import stacks
from .stacks import App, StackError

ROOT = Path(__file__).resolve().parent.parent


class ConfigError(Exception):
    """A setting is missing or wrong. The message never includes a key."""


def load_env_file(path: Path) -> None:
    """Load KEY=VALUE lines. Variables that are already set win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if value:
            os.environ.setdefault(key, value)


def _whole_number(name: str, default: int, least: int) -> int:
    value = os.environ.get(name) or str(default)
    if not value.isdecimal() or int(value) < least:
        raise ConfigError(f"{name} must be a whole number, {least} or more.")
    return int(value)


def _app(path: Path) -> App:
    if os.environ.get("APP_CONFIG") and not path.is_file():
        raise ConfigError(f"APP_CONFIG names a file that doesn't exist: {path}")
    try:
        return stacks.read(path) or App()
    except StackError as error:
        raise ConfigError(str(error)) from None


def _dollars(name: str, default: float) -> float:
    # A mistyped limit stops the program. It must never mean "no limit".
    try:
        usd = float(os.environ.get(name) or default)
    except ValueError:
        usd = math.nan
    if not (math.isfinite(usd) and usd > 0):
        raise ConfigError(f"{name} must be a number above 0, such as 5 or 2.50.")
    return usd


@dataclass(frozen=True)
class Settings:
    max_usd_per_incident: float
    max_usd_per_day: float
    max_fix_attempts: int
    grafana_url: str
    grafana_token: str = field(repr=False)
    alert_rule_uid: str
    poll_seconds: int
    otlp_endpoint: str
    data_dir: Path
    model: str
    app_repo: str
    create_prs: bool
    github_app_id: str
    github_key_path: Path
    github_server: Path
    approver: str
    release_approved: bool
    prod_dir: Path | None
    prod_url: str
    app: App

    @property
    def closed_ports(self) -> tuple[int, ...]:
        """Tests may never reach these on this computer: production, Grafana and its data intake."""
        ports = {4317, 4318}
        for url in (self.prod_url, self.grafana_url, self.otlp_endpoint):
            address = urlsplit(url)
            ports.add(address.port or (443 if address.scheme == "https" else 80))
        return tuple(sorted(ports))

    @classmethod
    def from_env(cls) -> "Settings":
        if not os.environ.get("APP_REPO"):
            raise ConfigError("APP_REPO is not set. It is the address of the app's git repository.")
        return cls(
            max_usd_per_incident=_dollars("MAX_USD_PER_INCIDENT", default=5),
            max_usd_per_day=_dollars("MAX_USD_PER_DAY", default=20),
            max_fix_attempts=_whole_number("MAX_FIX_ATTEMPTS", default=3, least=1),
            grafana_url=(os.environ.get("GRAFANA_URL") or "http://localhost:3000").rstrip("/"),
            grafana_token=os.environ.get("GRAFANA_SERVICE_ACCOUNT_TOKEN", ""),
            alert_rule_uid=os.environ.get("GRAFANA_ALERT_RULE_UID") or "production-server-error",
            poll_seconds=_whole_number("POLL_SECONDS", default=60, least=10),
            otlp_endpoint=os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or "http://localhost:4318",
            data_dir=Path(os.environ.get("DATA_DIR") or ROOT / "data"),
            model=os.environ.get("AGENT_MODEL") or "claude-opus-5-6",
            app_repo=os.environ["APP_REPO"],
            # Anything but the exact word true means: only print.
            create_prs=os.environ.get("CREATE_PRS", "").strip().lower() == "true",
            github_app_id=os.environ.get("GITHUB_APP_ID", ""),
            github_key_path=Path(
                os.environ.get("GITHUB_APP_PRIVATE_KEY_PATH") or "~/.config/devops-agent/github-app.pem"
            ).expanduser(),
            approver=os.environ.get("APPROVER", ""),
            release_approved=os.environ.get("RELEASE_APPROVED_PRS", "").strip().lower() == "true",
            prod_dir=Path(os.environ["PROD_DIR"]).expanduser() if os.environ.get("PROD_DIR") else None,
            prod_url=(os.environ.get("PROD_URL") or "http://127.0.0.1:8100").rstrip("/"),
            app=_app(Path(os.environ.get("APP_CONFIG") or ROOT / "app.toml").expanduser()),
            github_server=Path(os.environ.get("GITHUB_MCP_SERVER") or ROOT / "data/bin/github-mcp-server"),
        )
