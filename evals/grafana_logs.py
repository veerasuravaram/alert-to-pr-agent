"""Sends an app's error to the local Grafana, the way OpenTelemetry does, and waits until it can be found."""

import json
import secrets
import time
from urllib.error import URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen


class NotReady(Exception):
    """Grafana couldn't take or show the error. This says nothing about the agents."""


def _attributes(values: dict) -> list[dict]:
    return [{"key": key, "value": {"intValue": str(value)} if isinstance(value, int) else {"stringValue": value}}
            for key, value in values.items()]


def send(settings, service: str, environment: str, case, text: str) -> None:
    """Three errors, and three requests to the same route that worked. A case with only a log line gets no trace."""
    if urlsplit(settings.otlp_endpoint).hostname not in ("localhost", "127.0.0.1"):
        raise NotReady("Evals only send their made-up errors to a Grafana on this computer. Check OTEL_EXPORTER_OTLP_ENDPOINT.")
    first, _, stack = text.partition("\n")
    now, with_trace = time.time_ns(), bool(stack.strip())
    resource = {"attributes": _attributes({"service.name": service, "deployment.environment.name": environment})}
    request = {"http.request.method": case.method, "http.route": case.route}
    failed = {**request, "http.response.status_code": 500, "error.type": case.error_type}
    logs, spans = [], []
    for number in range(6):
        at, trace, span, worked = now - (60 - number * 9) * 10**9, secrets.token_hex(16), secrets.token_hex(8), number % 2 == 0
        if not worked:
            details = {"exception.type": case.error_type, "exception.stacktrace": stack.strip()} if with_trace else {}
            logs.append({
                "timeUnixNano": str(at), "severityNumber": 17, "severityText": "ERROR", "body": {"stringValue": first},
                "traceId": trace, "spanId": span, "attributes": _attributes({**failed, **details}),
            })
        if with_trace:
            spans.append({
                "traceId": trace, "spanId": span, "name": f"{case.method} {case.route}", "kind": 2,
                "startTimeUnixNano": str(at - 9_000_000), "endTimeUnixNano": str(at),
                "attributes": _attributes({**request, "http.response.status_code": 200} if worked else failed),
                "status": {} if worked else {"code": 2},
            })
    _post(settings, "logs", {"resourceLogs": [{"resource": resource, "scopeLogs": [{"logRecords": logs}]}]})
    if spans:
        _post(settings, "traces", {"resourceSpans": [{"resource": resource, "scopeSpans": [{"spans": spans}]}]})
    selector = quote(f'{{service_name="{service}", deployment_environment_name="{environment}"}}')
    _wait(settings, f"loki/loki/api/v1/query_range?query={selector}&since=1h", lambda found: found["data"]["result"])
    for span in spans[1::2]:
        _wait(settings, f"tempo/api/traces/{span['traceId']}", bool)


def _post(settings, kind: str, body: dict) -> None:
    request = Request(f"{settings.otlp_endpoint.rstrip('/')}/v1/{kind}", json.dumps(body).encode(), {"content-type": "application/json"})
    try:
        urlopen(request, timeout=10).close()
    except (URLError, OSError) as error:
        raise NotReady(f"The local Grafana doesn't take {kind}: {error}") from None


def _wait(settings, path: str, shows, seconds: int = 60) -> None:
    request = Request(f"{settings.grafana_url}/api/datasources/proxy/uid/{path}", headers={
        "Authorization": f"Bearer {settings.grafana_token}", "Accept": "application/json"})
    problem, end = "it isn't there", time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            with urlopen(request, timeout=10) as answer:
                if shows(json.load(answer)):
                    return
        except (URLError, OSError, ValueError) as error:
            problem = str(error)
        time.sleep(1)
    raise NotReady(f"The error didn't show up in Grafana within {seconds} seconds: {problem}")
