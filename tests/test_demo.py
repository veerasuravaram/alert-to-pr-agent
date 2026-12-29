"""The demo must work for anyone: no keys, no settings, no network."""

import json
import re
import subprocess

from agent import demo


def test_the_demo_ends_as_recorded(tmp_path, capfd, monkeypatch):
    for name in ("APP_REPO", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, "")  # Put back after the test
        monkeypatch.delenv(name)
    assert demo.run(tmp_path / "demo", pause=0)
    shown = capfd.readouterr().out
    assert "Result: unclear" in shown and "same error on the same line" in shown
    assert re.search(r"Refused by the checks: tests/test_customers.py may not be changed", shown)
    assert "FAILED" in shown and re.search(r"All tests after it: Ran \d+ tests in \S+: OK", shown)
    assert shown.count("not merged") == 3 and shown.count("may be merged") == 1
    assert "was NOT opened" in (tmp_path / "demo/full-log.txt").read_text()


def test_the_demo_app_has_the_bug_and_the_commit_of_the_recording(tmp_path):
    demo.make_app(tmp_path / "app")
    done = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path / "app", capture_output=True, text=True)
    assert done.stdout[:7] in (demo.DEMO / "recording.json").read_text()


def test_the_recording_holds_nothing_private():
    text = (demo.DEMO / "recording.json").read_text()
    assert not re.search(r"/Users/|/private/|glsa_|sk-ant|@(?!localhost)\w+\.com", text)
    assert [step["name"] for step in json.loads(text)["steps"]] == ["devops", "deeper", "coding"]


def test_without_a_mac_it_says_so(monkeypatch, capsys):
    monkeypatch.setattr("agent.demo.shutil.which", lambda name: None)
    assert not demo.run() and "needs a Mac" in capsys.readouterr().out
