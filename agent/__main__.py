import argparse
import sys

from .config import ROOT, ConfigError, Settings, load_env_file
from .incidents import Incidents
from .tracing import make_provider
from .watch import watch


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("watch", help="check Grafana for production errors")
    commands.add_parser("incidents", help="list incidents")
    commands.add_parser("close", help="close an incident").add_argument("id", type=int)
    args = parser.parse_args()

    load_env_file(ROOT / ".env")
    try:
        settings = Settings.from_env()
    except ConfigError as error:
        sys.exit(f"Can't start: {error}")
    incidents = Incidents(settings.data_dir)

    if args.command == "incidents":
        for row in incidents.all():
            print(f"{row['id']}  {row['status']}  {row['title']}  opened {row['opened_at']}")
    elif args.command == "close":
        if not incidents.close(args.id):
            sys.exit(f"There is no open incident {args.id}.")
        print(f"Incident {args.id} is closed.")
    else:
        provider = make_provider(settings.otlp_endpoint)
        try:
            watch(settings, incidents, provider.get_tracer("devops_agent"))
        except KeyboardInterrupt:
            print("Stopped.")
        finally:
            provider.shutdown()


main()
