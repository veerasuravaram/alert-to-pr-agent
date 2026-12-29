"""The incident report: its fields, the checks on it, and how it is shown."""

TEXT = {"type": "string"}
NULLABLE_TEXT = {"type": ["string", "null"]}
FIELDS = {
    "what_failed": TEXT,
    "first_seen": {**TEXT, "description": "UTC time of the first error found"},
    "last_seen": {**TEXT, "description": "UTC time of the latest error found"},
    "evidence": {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"source": {"type": "string", "enum": ["log", "trace"]}, "fact": TEXT},
            "required": ["source", "fact"],
            "additionalProperties": False,
        },
    },
    "trace_id": {**NULLABLE_TEXT, "description": "The trace that shows the error best"},
    "cause_is_clear": {"type": "boolean"},
    "likely_cause": {**TEXT, "description": "The cause, or what is known if it isn't clear"},
    "code_file": {**NULLABLE_TEXT, "description": "Path inside the project, such as server/items.py"},
    "code_line": {"type": ["integer", "null"]},
    "needs_code_fix": {"type": "boolean"},
    "missing_information": {
        "type": "array", "items": TEXT, "description": "What would settle an unclear cause",
    },
}
SCHEMA = {
    "type": "object",
    "properties": FIELDS,
    "required": list(FIELDS),
    "additionalProperties": False,
}


def doubts(report: dict, seen: str) -> list[str]:
    """Check a "clear" cause against what the tools returned. The model can't skip this."""
    found = []
    if not report["trace_id"] or report["trace_id"] not in seen:
        found.append("The trace ID in the report wasn't in anything Grafana returned.")
    file, line = report["code_file"], report["code_line"]
    if not file or not line or not any(
        file in row and f"line {line}," in row for row in seen.replace("\\n", "\n").splitlines()
    ):
        found.append("The code location in the report wasn't in any stack trace Grafana returned.")
    if not report["evidence"]:
        found.append("The report gives no evidence.")
    return found


def status_for(report: dict) -> str:
    """Only a clear cause that needs a code change goes on to the coding agent."""
    return "ready_for_fix" if report["cause_is_clear"] and report["needs_code_fix"] else "reported"


def render(incident, report: dict) -> str:
    if not report["cause_is_clear"]:
        result = "The cause is unclear, so no fix will be tried. This one needs you."
    elif not report["needs_code_fix"]:
        result = "The cause is clear, and it doesn't need a code change."
    else:
        result = "The cause is clear and needs a code change."
    where = f"{report['code_file']}, line {report['code_line']}" if report["code_file"] else "unknown"
    lines = [
        f"# Incident {incident['id']}: {incident['title']}",
        "", result, "",
        "## What failed", "", report["what_failed"], "",
        f"- First seen: {report['first_seen']}",
        f"- Last seen: {report['last_seen']}",
        f"- Trace ID: {report['trace_id'] or 'none found'}",
        f"- Code: {where}",
        "", "## Likely cause" if report["cause_is_clear"] else "## What is known", "",
        report["likely_cause"],
        "", "## Evidence", "",
        *[f"- {item['source'].capitalize()}: {item['fact']}" for item in report["evidence"]],
    ]
    if report["missing_information"]:
        lines += ["", "## Still missing", "", *[f"- {item}" for item in report["missing_information"]]]
    return "\n".join(lines)
