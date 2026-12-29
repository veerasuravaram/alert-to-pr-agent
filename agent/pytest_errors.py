"""A pytest add-on. It shows the server errors that a Python app logs with OpenTelemetry fields.

Python's logging leaves such fields out of the text, so a test run wouldn't show them.
"""

import logging

import pytest

NAMES = ("error.type", "http.request.method", "http.route", "exception.stacktrace")


class Errors(logging.Handler):
    def __init__(self):
        super().__init__()
        self.found = []

    def emit(self, record):
        if getattr(record, "error.type", None):
            self.found.append([str(getattr(record, name, "")) for name in NAMES])


errors = Errors()


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_call():
    logging.getLogger().addHandler(errors)


def pytest_terminal_summary(terminalreporter):
    for kind, method, route, stack in errors.found[-10:]:
        terminalreporter.write_line(f"SERVER ERROR: {kind} on {method} {route}\n{stack}")
