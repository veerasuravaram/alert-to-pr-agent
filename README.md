# DevOps agent

Finds production errors in Grafana and proposes fixes as pull requests. It runs on your own computer.

**Built so far:** it watches one Grafana alert and opens one incident per problem. No AI is involved yet, and it only reads Grafana.

## Run it

```sh
cp .env.example .env     # then add the read-only Grafana token
uv run python -m agent watch
```

| Command | What it does |
| --- | --- |
| `uv run python -m agent watch` | Checks for alerts every minute. Stop it with Ctrl+C |
| `uv run python -m agent incidents` | Lists incidents |
| `uv run python -m agent close 1` | Closes incident 1, so the same problem can open a new one |
| `uv run pytest` | Runs the tests |

## How it works

1. The app sends each server error to Grafana as a log line with its route and error type.
2. The `Production server error` alert rule counts those lines over the last 5 minutes, once a minute.
3. The watcher asks the official Grafana MCP server which alerts are active.
4. The same error type on the same route is one problem. If it already has an open incident, the watcher only notes that it was seen again.
5. A new incident starts a trace, and its ID is saved so that later steps can join it.

## Safety

- The Grafana token has the Viewer role, and the MCP server runs with its writing tools off.
- The MCP server gets the Grafana token and no other key. Its usage reporting is turned off.
- Alert text is treated as data: it is cut to 200 characters on one line.
- If the alert rule is missing, paused or failing, the watcher says so instead of reporting that all is well.

Settings are explained in `.env.example`, including the limits per incident.
