import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agent.config import Settings
from agent.incidents import Incidents


def alert(route="/api/items", error="KeyError", state="Alerting", **changes):
    """The shape that Grafana's MCP server really returned."""
    labels = {
        "__alert_rule_uid__": "production-server-error", "alertname": "Production server error",
        "environment": "production", "service": "order-management", "severity": "critical",
        "http_request_method": "POST", "http_route": route, "error_type": error, **changes,
    }
    return {"labels": labels, "state": state, "activeAt": "2026-12-29T14:05:10Z", "value": "1e+00"}


def rule(*alerts, **changes):
    return {"uid": "production-server-error", "health": "ok", "is_paused": False,
            "alerts": list(alerts), **changes}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("APP_REPO", "https://github.com/example/shop.git")
    monkeypatch.setenv("GRAFANA_SERVICE_ACCOUNT_TOKEN", "example-token")
    monkeypatch.setenv("GITHUB_APP_PRIVATE_KEY_PATH", str(tmp_path / "missing.pem"))
    return Settings.from_env()


@pytest.fixture
def incidents(settings):
    return Incidents(settings.data_dir)


@pytest.fixture
def spans():
    return InMemorySpanExporter()


@pytest.fixture
def tracer(spans):
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    return provider.get_tracer("test")
