"""Removes keys and personal data before text is saved, traced or shown."""

import os
import re

SECRET_NAMES = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|HEADERS")

KEYS = re.compile(r"\b(?:sk-ant-|glsa_|glc_|gh[pousr]_|github_pat_)[\w-]+|-----BEGIN [A-Z ]*PRIVATE KEY")

PATTERNS = [
    (re.compile(r"\b(?:sk-ant-|glsa_|glc_|gh[pousr]_|github_pat_)[\w-]+"), "<key>"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S), "<key>"),
    (re.compile(r"(?i)\b(bearer|basic)(\s+|%20)[\w.~+/=-]{8,}"), r"\1 <key>"),
    (re.compile(r"\bscrypt\$\S+"), "<password hash>"),
    (re.compile(r"""(?i)\b(password|passwd|secret|token|api_?key|cookie|session)(['"\\]*\s*[=:]\s*['"\\]*)[^\s'",;\\}]+"""), r"\1\2<removed>"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "<email>"),
    (re.compile(r"(?<![\w.:-])(?:\d{4}[ -]){3}\d{1,7}(?![\w-])"), "<card number>"),
    (re.compile(r"(?<![\w.:-])(?:\+\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?![\w-])"), "<phone>"),
    (re.compile(r"/(?:Users|home)/[^/\s\"']+/"), "~/"),
]


def redact(text: str) -> str:
    for name, value in os.environ.items():
        if len(value) >= 8 and SECRET_NAMES.search(name):
            text = text.replace(value, "<key>")
    for pattern, replacement in PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_all(value):
    """Redact every string inside lists and dicts."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [redact_all(item) for item in value]
    if isinstance(value, dict):
        return {key: redact_all(item) for key, item in value.items()}
    return value
