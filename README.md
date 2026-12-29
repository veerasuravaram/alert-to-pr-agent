# Alert to PR agent

[![Tests](https://github.com/veerasuravaram/alert-to-pr-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/veerasuravaram/alert-to-pr-agent/actions/workflows/tests.yml)

Two AI agents that turn a production error into a pull request. One investigates the error in Grafana, the other fixes the code. A person reviews every change. It runs on your own computer.

**See it work:** [this pull request](https://github.com/veerasuravaram/order-management/pull/1) was opened by the agents 1 minute 43 seconds after an error in the [demo app](https://github.com/veerasuravaram/order-management), for about $0.27 in Claude usage. The bug was added on purpose. Eleven seconds after a person approved the fix, it was merged and running in the demo's production copy.

```mermaid
flowchart TD
    app[Web app in production] -->|error logs and traces| grafana[Grafana]
    grafana -->|alert| watcher[Watcher]
    watcher -->|one incident per problem| devops[DevOps agent: finds the cause]
    grafana -.->|logs and traces, read-only| devops
    devops -->|unclear cause| report[Report only, no fix]
    devops -->|clear cause| coding[Coding agent: writes a test and a fix]
    coding --> checks{Checks in normal code}
    checks -->|refused, up to 3 attempts| coding
    checks -->|passed| pr[Pull request on GitHub]
    pr --> person{A person reviews it}
    person -->|closed| stop[Nothing is released]
    person -->|approved| release[Merge, back up, restart, check]
    release -->|works| app
    release -->|fails| back[Go back to the previous version]
```

Only the two agents use AI. Normal code does everything else, including the approval check and the merge. Each incident is one OpenTelemetry trace, with every tool call, token count and cost.

**Jump to:** [Run it](#run-it) · [How it works](#how-it-works) · [Get told about pull requests](#get-told-about-pull-requests) · [Settings](#settings) · [Safety](#safety) · [Limits](#limits)

Built with Python, the Claude Agent SDK, the official Grafana and GitHub MCP servers, OpenTelemetry and SQLite.

## Run it

You need a Mac, [uv](https://docs.astral.sh/uv/), [Bun](https://bun.sh), a Claude API key, and Grafana with Loki and Tempo. The [grafana/otel-lgtm](https://github.com/grafana/docker-otel-lgtm) Docker image has all three. Set up Grafana and GitHub first, as described below.

```sh
cp .env.example .env     # then fill it in
uv run python -m agent watch
```

| Command | What it does |
| --- | --- |
| `uv run python -m agent watch` | Checks for alerts every minute, then investigates and fixes new incidents, which costs money. Stop it with Ctrl+C |
| `uv run python -m agent incidents` | Lists incidents, with their status and cost |
| `uv run python -m agent report 1` | Shows the report for incident 1, and its fix |
| `uv run python -m agent fix 1` | Tries again to fix incident 1, within what is left of its limit, then prints or opens the pull request |
| `uv run python -m agent investigate 1` | Investigates incident 1 again, within what is left of its limit |
| `uv run python -m agent pr 1` | Prints or opens the pull request for incident 1 |
| `uv run python -m agent release 1` | Checks the pull request of incident 1, and releases it if you approved it |
| `uv run python -m agent close 1` | Closes incident 1, so the same problem can open a new one |
| `uv run pytest` | Runs the tests |

## How it works

1. The app sends each server error to Grafana as a log line with its route and error type.
2. The `Production server error` alert rule counts those lines over the last 5 minutes, once a minute.
3. The watcher asks the official Grafana MCP server which alerts are active.
4. The same error type on the same route is one problem. If it already has an open incident, the watcher only notes that it was seen again.
5. A new incident starts a trace, and its ID is saved so that later steps can join it.
6. The DevOps agent reads the logs and traces, and writes a report. Its status is then one of these:
   - `ready_for_fix`: the cause is clear and needs a code change.
   - `reported`: the cause is unclear, or no code change is needed.
   - `failed`: there is no report. It isn't retried by itself.
7. The coding agent takes a `ready_for_fix` incident. In a fresh copy of the app, it writes a test that reproduces the error, fixes the code and runs the tests.
8. Normal code checks the fix. A refused fix goes back to the agent with the reasons, up to `MAX_FIX_ATTEMPTS` times. The status is then `fix_ready` or `failed`.
9. Normal code writes the pull request and, if `CREATE_PRS=true`, opens it through the official GitHub MCP server. The status is then `pr_open`.
10. Normal code watches the pull request. If you approve it and `RELEASE_APPROVED_PRS=true`, it merges, backs up the data, restarts production and checks it. The status is then `deployed`, or `rolled_back` if the new version failed. The merged branch is deleted.
11. Ten minutes later, the incident is closed if the alert is clear.

## Get told about pull requests

**Built in:** the watcher prints a line with the link in the terminal where it runs. Nothing else is built in yet.

```text
08:00:24  Pull request ready for your review: Load the dashboard when an item's reorder level is 0
          https://github.com/veerasuravaram/order-management/pull/1
```

### Let GitHub tell you

These need no code, and they work when you aren't looking at the terminal.

| Where | How |
| --- | --- |
| Email or GitHub inbox | On your app's repo, choose **Watch**, **Custom**, **Pull requests**. In your GitHub notification settings, turn on email for repositories you watch |
| Slack | Add [GitHub's Slack app](https://github.com/integrations/slack) to a channel, then run `/github subscribe <you>/<your-app>`. It also posts about issues, commits, releases and deployments, until you run `/github unsubscribe <you>/<your-app> issues commits releases deployments` |

When `APPROVER` is set, the agents also request a review from that user on each pull request. GitHub then notifies you as your own settings say, and its phone app can send a push notification.

### Add Slack, email or another service

[`agent/notify.py`](agent/notify.py) is the placeholder for other services. Every message goes through its two functions, so nothing else has to change:

| Function | Called for |
| --- | --- |
| `pull_ready(title, url)` | A new pull request |
| `say(message)` | Everything else: new incidents, reports, releases, rollbacks and problems |

For example, this sends new pull requests to a [Slack incoming webhook](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/). Put its address in `.env` as `SLACK_WEBHOOK_URL`, and treat it like a password.

```python
import json
import os
import urllib.request


def pull_ready(title: str, url: str) -> None:
    say(f"Pull request ready for your review: {title}\n          {url}")
    if webhook := os.environ.get("SLACK_WEBHOOK_URL"):
        body = json.dumps({"text": f"Pull request ready for your review: {title}\n{url}"}).encode()
        request = urllib.request.Request(webhook, body, {"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(request, timeout=5).close()
        except Exception:  # A Slack problem must never stop the agents.
            say("Slack couldn't be reached.")
```

Messages sent with `say` can hold whole incident reports, so choose carefully which of them leave your computer.

## What a fix must pass

- The new test fails on the old code, with a server error on the same route.
- Every test passes on exactly what was committed.
- No existing test, test setting or library was changed or deleted.
- Nothing in it looks like a key.

Changes to login, permissions or stored data are allowed, but they are pointed out.

## Set up Grafana

1. Create a service account with the **Viewer** role, and put its token in `.env` as `GRAFANA_SERVICE_ACCOUNT_TOKEN`.
2. Create an alert rule that runs every minute and fires when this Loki query is above 0. Change the service name to your app's:

   ```
   sum by (http_request_method, http_route, error_type) (count_over_time({service_name="order-management", deployment_environment_name="production"} | error_type != "" [5m]))
   ```

3. Give the rule the labels `environment` and `service`, and put its UID in `.env` as `GRAFANA_ALERT_RULE_UID`.

## Set up GitHub

The agents sign in as a GitHub App, because you can't approve a pull request opened from your own account.

1. [Create a GitHub App](https://github.com/settings/apps/new) that only your account can install. Turn its webhook off, and give it **Contents** and **Pull requests** with read and write access.
2. Install it on the one repo it should work on.
3. Generate a private key, and move it to `~/.config/devops-agent/github-app.pem`.
4. Put the App ID in `.env` as `GITHUB_APP_ID`.
5. Download version 2.4.2 of the [GitHub MCP server](https://github.com/github/github-mcp-server/releases/tag/v2.4.2), check it against the checksums file, and put the program at `data/bin/github-mcp-server`.
6. Set `CREATE_PRS=true` when you want real pull requests.

## Set up releases

1. In `.env`, set `APPROVER` to your GitHub username, and `PROD_DIR` and `PROD_URL` to the production copy of your app. It must be a git clone on this computer.
2. On GitHub, add a branch rule for `main`: require a pull request with one approval, dismiss old approvals when new commits are pushed, and require approval of the most recent push. Don't let the GitHub App bypass it. This is a second lock, in case the agents' own check is ever wrong.
3. Set `RELEASE_APPROVED_PRS=true` when you want approved pull requests to be released.

## What it expects from your app

A Python server tested with pytest through uv, and pages tested with Bun. Each server error must be a log line in Loki with the fields `http_request_method`, `http_route`, `error_type`, `trace_id` and `exception_stacktrace`.

To be released, it must start with `python -m server`, build its pages with `bun run build`, read its settings from its own `.env`, and keep its data in `data/app.db` and `data/uploads`. After each start, `/` and `/static/main.js` must answer 200, and `/api/items` must answer 401 without a login.

## Settings

Set these in `.env` or as environment variables. Variables that are already set win over `.env`. Write values without quotes.

| Variable | Purpose |
| --- | --- |
| `APP_REPO` | The app to fix. Required |
| `ANTHROPIC_API_KEY` | Your Claude API key |
| `AGENT_MODEL` | `claude-opus-5-6` by default |
| `MAX_USD_PER_INCIDENT` | Spending limit for each incident, $5 by default |
| `MAX_USD_PER_DAY` | Spending limit for all incidents in any 24 hours, $20 by default |
| `MAX_FIX_ATTEMPTS` | 3 by default |
| `GRAFANA_URL`, `GRAFANA_SERVICE_ACCOUNT_TOKEN` | Your Grafana, and its read-only token |
| `GRAFANA_ALERT_RULE_UID` | The alert rule to watch |
| `POLL_SECONDS` | Time between checks, 60 by default and at least 10 |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Where the agents' own traces go, local Grafana by default |
| `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY_PATH` | The GitHub App, and where its key is |
| `GITHUB_MCP_SERVER` | Where the GitHub MCP server is, `data/bin/github-mcp-server` by default |
| `CREATE_PRS` | `true` opens real pull requests. Otherwise they are only printed |
| `APPROVER` | The GitHub user who is asked for a review, and whose approval counts |
| `RELEASE_APPROVED_PRS` | `true` merges and releases approved pull requests |
| `PROD_DIR`, `PROD_URL` | The production copy, and its address |
| `DATA_DIR` | Incidents, traces and working copies, `./data` by default |

## See what the agents did

Each incident prints its trace ID when it opens. In Grafana, open Explore, choose Tempo and paste the ID. The trace shows each tool call with its parameters and result, the tokens, the cost and the time, up to the release.

## Safety

- The Grafana token has the Viewer role, and the MCP server runs with its writing tools off.
- The DevOps agent has three tools, all for reading logs and traces. It has no shell, files or web access.
- The coding agent can edit files in its own copy of the app and run the tests. It has no shell or web access.
- Tests run in a macOS sandbox: no network, no other programs, no keys, and no reading your home folder or changing files. This part needs a Mac.
- Code checks each "clear" cause: the trace ID and code line must appear in what Grafana returned. If not, the cause counts as unclear.
- No AI can merge. One function in normal code does it, after checking that `APPROVER` approved the exact commit that was tested.
- After a merge, normal code deletes the branch. It only deletes the agents' own `fix/incident-…` branches, and only if every commit was merged.
- A failed release goes back to the previous version and the data from just before the update. Newer data is kept beside it. `main` keeps the bad change until you revert it.
- Before a pull request is opened, the files on GitHub must match the checked fix exactly.
- One problem gets one pull request. Only pull requests opened by the app itself count, so a stranger can't make it skip a problem.
- AI text in a pull request can't mention people, add links or pictures, or close issues.
- An incident stops at `MAX_USD_PER_INCIDENT`, and all work stops at `MAX_USD_PER_DAY`. Cost is an estimate checked after each reply, so the last reply can go slightly over.
- Keys and personal data are removed from reports and traces by pattern. This catches common forms, not every possible one.
- The logs and traces it reads are sent to the Claude API.
- The MCP server gets the Grafana token and no other key. Its usage reporting is turned off.
- Alert text is treated as data: it is cut to 200 characters on one line.
- If the alert rule is missing, paused or failing, the watcher says so instead of reporting that all is well.

## Limits

- It only sees alerts that are active while the watcher runs. An error that comes and goes while it is stopped is missed.
- It handles one incident at a time, and only one watcher can run.
- When the daily limit is nearly used, new incidents wait until there is room again. Releases go on.
- An incident stays open until it is released or you close it, and the same problem doesn't open another one until then.
- Approve or close a pull request, but don't add commits to it. A changed pull request is untested, so it is never released.
- If `main` changes while a pull request is open, it isn't merged when you approve it, because the result would be untested. Once the watcher says so, run `uv run python -m agent fix` with the incident's number. The new pull request replaces the old one.
- After a release, the incident closes if the alert is clear for the moment. If nobody used the broken page since, that proves little.
- Working copies, backups and traces are never deleted by themselves. They are in `data/` here and in `data/backups` of the production copy.

## Project layout

```text
agent/
  watch.py                     Checks for alerts, and runs the next step
  alerts.py  incidents.py      What counts as one problem, and its status
  devops.py  report.py         The DevOps agent, and the checks on its report
  coding.py  workspace.py      The coding agent, and the checks on its fix
  sandbox.py                   Runs the app's tests safely
  pulls.py  github.py          Pull requests
  approval.py                  Decides whether you approved
  release.py  production.py    Merge, backup, restart and rollback
  notify.py                    Messages to you. Add Slack or email here
  privacy.py  tracing.py       Removes private data, and records each step
  locks.py                     Keeps two programs from disturbing each other
tests/                         Run without network, keys or cost
```

Full traces are also kept in `data/traces.jsonl`, because Grafana cuts values longer than 2,048 bytes.

## License

[MIT](LICENSE)
