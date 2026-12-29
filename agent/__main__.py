import argparse
import json
import sys

from . import coding, deeper, demo, devops, pulls, release
from .config import ROOT, ConfigError, Settings, load_env_file
from .incidents import IN_PROGRESS, Incidents
from .locks import hold
from .report import render
from .tracing import make_provider
from .watch import watch


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("watch", help="check Grafana for production errors")
    commands.add_parser("demo", help="replay a recorded incident: no keys, services or cost")
    commands.add_parser("incidents", help="list incidents")
    again = commands.add_parser("investigate", help="investigate an incident again (costs money)")
    again.add_argument("id", type=int)
    again = commands.add_parser("fix", help="try again to fix an incident (costs money)")
    again.add_argument("id", type=int)
    pull = commands.add_parser("pr", help="print or open the pull request for a fix")
    pull.add_argument("id", type=int)
    check = commands.add_parser("release", help="check a pull request, and release it if you approved it")
    check.add_argument("id", type=int)
    commands.add_parser("report", help="show an incident's report").add_argument("id", type=int)
    commands.add_parser("close", help="close an incident").add_argument("id", type=int)
    args = parser.parse_args()

    if args.command == "demo":
        sys.exit(0 if demo.run() else 1)
    load_env_file(ROOT / ".env")
    try:
        settings = Settings.from_env()
    except ConfigError as error:
        sys.exit(f"Can't start: {error}")
    incidents = Incidents(settings.data_dir)

    if args.command == "incidents":
        for row in incidents.all():
            print(f"{row['id']}  {row['status']}  {row['title']}  opened {row['opened_at']}  ${row['spent_usd']:.2f}  {row['pr_url'] or ''}")
    elif args.command == "close":
        if not incidents.close(args.id):
            row = incidents.get(args.id)
            if row and row["status"] in IN_PROGRESS:
                sys.exit(f"Incident {args.id} is being worked on ({row['status']}), so it can't be closed now. "
                         "If no agent is running, start the watcher once to clear it.")
            sys.exit(f"There is no open incident {args.id}.")
        print(f"Incident {args.id} is closed.")
    elif args.command == "report":
        row = next((r for r in incidents.all() if r["id"] == args.id), None)
        if not row or not row["report"]:
            sys.exit(f"There is no report for incident {args.id}.")
        print(render(row, json.loads(row["report"])))
        if row["fix"]:
            print("\n" + coding.render(json.loads(row["fix"])))
    else:
        provider = make_provider(settings.otlp_endpoint, settings.data_dir)
        try:
            tracer = provider.get_tracer("devops_agent")
            if args.command == "watch":
                watch(settings, incidents, tracer)
            else:
                # While this is held, a watcher won't start and take this work for abandoned.
                working = hold(settings.data_dir / "command.lock", shared=True)
                if not working:
                    sys.exit("A watcher is just starting. Try again in a moment.")
                if args.command == "pr":
                    done = pulls.open_pull(settings, incidents, tracer, args.id)
                elif args.command == "release":
                    done = release.review(settings, incidents, tracer, args.id)
                elif args.command == "fix":
                    done = coding.fix(settings, incidents, tracer, args.id, retry=True)
                    done = done and pulls.open_pull(settings, incidents, tracer, args.id)
                else:
                    done = devops.investigate(settings, incidents, tracer, args.id, retry=True)
                    if done and incidents.get(args.id)["status"] == "unclear":
                        done = deeper.look(settings, incidents, tracer, args.id)
                if not done:
                    sys.exit(1)
        except KeyboardInterrupt:
            print("Stopped.")
        finally:
            provider.shutdown()


main()
