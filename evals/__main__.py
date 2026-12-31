import argparse
import json
import math
import os
import subprocess
import sys
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from datetime import datetime
from pathlib import Path

from agent.config import ROOT, load_env_file

from . import cases, judge, measure, results
from .run import run

RUNS = ROOT / "data" / "runs"  # Not named "evals", because the agents can see where they work.


def git(*words: str) -> str:
    return subprocess.run(["git", *words], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def saved(name: str | None) -> tuple[Path, dict, list[dict]]:
    folders = sorted(path.parent for path in RUNS.glob("*/info.json"))
    folder = RUNS / name if name else (folders[-1] if folders else None)
    if not folder or not (folder / "info.json").is_file():
        sys.exit("There are no saved evals with that name." if name else "There are no saved evals yet.")
    found = [json.loads(path.read_text()) for path in sorted(folder.glob("*/result.json"))]
    for result in found:  # Worked out again, so that a correction in the measuring also counts for saved runs.
        if "report" in result:
            result["right_place"] = measure.right_place(cases.load(result["case"]), result["report"])
    return folder, json.loads((folder / "info.json").read_text()), found


def run_all(wanted: list[str], times: int, max_usd: float, per_run: float, at_once: int, use_judge: bool) -> None:
    for name in ("ANTHROPIC_API_KEY", "GRAFANA_SERVICE_ACCOUNT_TOKEN"):
        if not os.environ.get(name):
            sys.exit(f"{name} is not set.")
    started = datetime.now()
    folder, per_run = RUNS / started.strftime("%Y%m%d-%H%M%S"), min(per_run, max_usd)
    folder.mkdir(parents=True)
    info = {"started": f"{started:%d %B %Y, %H:%M}", "model": os.environ.get("AGENT_MODEL") or "claude-opus-5-6",
            "version": git("rev-parse", "--short", "HEAD"), "changed": bool(git("status", "--porcelain")), "max_usd": max_usd}
    # Every case once, then every case again, so that a limit doesn't leave whole cases out.
    todo = [(name, number) for number in range(1, times + 1) for name in wanted]
    print(f"{len(todo)} runs, {at_once} at a time, for ${max_usd:g} at most. Results: {folder}", flush=True)
    done, running, spent, count = [], set(), 0.0, 0
    with ProcessPoolExecutor(at_once) as pool:
        while todo or running:
            # Money for a whole run is set aside before it starts.
            while todo and len(running) < at_once and spent + (len(running) + 1) * per_run <= max_usd + 1e-9:
                name, number = todo.pop(0)
                count += 1
                running.add(pool.submit(run, name, number, folder / f"{count:03}", per_run, use_judge))
            if not running:
                break
            finished, running = wait(running, return_when=FIRST_COMPLETED)
            for future in finished:
                result = future.result()
                cost = result.get("cost_usd", 0) + result.get("judge_cost_usd", 0)
                # If the evals broke down, nobody knows the cost. Count all that it could have been.
                spent += cost if "cost_usd" in result or "Grafana" in result.get("problem", "") else per_run
                done.append(result)
                print(f"{result['case']}, run {result['number']}: {result['verdict']}, ${cost:.2f}, ${spent:.2f} so far", flush=True)
            (folder / "info.json").write_text(json.dumps({**info, "not_run": len(todo)}))
    done.sort(key=lambda result: (result["case"], result["number"]))
    print("\n" + results.render({**info, "not_run": len(todo)}, done))


def rate(name: str | None) -> None:
    """Ask a person the judge's questions, without showing what the judge said."""
    folder, _, found = saved(name)
    open_runs = [result for result in found if result.get("fix") and result["expect"] == "fix" and not result.get("person")]
    print(f"{len(open_runs)} fixes to look at. Answer y, n, or ? if you can't tell. Press Ctrl+C to stop; finished ones are saved.")
    for result in open_runs:
        case = cases.load(result["case"])
        print(f"\n{'=' * 70}\n{case.error_type} on {case.method} {case.route}\n\nThe real cause: {case.cause}\n"
              f"\nThe agent's report: {result['report']['likely_cause']}\n\n{result['fix']['diff']}")
        answers = {}
        for key, question in {**judge.CAUSE, **judge.QUALITY}.items():
            while (typed := input(f"{question} [y/n/?] ").strip().lower()) not in ("y", "n", "?"):
                pass
            answers[key] = {"y": "yes", "n": "no", "?": "can't tell"}[typed]
        result["person"] = answers
        path = Path(result["folder"]) / "result.json"
        path.write_text(json.dumps(result, indent=1, ensure_ascii=False))
    print("\n".join(["", *results.agreement(found)]))


def dollars(text: str) -> float:
    value = float(text)
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError("must be above 0")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m evals")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list the cases")
    start = commands.add_parser("run", help="run the real agents on the cases (costs money)")
    start.add_argument("cases", nargs="*", metavar="case", help="all of them if you name none")
    start.add_argument("--max-usd", type=dollars, required=True, help="the most that everything together may cost")
    start.add_argument("--max-usd-per-run", type=dollars, default=1.5)
    start.add_argument("--times", type=int, default=1, help="how often to run each case")
    start.add_argument("--at-once", type=int, default=3)
    start.add_argument("--no-judge", action="store_true", help="only measure what code can measure")
    commands.add_parser("report", help="show saved results").add_argument("name", nargs="?")
    commands.add_parser("rate", help="judge the fixes yourself, to check the AI judge").add_argument("name", nargs="?")
    args = parser.parse_args()

    if args.command == "list":
        for name in cases.names():
            case = cases.load(name)
            print(f"{name}  ({case.expect})\n    {case.about}")
    elif args.command == "run":
        if unknown := set(args.cases) - set(cases.names()):
            parser.error(f"unknown case: {', '.join(sorted(unknown))}")
        if args.times < 1 or args.at_once < 1:
            parser.error("--times and --at-once must be 1 or more")
        load_env_file(ROOT / ".env")
        run_all(args.cases or cases.names(), args.times, args.max_usd, args.max_usd_per_run, args.at_once, not args.no_judge)
    elif args.command == "report":
        _, info, found = saved(args.name)
        print(results.render(info, sorted(found, key=lambda result: (result["case"], result["number"]))))
    else:
        try:
            rate(args.name)
        except (KeyboardInterrupt, EOFError):
            print("\nStopped.")


if __name__ == "__main__":
    main()
