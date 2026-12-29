"""Finds an error in the text of logs, traces and test runs, in the format of any language."""

import re

NEAR = 3000  # Characters between an error's name and its line in one stack trace


def names_line(text: str, file: str, line: int) -> bool:
    """Does the text name this line of code?

    Python writes: File "a/b.py", line 4, · Java (B.java:4) · most others a/b.js:4 · .NET a/B.cs:line 4
    """
    return bool(_places(text, file, line))


def _places(text: str, file: str, line: int | None) -> list[int]:
    name = re.escape(file.rsplit("/", 1)[-1])  # Java gives no folder.
    ending = rf'(?:\\*", line |:line |[:(]){line}(?!\d)' if line else ""
    return [found.start() for found in re.finditer(rf"(?<![\w.-]){name}{ending}", text)]


def shows_error(text: str, error_type: str, file: str, line: int | None = None) -> bool:
    """Does the text show this type of error at this place?"""
    name = short(error_type)
    types = [found.start() for found in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", text)]
    return any(abs(a - b) <= NEAR for a in types for b in _places(text, file, line))


def short(error_type: str) -> str:
    """java.lang.NullPointerException is shown as NullPointerException by some tools."""
    return re.split(r"[.\\]|::", error_type.lstrip("*"))[-1] or error_type


# Test tools end with a line such as: 1 failed, 2 passed · # fail 1 · Tests run: 3, Failures: 1 · FAIL shop/api
RESULT = re.compile(
    r"\d+ (?:passed|failed|passing|failing|errors?|pass|fail|tests?|runs?|examples?)\b"
    r"|(?:pass|fail)\w*:? +\d+|Tests run: \d|test result: |^(?:ok|FAIL)\s+\S|^(?:OK|FAILED)(?: \(.*\))?$", re.I | re.M)
START = "$ "


def summary(output: str) -> str:
    """The result line of each test command."""
    found = []
    for part in re.split(rf"^{re.escape(START)}", output, flags=re.M):
        lines = [line.strip().strip("=# ") for line in part.splitlines() if RESULT.search(line)]
        counts = [line for line in lines if re.fullmatch(r"(?:\S )?(?:pass|fail) \d+", line)]
        if len(lines) > 1 and re.fullmatch(r"(?:OK|FAILED)(?: \(.*\))?", lines[-1]):  # Python's unittest
            found.append(f"{lines[-2]}: {lines[-1]}")
        elif lines:
            found.append(", ".join(counts[-2:]) if counts else lines[-1][:200])
    return "; ".join(found) or "no summary line"
