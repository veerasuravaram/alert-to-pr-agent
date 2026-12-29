"""One trace per incident. Its ID is saved, so later steps can join the same trace."""

import json
from pathlib import Path

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter, SimpleSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from .privacy import redact


def make_provider(endpoint: str, data_dir: Path) -> TracerProvider:
    """Send spans to Grafana, and keep a full copy in a file.

    Grafana cuts values longer than 2,048 bytes, and evals will need them whole.
    """
    provider = TracerProvider(resource=Resource.create({"service.name": "alert-to-pr-agent"}))
    url = endpoint.rstrip("/") + "/v1/traces"
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=url, timeout=5)))
    copy = open(data_dir / "traces.jsonl", "a", encoding="utf-8", buffering=1)
    provider.add_span_processor(SimpleSpanProcessor(
        ConsoleSpanExporter(out=copy, formatter=lambda span: span.to_json(indent=None) + "\n")
    ))
    return provider


def saved_context(value: str):
    """Continue the trace that was saved with an incident."""
    return TraceContextTextMapPropagator().extract({"traceparent": value})


def traceparent(span: trace.Span) -> str:
    carrier: dict[str, str] = {}
    TraceContextTextMapPropagator().inject(carrier, trace.set_span_in_context(span))
    return carrier["traceparent"]


def record_tool(
    tracer, name: str, arguments: object, result: object, start: int, end: int, failed: bool = False
) -> None:
    """Add a finished tool call to the current span, with private data removed."""
    span = tracer.start_span(
        f"execute_tool {name}",
        start_time=start,
        attributes={
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.name": name,
            "gen_ai.tool.call.arguments": redact(as_text(arguments)),
            "gen_ai.tool.call.result": redact(as_text(result)),
        },
    )
    if failed:
        span.set_status(trace.StatusCode.ERROR, "The tool returned an error")
    span.end(end)


def as_text(value: object) -> str:
    return value if isinstance(value, str) else json.dumps(value, default=str)
