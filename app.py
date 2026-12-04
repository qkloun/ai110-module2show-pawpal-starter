from datetime import datetime

import streamlit as st

from ai.assistant import PawPalAssistant
from ai.guardrails import is_critical
from ai.knowledge import KnowledgeBase
from ai.llm_client import make_client
from pawpal_system import Owner, Pet, Scheduler, Task

st.set_page_config(page_title="PawPal+", page_icon="🐾", layout="centered")

PRIORITY_LABELS = {"high": "🔴 High", "medium": "🟡 Medium", "low": "🟢 Low"}


def possessive(name: str) -> str:
    """Return "James'" or "Jordan's" depending on the last letter."""
    return f"{name}'" if name.lower().endswith("s") else f"{name}'s"


# --- App memory: create the Owner once, then reuse it on every rerun ---
if "owner" not in st.session_state:
    st.session_state.owner = Owner(name="Jordan", available_minutes=60)

owner = st.session_state.owner

st.title("🐾 PawPal+")
st.caption("Plan your pets' care for the day based on your time and each task's priority.")

# --- Owner info ---
with st.container(border=True):
    st.subheader("Your day")
    col1, col2, col3 = st.columns(3)
    with col1:
        owner.name = st.text_input("Owner name", value=owner.name)
    with col2:
        owner.available_minutes = int(st.number_input(
            "Minutes available", min_value=0, max_value=1440,
            value=owner.available_minutes, step=5,
        ))
    with col3:
        start = st.time_input(
            "Day starts at", step=900,
            value=datetime.strptime(owner.day_start, "%H:%M").time())
        if start is not None:
            owner.day_start = start.strftime("%H:%M")

assistant_tab, pets_tab, tasks_tab, schedule_tab = st.tabs(
    ["🤖 Assistant", "Pets", "Tasks", "Today's schedule"])

# =====================================================================
# Assistant tab: plain-English request -> checked proposal -> owner confirms
# =====================================================================
if "llm_client" not in st.session_state:
    st.session_state.llm_client = make_client()
if "knowledge" not in st.session_state:
    st.session_state.knowledge = KnowledgeBase()

with assistant_tab:
    assistant = PawPalAssistant(owner, st.session_state.llm_client,
                                knowledge=st.session_state.knowledge)
    if st.session_state.llm_client is None:
        st.info("The AI assistant is off because no ANTHROPIC_API_KEY is set. "
                "Everything else in PawPal+ still works.")

    if "assistant_flash" in st.session_state:
        st.success(st.session_state.pop("assistant_flash"))

    with st.form("assistant_form", clear_on_submit=True):
        request = st.text_area(
            "Tell PawPal+ what your pets need",
            placeholder="Mochi needs a heartworm pill every morning at 8 and a "
                        "30 minute walk at 7:30. I already cleaned Luna's litter box.",
            height=90)
        if st.form_submit_button("Ask PawPal+"):
            with st.spinner("Thinking..."):
                st.session_state.proposal = assistant.handle(request)

    result = st.session_state.get("proposal")
    if result is not None:
        st.markdown(f"**You asked:** {result.request}")
        if result.status != "proposal":
            show = st.error if result.status == "blocked" else st.warning
            show(result.message)
            for error in result.errors:
                st.caption(f"Rejected: {error}")
        else:
            if result.summary:
                st.markdown(f"**I understood:** {result.summary}")
            rows = []
            for action in result.actions:
                if action.type == "add_pet":
                    rows.append({"Change": "Add pet", "Pet": action.pet,
                                 "Details": action.species})
                elif action.type == "complete_task":
                    rows.append({"Change": "Mark done", "Pet": action.pet,
                                 "Details": action.title})
                else:
                    t = action.task
                    rows.append({
                        "Change": "Add task", "Pet": action.pet,
                        "Details": (f"{'🔒 ' if t.critical else ''}{t.title}, "
                                    f"{t.duration_minutes} min, {t.priority}, "
                                    f"{t.time or 'any time'}, {t.frequency}")})
            st.table(rows)
            for note in result.assumptions:
                st.caption(f"Assumed: {note}")
            if result.sources:
                st.caption("📚 Pet-care notes used: " + ", ".join(result.sources))
            for error in result.errors:
                st.warning(f"Not included: {error}")
            for warning in result.new_conflicts:
                st.warning(f"Conflict: {warning}")
            for warning in result.plan_warnings:
                st.warning(warning)
            use_suggestions = False
            if result.suggestions:
                for s in result.suggestions:
                    st.info(f"Suggestion: move {s.pet}'s '{s.title}' from {s.old_time} "
                            f"to {s.new_time}. {s.reason}")
                use_suggestions = st.checkbox("Use the suggested times", value=True)

            col1, col2 = st.columns(2)
            if col1.button("✅ Apply these changes", type="primary"):
                log = assistant.apply(result, use_suggestions=use_suggestions)
                st.session_state.assistant_flash = " ".join(log)
                del st.session_state.proposal
                st.rerun()
            if col2.button("Discard"):
                del st.session_state.proposal
                st.rerun()

        with st.expander("How the assistant decided"):
            st.markdown(
                "The AI model only interprets your request. Every proposed change is "
                "checked by PawPal+'s rules (valid times and durations, known pets, "
                "medication and feeding always marked critical), then tried on a copy "
                "of your schedule to look for conflicts. Nothing changes until you "
                "click Apply.")
            for step in result.trace:
                st.markdown(f"- {step}")
            for note in st.session_state.knowledge.notes:
                if note.title in result.sources:
                    st.markdown(f"**📚 {note.title}**")
                    st.caption(note.text)
            if any(result.tokens):
                st.caption(f"Tokens used: {result.tokens[0]} in, {result.tokens[1]} out")

# =====================================================================
# Pets tab: Owner.add_pet()
# =====================================================================
with pets_tab:
    with st.form("add_pet_form", clear_on_submit=True):
        st.markdown("**Add a pet**")
        col1, col2 = st.columns(2)
        with col1:
            pet_name = st.text_input("Pet name")
        with col2:
            species = st.selectbox("Species", ["dog", "cat", "other"])
        if st.form_submit_button("Add pet"):
            if not pet_name.strip():
                st.error("Please enter a pet name.")
            else:
                try:
                    owner.add_pet(Pet(name=pet_name.strip(), species=species))
                    st.success(f"Added {pet_name.strip()}!")
                except ValueError as error:
                    st.error(str(error))

    if owner.pets:
        st.table([
            {
                "Pet": pet.name,
                "Species": pet.species,
                "Open tasks": len(pet.get_pending_tasks()),
            }
            for pet in owner.pets
        ])
    else:
        st.info("No pets yet. Add your first pet above.")

# =====================================================================
# Tasks tab: Pet.add_task(), Scheduler.complete_task(),
#            Scheduler.filter_tasks() + Scheduler.sort_by_time()
# =====================================================================
with tasks_tab:
    # Messages saved before a rerun (so every tab reflects the change right away)
    if "flash" in st.session_state:
        st.success(st.session_state.pop("flash"))

    if not owner.pets:
        st.info("Add a pet first, then you can give it tasks.")
    else:
        with st.form("add_task_form", clear_on_submit=True):
            st.markdown("**Add a task**")
            pet_choice = st.selectbox("For which pet?", [pet.name for pet in owner.pets])
            col1, col2, col3 = st.columns(3)
            with col1:
                task_title = st.text_input("Task title", placeholder="Morning walk")
            with col2:
                duration = st.number_input("Duration (min)", min_value=1,
                                           max_value=240, value=20)
            with col3:
                priority = st.selectbox("Priority", ["low", "medium", "high"], index=2)
            col1, col2 = st.columns(2)
            with col1:
                preferred = st.time_input("Preferred time (optional)",
                                          value=None, step=900)
            with col2:
                frequency = st.selectbox("Repeats", ["daily", "weekly", "once"])
            critical = st.checkbox(
                "Critical (medication or feeding: never skipped). Set automatically "
                "for titles like 'pill' or 'breakfast'.")

            if st.form_submit_button("Add task"):
                if not task_title.strip():
                    st.error("Please enter a task title.")
                else:
                    try:
                        task = Task(
                            title=task_title.strip(),
                            duration_minutes=int(duration),
                            priority=priority,
                            time=preferred.strftime("%H:%M") if preferred else None,
                            frequency=frequency,
                            critical=critical or is_critical(task_title),
                        )
                        owner.get_pet(pet_choice).add_task(task)
                        st.session_state.flash = f"Added '{task.title}' for {pet_choice}."
                        st.rerun()
                    except ValueError as error:
                        st.error(str(error))

        open_tasks = [(pet, task) for pet, task in owner.get_all_tasks()
                      if not task.completed]
        if open_tasks:
            with st.form("complete_task_form"):
                st.markdown("**Mark a task complete**")
                choice = st.selectbox(
                    "Task",
                    range(len(open_tasks)),
                    format_func=lambda i: (
                        f"{open_tasks[i][0].name}: {open_tasks[i][1].title} "
                        f"(due {open_tasks[i][1].due_date:%a %b %d})"),
                )
                if st.form_submit_button("Mark complete"):
                    pet, task = open_tasks[choice]
                    next_task = Scheduler(owner).complete_task(pet.name, task.title)
                    if next_task:
                        st.session_state.flash = (
                            f"Nice! '{task.title}' is done. The next one is due "
                            f"{next_task.due_date:%A, %b %d}.")
                    else:
                        st.session_state.flash = (
                            f"Nice! '{task.title}' is done. It was a one-time task.")
                    st.rerun()

        st.markdown("**All tasks**")
        col1, col2 = st.columns(2)
        with col1:
            pet_filter = st.selectbox("Pet", ["All pets"] + [p.name for p in owner.pets])
        with col2:
            status_filter = st.radio("Status", ["Pending", "Completed", "All"],
                                     horizontal=True)

        scheduler = Scheduler(owner)
        filtered = scheduler.filter_tasks(
            pet_name=None if pet_filter == "All pets" else pet_filter,
            completed={"Pending": False, "Completed": True, "All": None}[status_filter],
        )
        rows = scheduler.sort_by_time(filtered)
        if rows:
            st.caption("Sorted by due date, then preferred time.")
            st.table([
                {
                    "Due": task.due_date.strftime("%a %b %d"),
                    "Time": task.time or "Any time",
                    "Pet": pet.name,
                    "Task": f"{'🔒 ' if task.critical else ''}{task.title}",
                    "Minutes": task.duration_minutes,
                    "Priority": PRIORITY_LABELS[task.priority],
                    "Repeats": task.frequency,
                    "Status": "✅ Done" if task.completed else "Pending",
                }
                for pet, task in rows
            ])
        else:
            st.info("No tasks match these filters.")

# =====================================================================
# Schedule tab: Scheduler.detect_conflicts() + build_daily_plan()
# =====================================================================
with schedule_tab:
    scheduler = Scheduler(owner)
    conflicts = scheduler.detect_conflicts()
    plan = scheduler.build_daily_plan()

    if not plan and not scheduler.skipped:
        st.info("Nothing to schedule today. Add tasks in the Tasks tab.")
    else:
        st.subheader(f"Plan for {possessive(owner.name)} pets")

        used = sum(entry.task.duration_minutes for entry in plan)
        col1, col2, col3 = st.columns(3)
        col1.metric("Tasks scheduled", len(plan))
        col2.metric("Minutes used", f"{used} / {owner.available_minutes}")
        col3.metric("Skipped", len(scheduler.skipped))

        # Conflicts first: they need the owner's attention before the plan is trusted
        if conflicts:
            st.warning(
                f"**{len(conflicts)} time conflict{'s' if len(conflicts) > 1 else ''}** "
                "among your preferred times. You can't do these at once, so PawPal+ "
                "placed them back to back by priority below. To fix this, change one "
                "task's preferred time or shorten it.\n\n"
                + "\n".join(f"- {warning}" for warning in conflicts)
            )

        for warning in scheduler.warnings:
            st.error(f"⚠️ {warning}")

        if plan:
            st.table([
                {
                    "Time": f"{entry.start_time} - {entry.end_time}",
                    "Pet": entry.pet.name,
                    "Task": f"{'🔒 ' if entry.task.critical else ''}{entry.task.title}",
                    "Priority": PRIORITY_LABELS[entry.task.priority],
                    "Why": entry.reason,
                }
                for entry in plan
            ])

        if scheduler.skipped:
            st.warning(
                "**Didn't fit today.** Free up more time or lower other tasks' "
                "priority to include these:\n\n"
                + "\n".join(f"- {pet.name}: {task.title} ({reason})"
                            for pet, task, reason in scheduler.skipped)
            )
        elif not conflicts and not scheduler.warnings:
            st.success("Everything fits, with no time conflicts. You're all set! 🐾")

        with st.expander("How PawPal+ built this plan"):
            st.markdown(
                "Tasks are placed from your day's start time. Critical tasks "
                "(🔒 medication and feeding) go first and are never skipped, then the "
                "highest priority. "
                "Within the same priority, earlier preferred times go first, then "
                "shorter tasks. Tasks that don't fit in your remaining minutes are "
                "skipped, and recurring tasks due on later days are left out."
            )
            st.code(scheduler.explain_plan(), language=None)