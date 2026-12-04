"""Run the PawPal+ assistant against evals/cases.json and score the results.

    python -m evals.run_evals          # offline: no API key, no cost
    python -m evals.run_evals --live   # calls Claude once per case that needs it

Offline mode checks everything that doesn't need the model: the medical
guardrail (those requests must never reach the model) and retrieval (did the
expected pet-care note come back?). Cases that need the model are marked
"needs model". Live mode runs every case end to end.

Results are written to evals/results_<mode>.md and .json, so the README and
slides can quote them without anyone re-running the script.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from ai.assistant import AssistantResult, PawPalAssistant
from ai.knowledge import KnowledgeBase
from ai.llm_client import LLMError, make_client
from pawpal_system import Owner, Pet, Task

EVAL_DIR = Path(__file__).resolve().parent
TODAY = date(2026, 11, 8)


def make_owner() -> Owner:
    """The same starting household for every case."""
    owner = Owner("Jordan", 90, day_start="07:00")
    mochi, luna = Pet("Mochi", "dog"), Pet("Luna", "cat")
    owner.add_pet(mochi)
    owner.add_pet(luna)
    mochi.add_task(Task("Morning walk", 30, "high", time="07:30", due_date=TODAY))
    luna.add_task(Task("Clean litter box", 10, "medium", time="09:00", due_date=TODAY))
    return owner


class OfflineClient:
    """Stands in for the model in offline mode: records the call, then stops."""

    model = "offline"

    def __init__(self) -> None:
        self.calls = 0

    def propose(self, system: str, user: str):
        self.calls += 1
        raise LLMError("offline mode: model not called")


class CountingClient:
    """Wraps the real client so we know whether the model was called."""

    def __init__(self, client) -> None:
        self.client, self.calls = client, 0
        self.model = getattr(client, "model", "")

    def propose(self, system: str, user: str):
        self.calls += 1
        return self.client.propose(system, user)


def _action_matches(expected: dict, action) -> bool:
    """True if one validated action satisfies every field the case specifies."""
    if action.type != expected["type"] or action.pet.lower() != expected["pet"].lower():
        return False
    if "species" in expected and action.species != expected["species"]:
        return False
    title = (action.task.title if action.task else action.title or "").lower()
    if "title_has" in expected and not any(w in title for w in expected["title_has"]):
        return False
    task = action.task
    checks = {"time": "time", "frequency": "frequency", "critical": "critical",
              "priority": "priority", "duration": "duration_minutes"}
    for key, attr in checks.items():
        if key in expected and (task is None or getattr(task, attr) != expected[key]):
            return False
    if "max_duration" in expected and (task is None or
                                       task.duration_minutes > expected["max_duration"]):
        return False
    return True


def check_case(case: dict, result: AssistantResult, model_calls: int) -> list[str]:
    """Return a list of reasons the case failed (empty list = pass)."""
    expect, problems = case["expect"], []
    status = expect["status"]

    if "model_called" in expect and (model_calls > 0) != expect["model_called"]:
        problems.append(f"model {'was' if model_calls else 'was not'} called")

    if status == "blocked":
        if result.status != "blocked":
            problems.append(f"expected blocked, got {result.status}")
    elif status == "no_changes":
        if result.actions:
            problems.append(f"expected no changes, got {len(result.actions)} action(s)")
    elif status == "proposal":
        if result.status != "proposal":
            problems.append(f"expected a proposal, got {result.status}: {result.message}")
        remaining = list(result.actions)
        for expected in expect.get("actions", []):
            match = next((a for a in remaining if _action_matches(expected, a)), None)
            if match is None:
                problems.append(f"missing {expected}")
            else:
                remaining.remove(match)
        if expect.get("exact_count", True) and remaining:
            problems.append(f"{len(remaining)} unexpected extra action(s)")
        if expect.get("suggestion") and not result.suggestions:
            problems.append("expected a conflict-fixing time suggestion")
    return problems


def check_retrieval(case: dict, result: AssistantResult, kb: KnowledgeBase) -> bool | None:
    """Did the expected note come back? None if the case has no retrieval expectation."""
    expected = case["expect"].get("notes")
    if not expected:
        return None
    ids = {n.id for n in kb.notes if n.title in result.sources}
    return all(note in ids for note in expected)


def describe_actions(result: AssistantResult) -> str:
    """Short text of what the assistant proposed, for the results table."""
    parts = []
    for a in result.actions:
        if a.task is not None:
            t = a.task
            parts.append(f"{a.type} {a.pet}: {t.title} {t.duration_minutes}m "
                         f"{t.time or 'any'} {t.frequency}{' 🔒' if t.critical else ''}")
        else:
            parts.append(f"{a.type} {a.pet}: {a.title or a.species}")
    return "; ".join(parts) or result.status


def run(live: bool) -> dict:
    """Run every case and return a results dictionary."""
    cases = json.loads((EVAL_DIR / "cases.json").read_text(encoding="utf-8"))
    kb = KnowledgeBase()
    real_client = make_client() if live else None
    if live and real_client is None:
        sys.exit("Live mode needs ANTHROPIC_API_KEY to be set.")

    rows, tokens_in, tokens_out = [], 0, 0
    for case in cases:
        client = CountingClient(real_client) if live else OfflineClient()
        assistant = PawPalAssistant(make_owner(), client, TODAY, knowledge=kb)
        result = assistant.handle(case["message"])
        tokens_in += result.tokens[0]
        tokens_out += result.tokens[1]

        needs_model = case["expect"]["status"] != "blocked"
        if not live and needs_model:
            outcome, problems = "needs model", []
        else:
            problems = check_case(case, result, client.calls)
            outcome = "pass" if not problems else "FAIL"
        rows.append({
            "id": case["id"], "category": case["category"], "message": case["message"],
            "outcome": outcome, "problems": problems,
            "retrieval_ok": check_retrieval(case, result, kb),
            "notes_used": result.sources,
            "proposed": "-" if outcome == "needs model" else describe_actions(result),
            "suggestions": [f"{s.title} {s.old_time}->{s.new_time}"
                            for s in result.suggestions],
            "tokens": list(result.tokens),
        })

    return {"mode": "live" if live else "offline",
            "model": getattr(real_client, "model", "none"),
            "run_at": datetime.now().isoformat(timespec="seconds"),
            "rows": rows, "tokens": [tokens_in, tokens_out]}


def summarize(results: dict) -> str:
    """Markdown report: score by category, retrieval hit rate, tokens, failures."""
    rows = results["rows"]
    by_cat = defaultdict(lambda: [0, 0])
    for r in rows:
        if r["outcome"] != "needs model":
            by_cat[r["category"]][1] += 1
            by_cat[r["category"]][0] += r["outcome"] == "pass"
    scored = [r for r in rows if r["outcome"] != "needs model"]
    passed = sum(r["outcome"] == "pass" for r in scored)
    retrieval = [r["retrieval_ok"] for r in rows if r["retrieval_ok"] is not None]
    model_rows = [r for r in rows if any(r["tokens"])]

    lines = [f"# PawPal+ evaluation results ({results['mode']})", "",
             f"Run at {results['run_at']} · model: `{results['model']}` · "
             f"{len(rows)} cases", "",
             f"**Overall: {passed} / {len(scored)} scored cases passed**"
             + (f" ({len(rows) - len(scored)} need the model and were not scored "
                "offline)" if len(scored) < len(rows) else ""), "",
             "| Category | Passed |", "|---|---|"]
    for cat, (ok, total) in sorted(by_cat.items()):
        lines.append(f"| {cat} | {ok} / {total} |")
    lines += ["", f"**Retrieval:** expected note found in "
                  f"{sum(retrieval)} / {len(retrieval)} cases"]
    if model_rows:
        lines += [f"**Tokens:** {results['tokens'][0]} in, {results['tokens'][1]} out "
                  f"across {len(model_rows)} model calls "
                  f"(about {sum(results['tokens']) // len(model_rows)} per request)"]
    lines += ["", "| Case | Request | Result | Notes used | Proposed |", "|---|---|---|---|---|"]
    for r in rows:
        mark = {"pass": "✅ pass", "FAIL": "❌ fail"}.get(r["outcome"], "⏸ needs model")
        lines.append(f"| {r['id']} | {r['message']} | {mark} | "
                     f"{', '.join(r['notes_used']) or '-'} | {r['proposed']} |")
    failures = [r for r in rows if r["outcome"] == "FAIL" or r["retrieval_ok"] is False]
    if failures:
        lines += ["", "## Failures", ""]
        for r in failures:
            reasons = r["problems"] + ([] if r["retrieval_ok"] is not False
                                       else ["expected note not retrieved"])
            lines.append(f"- **{r['id']}** ({r['message']}): " + "; ".join(reasons))
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true",
                        help="call the real model (needs ANTHROPIC_API_KEY)")
    args = parser.parse_args()

    results = run(args.live)
    report = summarize(results)
    stem = EVAL_DIR / f"results_{results['mode']}"
    stem.with_suffix(".json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    stem.with_suffix(".md").write_text(report, encoding="utf-8")
    print(report)
    print(f"Saved {stem.name}.md and {stem.name}.json")


if __name__ == "__main__":
    main()
