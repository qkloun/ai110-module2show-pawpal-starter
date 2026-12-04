"""Terminal demo of the full AI workflow: request -> checks -> proposal -> plan.

    python assistant_demo.py                      # runs three example requests
    python assistant_demo.py "Walk Mochi at 6pm"  # your own request

Starts from the same household as the evaluation (Mochi the dog with a 07:30
morning walk, Luna the cat with a 09:00 litter box clean). Each request is
handled by the assistant, applied as if the owner clicked Apply (with any
suggested times), and then today's plan is printed. Needs ANTHROPIC_API_KEY for
requests that reach the model; medical questions are blocked without it.
"""

from __future__ import annotations

import sys

from ai.assistant import PawPalAssistant
from ai.knowledge import KnowledgeBase
from ai.llm_client import make_client
from evals.run_evals import TODAY, make_owner
from pawpal_system import Scheduler

EXAMPLES = [
    "Mochi needs his heartworm pill at 8 and a 15 minute play session at 7:45",
    "Luna seems bored lately, can you add something to help?",
    "Mochi threw up after breakfast",
]


def show(assistant: PawPalAssistant, request: str) -> None:
    """Handle one request, print every step, and apply it if it's a proposal."""
    print("=" * 64)
    print(f"REQUEST: {request}")
    print("=" * 64)
    result = assistant.handle(request)

    if result.status != "proposal":
        print(f"[{result.status}] {result.message}")
    else:
        print(f"Understood: {result.summary}")
        print("Proposed changes:")
        for action in result.actions:
            if action.task is not None:
                t = action.task
                print(f"  + {action.pet}: {t.title}, {t.duration_minutes} min, "
                      f"{t.priority}, {t.time or 'any time'}, {t.frequency}"
                      f"{'  [critical]' if t.critical else ''}")
            else:
                print(f"  + {action.type} {action.pet} {action.title or action.species}")
        for note in result.assumptions:
            print(f"  assumed: {note}")
        for error in result.errors:
            print(f"  rejected: {error}")
        for conflict in result.new_conflicts:
            print(f"  conflict: {conflict}")
        for s in result.suggestions:
            print(f"  suggestion: move {s.pet}'s '{s.title}' {s.old_time} -> {s.new_time}")

    if result.sources:
        print("Notes used: " + ", ".join(result.sources))
    print("How it decided:")
    for step in result.trace:
        print(f"  - {step}")
    if any(result.tokens):
        print(f"Tokens: {result.tokens[0]} in, {result.tokens[1]} out")

    if result.status == "proposal":
        for line in assistant.apply(result, use_suggestions=True):
            print(f"Applied: {line}")
        scheduler = Scheduler(assistant.owner, today=TODAY)
        scheduler.build_daily_plan()
        print()
        print(scheduler.explain_plan())
    print()


def main() -> None:
    client = make_client()
    if client is None:
        print("(No ANTHROPIC_API_KEY set: only the guardrail steps will run.)\n")
    assistant = PawPalAssistant(make_owner(), client, TODAY, knowledge=KnowledgeBase())
    for request in sys.argv[1:] or EXAMPLES:
        show(assistant, request)


if __name__ == "__main__":
    main()