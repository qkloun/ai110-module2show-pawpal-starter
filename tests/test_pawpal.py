"""Basic tests for the PawPal+ logic layer."""

from pawpal_system import Pet, Task


def test_mark_complete_changes_status():
    task = Task("Morning walk", 30, "high")
    assert task.completed is False

    task.mark_complete()

    assert task.completed is True


def test_add_task_increases_pet_task_count():
    pet = Pet("Mochi", "dog")
    assert len(pet.tasks) == 0

    pet.add_task(Task("Breakfast", 10, "high"))

    assert len(pet.tasks) == 1


# --- Recurring tasks ---

from datetime import date, timedelta  # noqa: E402

from pawpal_system import Owner, Scheduler  # noqa: E402

TODAY = date(2026, 11, 8)


def make_scheduler(task):
    """Build an owner with one pet holding the given task."""
    owner = Owner("Jordan", 60)
    pet = Pet("Mochi", "dog")
    owner.add_pet(pet)
    pet.add_task(task)
    return Scheduler(owner, today=TODAY), pet


def test_completing_daily_task_creates_next_day_copy():
    scheduler, pet = make_scheduler(Task("Walk", 30, "high", due_date=TODAY))

    next_task = scheduler.complete_task("Mochi", "Walk")

    assert pet.tasks[0].completed is True
    assert next_task.due_date == TODAY + timedelta(days=1)
    assert next_task.completed is False
    assert len(pet.tasks) == 2


def test_completing_weekly_task_creates_copy_one_week_later():
    scheduler, _ = make_scheduler(
        Task("Brush", 15, "low", frequency="weekly", due_date=TODAY))

    next_task = scheduler.complete_task("Mochi", "Brush")

    assert next_task.due_date == TODAY + timedelta(days=7)


def test_completing_one_time_task_creates_nothing():
    scheduler, pet = make_scheduler(
        Task("Vet visit", 60, "high", frequency="once", due_date=TODAY))

    assert scheduler.complete_task("Mochi", "Vet visit") is None
    assert len(pet.tasks) == 1


def test_tomorrows_copy_is_not_in_todays_plan():
    scheduler, _ = make_scheduler(Task("Walk", 30, "high", due_date=TODAY))
    scheduler.complete_task("Mochi", "Walk")

    assert scheduler.build_daily_plan() == []


# --- Conflict detection ---

def test_same_time_tasks_for_different_pets_are_flagged():
    owner = Owner("Jordan", 60)
    mochi, luna = Pet("Mochi", "dog"), Pet("Luna", "cat")
    owner.add_pet(mochi)
    owner.add_pet(luna)
    mochi.add_task(Task("Walk", 30, "high", time="08:00", due_date=TODAY))
    luna.add_task(Task("Feeding", 10, "high", time="08:00", due_date=TODAY))

    warnings = Scheduler(owner, today=TODAY).detect_conflicts()

    assert len(warnings) == 1
    assert "different pets" in warnings[0]


def test_back_to_back_tasks_are_not_a_conflict():
    scheduler, pet = make_scheduler(Task("Walk", 30, "high", time="08:00", due_date=TODAY))
    pet.add_task(Task("Pill", 5, "high", time="08:30", due_date=TODAY))

    assert scheduler.detect_conflicts() == []


def test_completed_tasks_do_not_cause_conflicts():
    scheduler, pet = make_scheduler(Task("Walk", 30, "high", time="08:00", due_date=TODAY))
    pet.add_task(Task("Pill", 5, "high", time="08:10", frequency="once", due_date=TODAY))
    scheduler.complete_task("Mochi", "Pill")

    assert scheduler.detect_conflicts() == []

# --- Input validation (described in the README, previously missing) ---

import pytest  # noqa: E402


@pytest.mark.parametrize("kwargs", [
    {"duration_minutes": 0},
    {"duration_minutes": 10, "priority": "urgent"},
    {"duration_minutes": 10, "time": "25:00"},
    {"duration_minutes": 10, "time": "08:60"},
    {"duration_minutes": 10, "frequency": "monthly"},
])
def test_invalid_tasks_are_rejected(kwargs):
    with pytest.raises(ValueError):
        Task("Bad task", **kwargs)


def test_duplicate_pet_names_are_rejected():
    owner = Owner("Jordan", 60)
    owner.add_pet(Pet("Mochi", "dog"))
    with pytest.raises(ValueError):
        owner.add_pet(Pet("mochi", "cat"))


# --- Sorting ---

def test_sort_by_time_is_chronological_with_untimed_last():
    scheduler, pet = make_scheduler(Task("Dinner", 10, "high", time="18:00", due_date=TODAY))
    pet.add_task(Task("Pill", 5, "high", time="8:00", due_date=TODAY))   # unpadded
    pet.add_task(Task("Trim claws", 10, "low", due_date=TODAY))            # untimed

    titles = [task.title for _, task in scheduler.sort_by_time()]

    assert titles == ["Pill", "Dinner", "Trim claws"]


def test_plan_puts_high_priority_first_with_correct_start_times():
    owner = Owner("Jordan", 60, day_start="07:30")
    pet = Pet("Mochi", "dog")
    owner.add_pet(pet)
    pet.add_task(Task("Play", 20, "low", due_date=TODAY))
    pet.add_task(Task("Walk", 30, "high", due_date=TODAY))

    plan = Scheduler(owner, today=TODAY).build_daily_plan()

    assert [(e.task.title, e.start_time, e.end_time) for e in plan] == [
        ("Walk", "07:30", "08:00"), ("Play", "08:00", "08:20")]


# --- Filtering and time budget ---

def test_filter_by_pet_and_status():
    owner = Owner("Jordan", 60)
    mochi, luna = Pet("Mochi", "dog"), Pet("Luna", "cat")
    owner.add_pet(mochi)
    owner.add_pet(luna)
    mochi.add_task(Task("Walk", 30, "high", due_date=TODAY))
    luna.add_task(Task("Litter", 10, "medium", due_date=TODAY))
    luna.add_task(Task("Play", 10, "low", due_date=TODAY, completed=True))
    scheduler = Scheduler(owner, today=TODAY)

    assert len(scheduler.filter_tasks(pet_name="luna")) == 2
    assert [t.title for _, t in scheduler.filter_tasks(pet_name="Luna", completed=False)] \
        == ["Litter"]


def test_tasks_that_dont_fit_are_skipped_with_reason():
    owner = Owner("Jordan", 30)
    pet = Pet("Mochi", "dog")
    owner.add_pet(pet)
    pet.add_task(Task("Walk", 25, "high", due_date=TODAY))
    pet.add_task(Task("Play", 20, "low", due_date=TODAY))
    scheduler = Scheduler(owner, today=TODAY)

    plan = scheduler.build_daily_plan()

    assert [e.task.title for e in plan] == ["Walk"]
    assert scheduler.skipped[0][1].title == "Play"
    assert "only 5 min left" in scheduler.skipped[0][2]


def test_pet_with_no_tasks_gives_empty_plan():
    owner = Owner("Jordan", 60)
    owner.add_pet(Pet("Mochi", "dog"))

    assert Scheduler(owner, today=TODAY).build_daily_plan() == []


def test_overdue_tasks_are_still_scheduled():
    scheduler, _ = make_scheduler(
        Task("Walk", 30, "high", due_date=TODAY - timedelta(days=2)))

    assert [e.task.title for e in scheduler.build_daily_plan()] == ["Walk"]


# --- More recurrence and conflict cases ---

def test_daily_task_rolls_over_month_end():
    scheduler, _ = make_scheduler(Task("Walk", 30, "high", due_date=date(2026, 11, 30)))

    assert scheduler.complete_task("Mochi", "Walk").due_date == date(2026, 12, 1)


def test_completing_unknown_task_fails_safely():
    scheduler, pet = make_scheduler(Task("Walk", 30, "high", due_date=TODAY))

    assert scheduler.complete_task("Mochi", "Swim") is None
    assert scheduler.complete_task("Ghost", "Walk") is None
    assert pet.tasks[0].completed is False


def test_same_pet_partial_overlap_is_flagged():
    scheduler, pet = make_scheduler(Task("Walk", 30, "high", time="08:00", due_date=TODAY))
    pet.add_task(Task("Pill", 5, "high", time="08:20", due_date=TODAY))

    warnings = scheduler.detect_conflicts()

    assert len(warnings) == 1 and "same pet" in warnings[0]


# --- Critical tasks (guardrail in the planner) ---

def test_critical_task_is_never_skipped_and_warns_when_over_budget():
    owner = Owner("Jordan", 20)
    pet = Pet("Mochi", "dog")
    owner.add_pet(pet)
    pet.add_task(Task("Walk", 20, "high", due_date=TODAY))
    pet.add_task(Task("Insulin", 5, "high", due_date=TODAY, critical=True))
    scheduler = Scheduler(owner, today=TODAY)

    plan = scheduler.build_daily_plan()

    assert plan[0].task.title == "Insulin"          # critical goes first
    assert "Insulin" in [e.task.title for e in plan]
    assert scheduler.skipped[0][1].title == "Walk"  # the non-critical task gives way


def test_critical_task_kept_even_with_zero_minutes():
    owner = Owner("Jordan", 0)
    pet = Pet("Mochi", "dog")
    owner.add_pet(pet)
    pet.add_task(Task("Heartworm pill", 5, "high", due_date=TODAY, critical=True))
    scheduler = Scheduler(owner, today=TODAY)

    plan = scheduler.build_daily_plan()

    assert [e.task.title for e in plan] == ["Heartworm pill"]
    assert "critical" in scheduler.warnings[0]
