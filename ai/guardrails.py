"""Guardrails that run before and after the LLM.

Before: questions about symptoms, doses or emergencies are answered with a
"contact your vet" message and never reach the model.
After: every action the model proposes is checked against a fixed schema and
built through Task's own validation; anything invalid is rejected with a reason.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pawpal_system import FREQUENCIES, PRIORITY_SCORES, Owner, Pet, Task

MAX_MESSAGE_LENGTH = 500
MAX_ACTIONS = 10
SPECIES = ("dog", "cat", "other")
ACTION_TYPES = ("add_pet", "add_task", "complete_task")

VET_MESSAGE = (
    "This sounds like a health question, and PawPal+ isn't able to give medical "
    "advice. Please contact your vet. If it's urgent (trouble breathing, a seizure, "
    "possible poisoning, heavy bleeding), call an emergency vet or the ASPCA Animal "
    "Poison Control Center right away. Once you have your vet's instructions, I can "
    "add them to your schedule."
)

# Symptoms, emergencies and dosing questions. Scheduling a pill is fine;
# asking how much to give is not.
MEDICAL_PATTERNS = [
    r"\bvomit\w*", r"\bthrow(ing|s)? up\b", r"\bthrew up\b", r"\bdiarrh?ea\b",
    r"\bbleed\w*", r"\bblood\w*", r"\bseizure\w*", r"\blimp\w*", r"\blethargic\b",
    r"\bnot eating\b", r"\bwon'?t eat\b", r"\bstopped eating\b", r"\bpoison\w*",
    r"\btoxic\b", r"\bate (some |a )?(chocolate|grapes?|raisins?|xylitol|onions?)\b",
    r"\bsick\b", r"\binjur\w*", r"\bemergency\b", r"\bbreathing\b", r"\bswollen\b",
    r"\bdos(e|es|age|ing)\b", r"\b\d+(\.\d+)?\s?mg\b", r"\bmilligrams?\b",
    r"\bhow much (medicine|medication|meds)\b", r"\bdiagnos\w*", r"\bsymptom\w*",
    r"\bhow much\b.*\b(give|take)\b",
    r"\b(ibuprofen|advil|tylenol|acetaminophen|aspirin|benadryl|naproxen)\b",
]

# Titles that mean medication or feeding: these tasks are always critical.
CRITICAL_PATTERNS = [
    r"\bmed(s|ication|icine)?\b", r"\bpills?\b", r"\binsulin\b", r"\bheartworm\b",
    r"\btablets?\b", r"\binjection\b", r"\bfeed(ing)?\b", r"\bbreakfast\b",
    r"\blunch\b", r"\bdinner\b", r"\bmeal\b", r"\bfood\b", r"\bwater\b",
]


@dataclass
class InputCheck:
    """Result of checking a user message before it reaches the LLM."""

    allowed: bool
    category: str = "ok"          # "ok", "medical", "empty", "too_long"
    message: str = ""


@dataclass
class ValidatedAction:
    """One model-proposed action that passed every check."""

    type: str
    pet: str
    species: str | None = None
    task: Task | None = None
    title: str | None = None      # for complete_task
    auto_critical: bool = False   # True when the guardrail (not the model) set critical


@dataclass
class ValidationResult:
    """Actions that passed, plus a reason for each one that didn't."""

    actions: list[ValidatedAction] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _matches(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text, re.IGNORECASE) for p in patterns)


def check_message(text: str) -> InputCheck:
    """Decide whether a message may be sent to the LLM."""
    stripped = (text or "").strip()
    if not stripped:
        return InputCheck(False, "empty", "Please type a request, like "
                          "\"Add a 20 minute walk for Mochi at 7:30 every day.\"")
    if len(stripped) > MAX_MESSAGE_LENGTH:
        return InputCheck(False, "too_long", f"Please keep requests under "
                          f"{MAX_MESSAGE_LENGTH} characters.")
    if _matches(MEDICAL_PATTERNS, stripped):
        return InputCheck(False, "medical", VET_MESSAGE)
    return InputCheck(True)


def is_critical(title: str) -> bool:
    """Return True if a task title looks like medication or feeding."""
    return _matches(CRITICAL_PATTERNS, title or "")


def validate_actions(proposal: dict, owner: Owner) -> ValidationResult:
    """Check the model's proposed actions; build Tasks only from valid ones.

    Pets added earlier in the same proposal count as existing, so
    "add Biscuit and give him a walk" works in one request.
    """
    result = ValidationResult()
    raw_actions = proposal.get("actions") if isinstance(proposal, dict) else None
    if not isinstance(raw_actions, list):
        result.errors.append("The assistant's reply had no list of actions.")
        return result
    if len(raw_actions) > MAX_ACTIONS:
        result.errors.append(f"Only the first {MAX_ACTIONS} actions were considered.")
        raw_actions = raw_actions[:MAX_ACTIONS]

    known_pets = {pet.name.lower(): pet.name for pet in owner.pets}

    for number, raw in enumerate(raw_actions, start=1):
        label = f"Action {number}"
        if not isinstance(raw, dict):
            result.errors.append(f"{label}: not a valid action.")
            continue
        kind = raw.get("type")
        pet_name = str(raw.get("pet") or "").strip()
        if kind not in ACTION_TYPES:
            result.errors.append(f"{label}: unknown action type {kind!r}.")
            continue
        if not pet_name:
            result.errors.append(f"{label}: no pet named.")
            continue

        if kind == "add_pet":
            species = str(raw.get("species") or "other").lower()
            if species not in SPECIES:
                species = "other"
            if pet_name.lower() in known_pets:
                result.errors.append(f"{label}: you already have a pet named {pet_name}.")
                continue
            known_pets[pet_name.lower()] = pet_name
            result.actions.append(ValidatedAction("add_pet", pet_name, species=species))
            continue

        if pet_name.lower() not in known_pets:
            result.errors.append(
                f"{label}: there's no pet named {pet_name}. Add the pet first.")
            continue
        pet_name = known_pets[pet_name.lower()]

        title = str(raw.get("title") or "").strip()
        if not title:
            result.errors.append(f"{label}: the task has no title.")
            continue

        if kind == "complete_task":
            pet = owner.get_pet(pet_name)
            if pet is None or not any(t.title.lower() == title.lower() and not t.completed
                                      for t in pet.tasks):
                result.errors.append(
                    f"{label}: {pet_name} has no open task called '{title}'.")
                continue
            exact = next(t.title for t in pet.tasks
                         if t.title.lower() == title.lower() and not t.completed)
            result.actions.append(ValidatedAction("complete_task", pet_name, title=exact))
            continue

        # add_task: build through Task's own validation
        priority = str(raw.get("priority") or "medium").lower()
        frequency = str(raw.get("frequency") or "daily").lower()
        if priority not in PRIORITY_SCORES:
            result.errors.append(f"{label}: priority {priority!r} isn't low/medium/high.")
            continue
        if frequency not in FREQUENCIES:
            result.errors.append(f"{label}: repeat setting {frequency!r} isn't "
                                 "daily/weekly/once.")
            continue
        try:
            duration = int(raw.get("duration_minutes"))
        except (TypeError, ValueError):
            result.errors.append(f"{label}: '{title}' needs a duration in minutes.")
            continue
        if duration > 240:
            result.errors.append(f"{label}: '{title}' is {duration} min; the limit is 240.")
            continue
        time = raw.get("time") or None
        model_critical = bool(raw.get("critical"))
        guard_critical = is_critical(title)
        try:
            task = Task(title=title, duration_minutes=duration, priority=priority,
                        time=time, frequency=frequency,
                        critical=model_critical or guard_critical)
        except (ValueError, AttributeError) as error:
            result.errors.append(f"{label}: '{title}' was rejected ({error}).")
            continue
        if task.critical and task.priority != "high":
            task.priority = "high"   # critical care is always high priority
        result.actions.append(ValidatedAction(
            "add_task", pet_name, task=task,
            auto_critical=guard_critical and not model_critical))

    return result


def find_pet(owner: Owner, name: str) -> Pet | None:
    """Small helper used by the assistant when applying actions."""
    return owner.get_pet(name)
