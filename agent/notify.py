"""Tells you what happened. Email or Slack can be added here later."""

from datetime import datetime


def say(message: str) -> None:
    print(f"{datetime.now():%H:%M:%S}  {message}", flush=True)
