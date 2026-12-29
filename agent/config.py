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


@dataclass(frozen=True)
class Settings:
    max_usd_per_incident: float
    max_fix_attempts: int
    grafana_url: str
    grafana_token: str = field(repr=False)

    @classmethod
    def from_env(cls) -> "Settings":
        # A mistyped limit stops the program. It must never mean "no limit".
        try:
            usd = float(os.environ.get("MAX_USD_PER_INCIDENT") or 5)
        except ValueError:
            usd = math.nan
        if not (math.isfinite(usd) and usd > 0):
            raise ConfigError("MAX_USD_PER_INCIDENT must be a number above 0, such as 5 or 2.50.")
        attempts = os.environ.get("MAX_FIX_ATTEMPTS") or "3"
        if not attempts.isdecimal() or int(attempts) < 1:
            raise ConfigError("MAX_FIX_ATTEMPTS must be a whole number, 1 or more.")
        return cls(
            max_usd_per_incident=usd,
            max_fix_attempts=int(attempts),
            grafana_url=(os.environ.get("GRAFANA_URL") or "http://localhost:3000").rstrip("/"),
            grafana_token=os.environ.get("GRAFANA_SERVICE_ACCOUNT_TOKEN", ""),
        )
