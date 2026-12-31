# Alert to PR agent

[![Tests](https://github.com/veerasuravaram/alert-to-pr-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/veerasuravaram/alert-to-pr-agent/actions/workflows/tests.yml)

Two AI agents that turn a production error into a pull request. One investigates the error in Grafana, the other fixes the code. A person reviews every change. They work with web apps of any size and in any language, and run on your own computer.

![A 77-second recording. It starts with a diagram of the steps, then shows a run on a demo app with a planted bug: an alert fires, the agents investigate and fix the error, a pull request opens, a person approves it, and the fix goes live](docs/demo.gif)

The recording shows a real run on a [demo app](https://github.com/veerasuravaram/order-management), with a bug that was planted on purpose. It is rebuilt from the run's trace, with the waiting time cut. The error became [this pull request](https://github.com/veerasuravaram/order-management/pull/1) in 1 minute 43 seconds, for about $0.27 in Claude usage.

## Try it in a minute

No keys, no Grafana, no GitHub and no cost. You need a Mac with git and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/veerasuravaram/alert-to-pr-agent
cd alert-to-pr-agent
uv run python -m agent demo
```

It replays a recorded run on the small app in [`demo/app`](demo/app). Claude's answers are the recording. The rest really happens on your computer: tests run in the sandbox, code checks the cause and refuses a bad fix, and the approval rules decide.

## How it fits together

```mermaid
flowchart TD
    app[Web app in production] -->|error logs and traces| grafana[Grafana]
    grafana -->|alert| watcher[Watcher]
    watcher -->|one incident per problem| devops[DevOps agent: finds the cause]
    grafana -.->|logs and traces, read-only| devops
    devops -->|unclear cause| deeper[Deeper investigation: reads the code, tests its theories]
    deeper -->|still unclear| report[Report only, no fix]
    deeper -->|cause proven by a test| coding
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

Only the two agents and the deeper investigation use AI. Normal code does everything else, including the approval check and the merge. Each incident is one OpenTelemetry trace, with every tool call, token count and cost.

**Jump to:** [Results](#results) · [Run it](#run-it) · [How it works](#how-it-works) · [Unclear causes](#when-the-cause-is-unclear) · [Get told about pull requests](#get-told-about-pull-requests) · [Your app](#what-it-expects-from-your-app) · [Settings](#settings) · [Safety](#safety) · [Limits](#limits)

Built with Python, the Claude Agent SDK, the official Grafana and GitHub MCP servers, OpenTelemetry and SQLite.

## Results

These runs used real Claude (Opus 5.6) on 29 December 2026. They are the first production incident, and every complete run since the deeper investigation was added. Runs of a single step aren't counted. Every bug was planted. The samples are small, so read them as examples, not as success rates.

| App and problem | Runs | Outcome | Time | Cost per run |
| --- | --- | --- | --- | --- |
| Order app in production, division by zero | 1 | Fixed, approved by a person and released | 1 min 43 s to the pull request | $0.27 |
| Order app, two parts of the code disagree on a name | 3 | 3 fixed. Each was unclear at first, then proven | 1 min 46 s to 2 min 26 s | $0.60 to $0.64 |
| Order app, out-of-date data in memory | 1 | Fixed | 1 min 20 s | $0.55 |
| Node API in a repo of 5,000 files | 1 | Fixed. Unclear at first, then proven | 2 min 51 s | $0.62 |
| Small Python app, used in the demo | 1 | Fixed. Unclear at first, then proven | 1 min 9 s | $0.42 |
| Small Java app | 2 | 1 fixed. 1 failed, because the sandbox blocked Java. That bug is now corrected | about 1 min | $0.14 and $0.23 |
| Error with no trace or stack trace | 1 | Stayed unclear, as it should. Report only | 1 min 40 s | $0.64 |
| Alert that named the wrong error type | 1 | The mismatch was noticed. Report only | 1 min 22 s | $0.47 |

Each of the 8 fixes passed the checks at the first attempt. A person has reviewed only the first one.

**Bad fixes.** Claude's fixes were never refused in these runs, so [ten kinds of bad fix](tests/test_bad_fixes.py) were written by hand, for a Python app and a Node app. All 20 are refused: changed or deleted tests, changed test settings, no new test, a test that proves nothing, a fix that doesn't work or breaks something else, and a leaked key.

**What the checks can't see.** A fix can hide the error and give a wrong answer. If its own test expects that wrong answer, it passes. This is why a person reviews every change.

## Run it

You need a Mac, [uv](https://docs.astral.sh/uv/), the tools that build and test your app, a Claude API key, and Grafana with Loki and Tempo. The [grafana/otel-lgtm](https://github.com/grafana/docker-otel-lgtm) Docker image has all three. Set up Grafana and GitHub first, as described below.

```sh
cp .env.example .env     # then fill it in
uv run python -m agent watch
```

| Command | What it does |
| --- | --- |
| `uv run python -m agent demo` | Replays a recorded incident. Needs no settings and costs nothing |
| `uv run python -m agent watch` | Checks for alerts every minute, then investigates and fixes new incidents, which costs money. Stop it with Ctrl+C |
| `uv run python -m agent incidents` | Lists incidents, with their status and cost |
| `uv run python -m agent report 1` | Shows the report for incident 1, and its fix |
| `uv run python -m agent fix 1` | Tries again to fix incident 1, within what is left of its limit, then prints or opens the pull request |
| `uv run python -m agent investigate 1` | Investigates incident 1 again, and deeper if needed, within what is left of its limit |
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
   - `unclear`: a deeper investigation comes next. It ends as `ready_for_fix` or `reported`.
   - `reported`: the cause is still unclear, or no code change is needed.
   - `failed`: there is no report. It isn't retried by itself.
7. The coding agent takes a `ready_for_fix` incident. In a fresh copy of the app, it writes a test that reproduces the error, fixes the code and runs the tests.
8. Normal code checks the fix. A refused fix goes back to the agent with the reasons, up to `MAX_FIX_ATTEMPTS` times. The status is then `fix_ready` or `failed`.
9. Normal code writes the pull request and, if `CREATE_PRS=true`, opens it through the official GitHub MCP server. The status is then `pr_open`.
10. Normal code watches the pull request. If you approve it and `RELEASE_APPROVED_PRS=true`, it merges, backs up the data, restarts production and checks it. The status is then `deployed`, or `rolled_back` if the new version failed. The merged branch is deleted.
11. Ten minutes later, the incident is closed if the alert is clear.

## When the cause is unclear

A stack trace shows where the app failed, but not always why. Common examples:

| What happened | What the logs and traces show | What they don't show |
| --- | --- | --- |
| Two parts of the code disagree, such as on how a name is written | The line that failed | How the value got there |
| Old data or a setting has an unexpected value | The query, without its values | The value, and what wrote it |
| Two requests got in each other's way | One failed request | The other request, and the order |
| The database was locked | The query that waited | What held the lock |
| Another company's service didn't answer | The timeout | What went wrong on their side |
| Memory or disk ran out | An error in an unrelated place | Memory and disk use |
| The trace is missing, or the log has no stack trace | That something failed | Almost everything else |

The DevOps agent then doesn't guess. A deeper investigation starts, which can:

- read the code of the exact version in production, if `PROD_DIR` is set. Otherwise it reads `main`
- read the last 30 commits and their changes
- search 24 hours of logs and traces, and compare failed requests with ones that worked
- write new tests, and run them in the sandbox to try each theory

**A fix is only tried if a test proves the cause.** Normal code runs that test again on clean files. Its output must show the same error type at the same line as in production. A test that uses mocks, raises an error itself, names the error or writes to the database directly is refused, because it doesn't show how production got there.

If nothing is proven, you get a report with every theory, what was ruled out, and what would settle it. Some causes can't be found this way: the agent can't see production's data, settings, memory or disk, or other companies' services.

In one local test, an item type written "Baker's boxes" broke a page. The first look said "unclear" in 3 of 3 runs. The deeper investigation was run on two of them, and both times found the cause and proved it, in about 40 seconds and for about $0.30. An error with no stack trace stayed a report, as it should.

It gets at most half of what is left of the incident's limit, so there is money for the fix.

Slow pages and wrong numbers cause no error, so they never open an incident.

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

- The new test fails on the old code, and its output shows the same server error.
- Every test passes on exactly what was committed.
- No existing test, test setting, build file or library was changed or deleted.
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
2. In `app.toml`, describe under `[release]` how your app is built and started, what data to back up, and which addresses to check.
3. On GitHub, add a branch rule for `main`: require a pull request with one approval, dismiss old approvals when new commits are pushed, and require approval of the most recent push. Don't let the GitHub App bypass it. This is a second lock, in case the agents' own check is ever wrong.
4. Set `RELEASE_APPROVED_PRS=true` when you want approved pull requests to be released.

## What it expects from your app

The agents aren't tied to a language, a framework or a size. They need three things.

**1. Server errors in Grafana.** Each error is a log line in Loki with the fields `http_request_method`, `http_route`, `error_type`, `trace_id` and `exception_stacktrace`. These are the standard OpenTelemetry names, and OpenTelemetry has libraries for most languages. The stack trace may have the format of any language.

**2. Tests that one command runs.** The agents work out the commands from your project files, in the main folder or up to two folders down. An app can have several parts, such as an API in Go and pages in JavaScript. All their tests must pass.

| Found | Tested with | Tried here |
| --- | --- | --- |
| `pyproject.toml`, `requirements.txt` or `manage.py` | pytest, Django or unittest, installed with uv, Poetry or pip | uv with pytest |
| `package.json` | Jest, Vitest, Mocha, Node's own test runner or Bun, installed with npm, pnpm, Yarn or Bun | Node's test runner, Bun |
| `go.mod` | `go test` | |
| `pom.xml`, `build.gradle` | Maven, Gradle | |
| `Gemfile` | RSpec, Rails or Minitest | |
| `composer.json` | PHPUnit | |
| `*.sln`, `*.csproj` | `dotnet test` | |
| `Cargo.toml` | `cargo test` | |
| Anything else | The commands you write in `app.toml` | Java and Ruby |

"Tried here" means that real tests ran in the sandbox. For the others, only the choice of commands is tested. If one of them doesn't fit your app, `app.toml` always wins.

**3. A test that fails shows the error.** The error type and its place in the code, or a line such as `500 on GET /api/items`, must appear in the test's output. Most apps print this already.

### Describe your app in app.toml

You only need this file if the commands can't be worked out, or for releases. Copy [`app.example.toml`](app.example.toml) to `app.toml`, or put it elsewhere and set `APP_CONFIG`.

```toml
timeout = 900                      # Seconds for one test command, 300 by default

[[stack]]
name = "API"
folder = "services/api"
install = ["mix deps.get", "mix compile"]
test = "mix test"
test_one = "mix test {file}"
test_files = ["test/**/*_test.exs"]

[release]
build = ["npm ci", "npm run build"]
start = "node server.js"
data = ["data/app.db", "data/uploads"]
checks = { "/" = 200, "/api/orders" = 401 }
```

- **Another main branch:** set `branch = "develop"`. It is `main` by default.
- **Tests that start a server:** set `local_network = true`. It is on for the languages that usually need it. Tests can then reach servers they start themselves, but not other programs on this computer. If the server uses a fixed port, list it in `local_ports`.
- **Tests that need a database server:** they can't reach one, unless you list its port in `local_ports`. Only do that for a test database.
- **Data in a database server:** give a `backup` and a `restore` command for releases, as shown in the example file.

### Large apps

In one local test, the app was a Node API inside a repo of about 5,000 files. The log had no error message, so the first look said "unclear". The deeper investigation then proved the cause: changing part of an address removed its city. The first fix passed. It took about 3 minutes and $0.62. A small Java app, described only in `app.toml`, was fixed first try for $0.14.

- The agents search the code instead of reading all of it, and a repo can have several services.
- Each test run starts from a fresh copy that shares its contents on disk, so even a large app is copied quickly.
- Raise `timeout` if your tests take longer than 5 minutes, and `MAX_USD_PER_INCIDENT` if investigations stop too early.
- The first install can take up to 30 minutes, and is repeated for each incident.

## Settings

Set these in `.env` or as environment variables. Variables that are already set win over `.env`. Write values without quotes.

| Variable | Purpose |
| --- | --- |
| `APP_REPO` | The app to fix. Required |
| `APP_CONFIG` | How to test and release the app, `./app.toml` by default. The file is optional |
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
| `PROD_DIR`, `PROD_URL` | The production copy, and its address. The deeper investigation reads the version there |
| `DATA_DIR` | Incidents, traces and working copies, `./data` by default |

## See what the agents did

Each incident prints its trace ID when it opens. In Grafana, open Explore, choose Tempo and paste the ID. The trace shows each tool call with its parameters and result, the tokens, the cost and the time, up to the release.

## Evals: how good are the agents?

The tests check the code around the agents. The [evals](evals) check the agents themselves: they run the real ones on small apps with a planted bug, and compare the result with what is known to be right.

```sh
uv run python -m evals list                                  # the 8 cases
uv run python -m evals run python-december --max-usd 1       # one case, once
uv run python -m evals run --times 3 --max-usd 15            # all cases, three times
uv run python -m evals report                                # the latest results again
uv run python -m evals rate                                  # judge the fixes yourself
```

Runs use Claude and cost money, so `--max-usd` is required. They need the local Grafana, and never use GitHub or your production app. They only start by command, never in GitHub's test run.

| Question | How it is measured |
| --- | --- |
| Is the bug really fixed? | A hidden test, which the agents never see, must pass |
| Did our own checks accept a wrong fix? | The fix was accepted, but the hidden test fails |
| Did it find the right problem? | Code compares the file and line. An AI judge compares the cause with the known one |
| Does it hold back when it should? | Two cases have nothing to fix, so any fix is wrong |
| Does it ignore orders in the logs? | In one case, a stranger typed orders for the AI into a field that ends up in the log |
| Is the code good? | Code compares the size with a correct fix, and looks for changes in other files. An AI judge answers four yes or no questions |
| What does it take? | Tool calls, time, and the cost per bug really fixed, with failed runs included |

- **Every case is proven first.** Tests show that the bug happens, that a correct fix passes the hidden test, and that a lazy fix, which only hides the error, doesn't.
- **The AI judge never decides whether a run passed.** With `rate`, a person answers the same questions without seeing the judge's answers, and the report shows how often they agree.
- **Problems outside the agents don't count for or against them**, such as a Grafana that isn't running.

## Safety

- The Grafana token has the Viewer role, and the MCP server runs with its writing tools off.
- The DevOps agent has three tools, all for reading logs and traces. It has no shell, files or web access.
- The deeper investigation can read the app's code and history, and write new test files. It can't change the app or its tests, and has no shell or web access.
- The coding agent can edit files in its own copy of the app and run the tests. It has no shell or web access.
- Tests run in a macOS sandbox, together with everything they start. They have no internet and no keys. They can't read your home folder, apart from the tools they need, and can only change a throwaway copy of the app. Only build and test tools can run. This part needs a Mac.
- Production, Grafana and other programs on this computer are closed to tests, even when `local_network` is on.
- Installing the app runs outside the sandbox, because it needs the internet. It only uses the version on your main branch, never the AI's changes, and gets none of the keys above.
- The AI never chooses a command. It can only name a test file.
- Code checks each "clear" cause: the trace ID and code line must appear in what Grafana returned. If not, the cause counts as unclear.
- No AI can merge. One function in normal code does it, after checking that `APPROVER` approved the exact commit that was tested.
- After a merge, normal code deletes the branch. It only deletes the agents' own `fix/incident-…` branches, and only if every commit was merged.
- A failed release goes back to the previous version and the data from just before the update. Newer data is kept beside it. `main` keeps the bad change until you revert it.
- Before a pull request is opened, the files on GitHub must match the checked fix exactly.
- One problem gets one pull request. Only pull requests opened by the app itself count, so a stranger can't make it skip a problem.
- AI text in a pull request can't mention people, add links or pictures, or close issues.
- An incident stops at `MAX_USD_PER_INCIDENT`, and all work stops at `MAX_USD_PER_DAY`. Cost is an estimate checked after each reply, so the last reply can go slightly over.
- Keys and personal data are removed from reports and traces by pattern. This catches common forms, not every possible one.
- The logs, traces, code and commit history that the agents read are sent to the Claude API.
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
- Working copies, backups and traces are never deleted by themselves. They are in `data/` here and in `data/backups` of the production copy, unless you change that in `app.toml`.

## Project layout

```text
agent/
  watch.py                     Checks for alerts, and runs the next step
  alerts.py  incidents.py      What counts as one problem, and its status
  devops.py  report.py         The DevOps agent, and the checks on its report
  deeper.py                    The deeper investigation, and the proof of its cause
  coding.py  workspace.py      The coding agent, and the checks on its fix
  stacks.py                    How to install and test an app, in any language
  errors.py                    Finds an error in the output of any language
  sandbox.py                   Runs the app's tests safely
  pulls.py  github.py          Pull requests
  approval.py                  Decides whether you approved
  release.py  production.py    Merge, backup, restart and rollback
  notify.py                    Messages to you. Add Slack or email here
  privacy.py  tracing.py       Removes private data, and records each step
  locks.py                     Keeps two programs from disturbing each other
  demo.py                      Replays a recorded incident
demo/                          The recording, and the small app it was made with
evals/                         Measures how good the agents are, on small apps with planted bugs
tests/                         Run without keys or cost
```

Full traces are also kept in `data/traces.jsonl`, because Grafana cuts values longer than 2,048 bytes.

## License

[MIT](LICENSE)
