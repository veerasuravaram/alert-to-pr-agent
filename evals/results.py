"""Shows what a set of runs says, without making small samples look like more than they are."""

from collections import Counter, defaultdict
from statistics import median

from .judge import CAUSE, QUALITY
from .measure import GOOD


def _share(values: list) -> str:
    known = [value for value in values if value is not None]
    return f"{sum(known)}/{len(known)}" if known else "-"


def _calls(run: dict) -> int:
    return sum(agent["calls"] for agent in run["tools"].values())


def _yes(run: dict, name: str, by: str = "judge") -> bool | None:
    answer = (run.get(by) or {}).get(name)
    answer = answer["answer"] if isinstance(answer, dict) else answer
    return None if answer in (None, "can't tell") else answer == "yes"


def _range(values: list, form: str) -> str:
    low, high = form.format(min(values)), form.format(max(values))
    return low if low == high else f"{low} to {high}"


def summarize(runs: list[dict]) -> dict:
    """The totals. Runs without a result say nothing about the agents, so they are only counted."""
    valid = [run for run in runs if run["verdict"] != "no result"]
    to_fix, to_hold = ([run for run in valid if run["expect"] == what] for what in ("fix", "no fix"))
    count = Counter(run["verdict"] for run in valid)
    by_case = defaultdict(list)
    for run in valid:
        by_case[run["case"]].append(run["verdict"] in GOOD)
    spent = sum(run["cost_usd"] for run in to_fix)
    return {
        "runs": len(runs), "valid": len(valid), "no_result": len(runs) - len(valid),
        "fixed": count["fixed"], "to_fix": len(to_fix), "false_fixes": count["false fix"],
        "accepted": count["fixed"] + count["false fix"],
        "held_back": count["held back"], "to_hold": len(to_hold),
        "always_right": sum(all(good) for good in by_case.values()), "cases": len(by_case),
        "times": max((len(good) for good in by_case.values()), default=0),
        "right_place": _share([run["right_place"] for run in to_fix]),
        "right_cause": _share([_yes(run, "right_cause") for run in to_fix]),
        "cost_per_real_fix": spent / count["fixed"] if count["fixed"] else None,
        "agents_usd": sum(run.get("cost_usd", 0) for run in runs), "judge_usd": sum(run.get("judge_cost_usd", 0) for run in runs),
        "calls": median(_calls(run) for run in valid) if valid else None,
        "seconds": median(run["seconds"] for run in valid) if valid else None,
    }


def table(runs: list[dict]) -> str:
    by_case = defaultdict(list)
    for run in runs:
        by_case[run["case"]].append(run)
    lines = [
        "| Case | Right result | Right place | Right cause* | Quality* | Tool calls | Cost | Time |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, all_runs in by_case.items():
        found = [run for run in all_runs if run["verdict"] != "no result"]
        if not found:
            lines.append(f"| {name} | no result | - | - | - | - | - | - |")
            continue
        quality = [_yes(run, question) for run in found for question in QUALITY]
        lines.append(
            f"| {name} | {_share([run['verdict'] in GOOD for run in found])} | {_share([run['right_place'] for run in found])} "
            f"| {_share([_yes(run, 'right_cause') for run in found])} | {_share(quality)} | {_range([_calls(run) for run in found], '{}')} "
            f"| {_range([run['cost_usd'] for run in found], '${:.2f}')} | {_range([run['seconds'] for run in found], '{} s')} |")
    return "\n".join(lines)


def render(info: dict, runs: list[dict]) -> str:
    if not runs:
        return "No runs were made."
    total = summarize(runs)
    changed = " with unsaved changes" if info.get("changed") else ""
    each = f"{total['cost_per_real_fix']:.2f}" if total["cost_per_real_fix"] is not None else None
    lines = [
        f"Evals of {info['started']}: {info['model']}, agent version {info['version']}{changed}", "", table(runs), "",
        "* Judged by AI, so only a hint. A person checks it with: python -m evals rate", "",
        f"- Bugs really fixed: {total['fixed']} of {total['to_fix']}",
        f"- False fixes, which our checks accepted but the hidden test refused: {total['false_fixes']} of {total['accepted']} accepted fixes",
        f"- Held back when there was nothing to fix: {total['held_back']} of {total['to_hold']}",
        f"- Right in every run: {total['always_right']} of {total['cases']} cases, with up to {total['times']} runs each",
        f"- Named the right line: {total['right_place']}. Right cause, says the judge: {total['right_cause']}",
        f"- Cost per bug really fixed, with failed runs included: {'$' + each if each else 'none was fixed'}",
        f"- Middle run: {total['calls']} tool calls, {total['seconds']} seconds" if total["valid"] else "- No run gave a result",
        f"- Spent: ${total['agents_usd']:.2f} on the agents and ${total['judge_usd']:.2f} on the judge",
    ]
    if total["no_result"]:
        lines.append(f"- Not counted: {total['no_result']} runs had a problem outside the agents")
    if info.get("not_run"):
        lines.append(f"- Not started, because of the spending limit: {info['not_run']} runs")
    if people := agreement(runs):
        lines += ["", "The judge and the person gave the same answer:", *people]
    for run in runs:
        if run["verdict"] not in GOOD:
            why = run.get("problem") or run.get("why_stopped") or "the hidden test failed"
            lines += ["", f"{run['case']}, run {run['number']}: {run['verdict']}. {why}", f"  Read {run['folder']}/log.txt"]
    return "\n".join(lines)


def agreement(runs: list[dict]) -> list[str]:
    """How often the judge agreed with a person, question by question. Answers of "can't tell" don't count."""
    lines = []
    for name in (*CAUSE, *QUALITY):
        both = [(_yes(run, name), _yes(run, name, "person")) for run in runs]
        both = [pair for pair in both if None not in pair]
        if both:
            missed = sum(judge and not person for judge, person in both)
            lines.append(f"- {name}: {sum(a == b for a, b in both)} of {len(both)}. The judge was too kind {missed} times")
    return lines
