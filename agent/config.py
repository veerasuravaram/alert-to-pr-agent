"""Settings, read from environment variables and an optional .env file."""

import math
import os
from dataclasses import dataclass, field
from pathlib import Path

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


@dataclass(frozen=True)
class Settings:
    max_usd_per_incident: float
    max_fix_attempts: int
    grafana_url: str
    grafana_token: str = field(repr=False)
    alert_rule_uid: str
    poll_seconds: int
    otlp_endpoint: str
    data_dir: Path
    model: str
    app_repo: str

    @classmethod
    def from_env(cls) -> "Settings":
        # A mistyped limit stops the program. It must never mean "no limit".
        try:
            usd = float(os.environ.get("MAX_USD_PER_INCIDENT") or 5)
        except ValueError:
            usd = math.nan
        if not (math.isfinite(usd) and usd > 0):
            raise ConfigError("MAX_USD_PER_INCIDENT must be a number above 0, such as 5 or 2.50.")
        return cls(
            max_usd_per_incident=usd,
            max_fix_attempts=_whole_number("MAX_FIX_ATTEMPTS", default=3, least=1),
            grafana_url=(os.environ.get("GRAFANA_URL") or "http://localhost:3000").rstrip("/"),
            grafana_token=os.environ.get("GRAFANA_SERVICE_ACCOUNT_TOKEN", ""),
            alert_rule_uid=os.environ.get("GRAFANA_ALERT_RULE_UID") or "production-server-error",
            poll_seconds=_whole_number("POLL_SECONDS", default=60, least=10),
            otlp_endpoint=os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or "http://localhost:4318",
            data_dir=Path(os.environ.get("DATA_DIR") or ROOT / "data"),
            model=os.environ.get("AGENT_MODEL") or "claude-opus-5-6",
            app_repo=os.environ.get("APP_REPO")
            or "https://github.com/veerasuravaram/order-management.git",
        )
