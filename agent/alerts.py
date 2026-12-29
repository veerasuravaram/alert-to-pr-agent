"""Turns Grafana's answer into a list of problems."""

from dataclasses import asdict, dataclass

from .grafana import GrafanaError


def clean(value: object) -> str:
    """Alert text is data from outside: keep it short, printable and on one line."""
    return "".join(c if c.isprintable() else " " for c in str(value))[:200]


@dataclass(frozen=True)
class Problem:
    """What makes two alerts the same problem: the same error on the same route."""

    service: str
    environment: str
    method: str
    route: str
    error_type: str

    @property
    def key(self) -> str:
        return "|".join(asdict(self).values())

    def __str__(self) -> str:
        return f"{self.error_type} on {self.method} {self.route} ({self.environment})"


def active_problems(rule: dict) -> list[Problem]:
    """List the problems that are firing. Raise if the rule itself isn't working."""
    if rule.get("is_paused"):
        raise GrafanaError("The alert rule is paused, so no errors will be found.")
    if rule.get("health") == "error":
        raise GrafanaError("The alert rule can't run its query, so errors may be missed.")
    problems = []
    for alert in rule.get("alerts") or []:
        if not str(alert.get("state", "")).lower().startswith(("alerting", "firing")):
            continue
        labels = alert.get("labels", {})
        names = ("service", "environment", "http_request_method", "http_route", "error_type")
        if missing := [name for name in names if not labels.get(name)]:
            raise GrafanaError(f"An alert has no {', '.join(missing)} label. Check the alert rule.")
        problems.append(Problem(*(clean(labels[name]) for name in names)))
    return problems
