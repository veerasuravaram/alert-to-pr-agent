# DevOps agent

Finds production errors in Grafana and proposes fixes as pull requests. It runs on your own computer.

**Built so far:** it watches one Grafana alert, opens one incident per problem, has Claude investigate it, and has a second agent fix the code in a separate copy of the app. Nothing is pushed or merged yet.

## Run it

```sh
cp .env.example .env     # then add the read-only Grafana token and a Claude API key
uv run python -m agent watch
```

| Command | What it does |
| --- | --- |
| `uv run python -m agent watch` | Checks for alerts every minute, then investigates and fixes new incidents, which costs money. Stop it with Ctrl+C |
| `uv run python -m agent incidents` | Lists incidents, with their status and cost |
| `uv run python -m agent report 1` | Shows the report for incident 1, and its fix |
| `uv run python -m agent fix 1` | Tries again to fix incident 1, within what is left of its limit |
| `uv run python -m agent investigate 1` | Investigates incident 1 again, within what is left of its limit |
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

## What a fix must pass

- The new test fails on the old code, with a server error on the same route.
- Every test passes on exactly what was committed.
- No existing test, test setting or library was changed or deleted.
- Nothing in it looks like a key.

Changes to login, permissions or stored data are allowed, but they are pointed out.

## Safety

- The Grafana token has the Viewer role, and the MCP server runs with its writing tools off.
- The DevOps agent has three tools, all for reading logs and traces. It has no shell, files or web access.
- The coding agent can edit files in its own copy of the app and run the tests. It has no shell or web access.
- Tests run in a macOS sandbox: no network, no other programs, no keys, and no reading your home folder or changing files. This part needs a Mac.
- Code checks each "clear" cause: the trace ID and code line must appear in what Grafana returned. If not, the cause counts as unclear.
- An incident stops at `MAX_USD_PER_INCIDENT`. Cost is an estimate checked after each reply, so the last reply can go slightly over.
- Keys and personal data are removed from reports and traces by pattern. This catches common forms, not every possible one.
- The logs and traces it reads are sent to the Claude API.
- The MCP server gets the Grafana token and no other key. Its usage reporting is turned off.
- Alert text is treated as data: it is cut to 200 characters on one line.
- If the alert rule is missing, paused or failing, the watcher says so instead of reporting that all is well.

Full traces are also kept in `data/traces.jsonl`, because Grafana cuts values longer than 2,048 bytes.

Settings are explained in `.env.example`, including the limits per incident.
