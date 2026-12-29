"""Tells you what happened. Email or Slack can be added here later."""

from datetime import datetime


def pull_ready(title: str, url: str) -> None:
    say(f"Pull request ready for your review: {title}\n          {url}")


def say(message: str) -> None:
    print(f"{datetime.now():%H:%M:%S}  {message}", flush=True)
