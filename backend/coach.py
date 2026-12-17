"""Planning entry point for the Coaching Agent."""
import os
import re
from copy import deepcopy
from datetime import date, timedelta
from uuid import uuid4

from planner import available_windows, build_schedule, capacity, reconcile_proposal_ids, timed_tasks, validate_placement


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "half": 0.5}


def get_exam_schedule(plan):
    return [{key: subject[key] for key in ("id", "name", "code", "exam_date")}
            for subject in plan["settings"]["subjects"] if subject["exam_date"]]


def get_progress_summary(plan, today, minute):
    """Use recorded task completion and scheduled time as the available evidence."""
    return {
        "completed": sum(task["completed"] for task in plan["tasks"]),
        "missed": sum(task["kind"] != "Unavailable" and not task["completed"] and
                      (task["date"] < today.isoformat() or
                       (task["date"] == today.isoformat() and task["start"] + task["minutes"] <= minute))
                      for task in plan["tasks"]),
    }


def study_agenda(plan, day, today, minute):
    day_key = day.isoformat()
    sessions = sorted((task for task in plan["tasks"] if task["date"] == day_key
                       and task["kind"] != "Unavailable"), key=lambda task: task["start"])
    lines = [day.strftime("%A, %B %d").replace(" 0", " ")]
    lines.extend(f"Exam: {exam['name']}" for exam in get_exam_schedule(plan) if exam["exam_date"] == day_key)
    completed = sum(task["completed"] for task in sessions)
    pending = [task for task in sessions if not task["completed"]]
    upcoming = [task for task in pending if day > today or
                (day == today and task["start"] + task["minutes"] > minute)]

    def clock(value):
        return f"{value // 60:02d}:{value % 60:02d}"

    if upcoming:
        for task in upcoming[:5]:
            start, end = task["start"], task["start"] + task["minutes"]
            lines.append(f"{clock(start)}–{clock(end)} · {task['code']} · {task['topic']} ({task['kind']})")
        if len(upcoming) > 5:
            lines.append(f"{len(upcoming) - 5} more sessions in the calendar.")
    else:
        lines.append("No study sessions left for this day." if sessions else "No study sessions scheduled for this day.")
    if completed:
        lines.append(f"Completed: {completed}.")
    if missed := len(pending) - len(upcoming):
        lines.append(f"Missed: {missed}. Ask me to reschedule missed sessions if you want to catch up.")
    return "\n".join(lines)


def interpret_locally(message, plan, today):
    prompt = message.lower().replace("’", "'")
    weekday = next((i for i, name in enumerate(WEEKDAYS) if re.search(rf"\b{name}s?\b", prompt)), None)
    target = today
    if "tomorrow" in prompt:
        target += timedelta(days=1)
    elif "yesterday" in prompt:
        target -= timedelta(days=1)
    elif weekday is not None:
        target += timedelta(days=(weekday - today.weekday()) % 7)
    if match := re.search(r"\b\d{4}-\d{2}-\d{2}\b", prompt):
        target = date.fromisoformat(match[0])
    recurring = bool(re.search(r"\b(every|each|weekly)\b", prompt) or
                     (weekday is not None and WEEKDAYS[weekday] + "s" in prompt))
    amount = re.search(r"\b(\d+|one|two|three|four|half)\s*(hours?|hrs?|h\b|minutes?|mins?)", prompt)
    minutes = None
    if amount:
        value = NUMBERS.get(amount[1])
        if value is None:
            value = int(amount[1])
        minutes = int(value * (60 if amount[2].startswith("h") else 1))
    exams = get_exam_schedule(plan)
    subject = next((item for item in exams
                    if any(re.search(rf"\b{re.escape(item[key].lower())}\b", prompt) for key in ("code", "name"))), None)
    named_subject = subject is not None
    if not subject:
        subject = min((item for item in exams if item["exam_date"] > today.isoformat()),
                      key=lambda item: item["exam_date"], default=None)
    subject_id = subject["id"] if subject else None
    if "missed" in prompt or "fell behind" in prompt:
        return {"action": "recover", "date": target.isoformat() if target < today else None}
    if re.search(r"\b(free|off|unavailable)\b", prompt):
        return {"action": "day_off", "date": target.isoformat(), "weekday": weekday if recurring else None}
    if "morning" in prompt and "evening" in prompt:
        return {"action": "move_evening"}
    if clock := re.search(r"\b(?:after|from|at)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", prompt):
        hour = int(clock[1])
        if clock[3]:
            hour = hour % 12 + (12 if clock[3] == "pm" else 0)
        if hour < 24 and int(clock[2] or 0) < 60:
            return {"action": "preferred_start", "start": hour * 60 + int(clock[2] or 0)}
    if "revision" in prompt and minutes and subject_id:
        return {"action": "revision", "minutes": minutes, "subject_id": subject_id}
    if "prioriti" in prompt:
        if subject_id and (named_subject or "next exam" in prompt):
            return {"action": "prioritize", "subject_id": subject_id,
                    "date": target.isoformat() if target > today else None}
        return {"action": "clarify", "question": "Which subject from your Planner should I prioritize?"}
    if minutes is not None and re.search(r"\b(only|have|limit|available|max)\b", prompt):
        return {"action": "limit", "date": target.isoformat(), "minutes": minutes}
    if re.search(r"\b(?:what (?:should|can|do) i (?:study|revise|practice)|"
                 r"what(?:'s| is) (?:on|in) (?:my |the )?(?:schedule|calendar|plan)|"
                 r"show (?:me )?(?:my )?(?:study )?(?:schedule|plan|sessions))\b", prompt):
        return {"action": "agenda", "date": target.isoformat()}
    return {"action": "clarify"}


def interpret(message, history, plan, today, minute):
    local_intent = interpret_locally(message, plan, today)
    model_name = os.getenv("NUDGE_GEMINI_MODEL")
    if local_intent["action"] == "agenda" or not model_name or not (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
        return local_intent

    from typing import Literal

    from langchain.agents import create_agent
    from langchain.agents.structured_output import ToolStrategy
    from langchain_google_genai import ChatGoogleGenerativeAI
    from pydantic import BaseModel

    class Adjustment(BaseModel):
        action: Literal["clarify", "recover", "day_off", "move_evening", "preferred_start", "revision", "prioritize", "limit"]
        date: str | None = None
        weekday: int | None = None
        minutes: int | None = None
        start: int | None = None
        subject_id: str | None = None
        question: str | None = None

    def exams() -> list[dict]:
        """Read the Planner's subject IDs and exam dates."""
        return get_exam_schedule(plan)

    def progress() -> dict:
        """Read available completion and missed-session counts."""
        return get_progress_summary(plan, today, minute)

    def schedule() -> dict:
        """Read upcoming calendar availability and session types."""
        end = (today + timedelta(days=14)).isoformat()
        return {"daily_minutes": plan["settings"]["daily_minutes"], "constraints": plan.get("constraints", {}),
                "sessions": [{key: task[key] for key in ("date", "start", "minutes", "kind", "code", "completed")}
                             for task in plan["tasks"] if today.isoformat() <= task["date"] < end][:100]}

    agent = create_agent(
        model=ChatGoogleGenerativeAI(model=model_name, api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"),
                                     timeout=20, max_retries=0),
        tools=[exams, progress, schedule], response_format=ToolStrategy(Adjustment),
        system_prompt=f"""You are Nudge's Coaching Agent handling planning requests. Today is {today}.
Read the relevant tools before proposing one supported adjustment. Never claim a plan was saved.
Use ISO dates and minutes since midnight. For repeating days off set weekday (Monday 0 through Sunday 6).
Use preferred_start only for a lasting preference, limit for a dated capacity limit and day_off for a date or weekday.
Use move_evening for moving future morning sessions to evening. Use recover for missed work.
Ask a concise clarification when the student requests something outside these actions or the date is ambiguous.
Use a subject ID from the exams tool for revision or prioritization.""",
    )
    result = agent.invoke({"messages": [*history, {"role": "user", "content": message}]},
                          config={"recursion_limit": 12})
    return result["structured_response"].model_dump()


def _move_sessions(tasks, moving, settings, constraints, today, minute, evening=False):
    ids = {task["id"] for task in moving}
    tasks = [task for task in tasks if task["id"] not in ids]
    subjects = {item["id"]: item for item in settings["subjects"]}
    unscheduled = []
    for task in sorted(moving, key=lambda item: (item["kind"] == "Revision", item["date"], item["start"])):
        day = max(today, date.fromisoformat(task["date"]))
        subject = subjects.get(task["subject_id"])
        deadline = day
        if subject:
            exam_date = subject["exam_date"]
            deadline = date.fromisoformat(exam_date) if exam_date else max(day + timedelta(days=1), today + timedelta(days=366))
        remaining = task["minutes"]
        first = True
        study_day, study_end = ("", 0)
        if task["kind"] == "Revision":
            study_day, study_end = max(
                ((item["date"], item["start"] + item["minutes"]) for item in tasks
                 if item["kind"] == "Study" and item["subject_id"] == task["subject_id"] and
                 item["topic"].casefold() == task["topic"].casefold()), default=("", 0))
            if study_day:
                day = max(day, date.fromisoformat(study_day))
        while remaining and day < deadline:
            after = max(17 * 60 if evening else 0, study_end if day.isoformat() == study_day else 0)
            for start, end in available_windows(settings, constraints, tasks, day, today, minute, after):
                length = min(end - start, remaining)
                if length < min(15, remaining):
                    continue
                tasks.append({**task, "id": task["id"] if first else str(uuid4()),
                              "date": day.isoformat(), "start": start, "minutes": length})
                first = False
                remaining -= length
                if not remaining:
                    break
            day += timedelta(days=1)
        if remaining:
            unscheduled.append({key: task[key] for key in ("code", "topic", "kind")} | {"minutes": remaining})
    return tasks, unscheduled


def propose_adjustment(plan, intent, today, minute):
    action = intent["action"]
    if action == "clarify":
        return None, intent.get("question") or "Tell me which day, subject, or study hours you want to change."
    if action == "agenda":
        return None, study_agenda(plan, date.fromisoformat(intent["date"]), today, minute)
    settings = deepcopy(plan["settings"])
    constraints = deepcopy(plan.get("constraints", {}))
    tasks = timed_tasks(plan["tasks"])
    pending = [task for task in tasks if not task["completed"] and task["kind"] != "Unavailable"]
    future = [task for task in pending if task["date"] >= today.isoformat()]
    scope = "Temporary adjustment"
    day = date.fromisoformat(intent["date"]) if intent.get("date") else today
    if action in ("limit", "day_off") and not today <= day <= today + timedelta(days=365):
        raise ValueError("Choose a date between today and one year from now.")

    if action in ("prioritize", "revision"):
        if intent.get("subject_id") not in {subject["id"] for subject in settings["subjects"] if subject["exam_date"]}:
            raise ValueError("Set an exam date before asking to prioritize study or revision for this subject.")
        if action == "revision" and not 15 <= (intent.get("minutes") or 0) <= 720:
            raise ValueError("Enter between 15 and 720 revision minutes.")
        if action == "revision":
            constraints.setdefault("revision_targets", {})[intent["subject_id"]] = intent["minutes"]
        scheduled, unscheduled = build_schedule(settings, tasks, today, constraints, minute, intent)
        reconcile_proposal_ids(scheduled, tasks)
        message = "Scheduled revision before the exam." if action == "revision" else "Gave the selected subject first access to study time."
        if action == "prioritize" and intent.get("date"):
            count = sum(task["subject_id"] == intent["subject_id"] and not task["completed"] and
                        task["kind"] == "Study" and task["date"] >= intent["date"] for task in scheduled)
            if count:
                message += f" {count} study sessions still fall on or after {intent['date']}."
    else:
        if action == "preferred_start":
            start = intent.get("start")
            if type(start) is not int or not 0 <= start <= 1425:
                raise ValueError("Choose a study start time before 23:46.")
            settings["preferred_start"] = start
            scope = "Study preference"
            moving = [task for task in future if task["start"] < start]
            message = f"Set your preferred start to {start // 60:02d}:{start % 60:02d}."
        elif action == "move_evening":
            moving = [task for task in future if task["start"] < 12 * 60]
            message = "Moved morning study to 17:00 or later where time was available."
        elif action == "recover":
            moving = [task for task in pending if
                      (task["date"] < today.isoformat() or (task["date"] == today.isoformat() and
                       task["start"] + task["minutes"] <= minute)) and
                      (not intent.get("date") or task["date"] == day.isoformat())]
            message = "Found new time for missed study where possible."
        else:
            weekday = intent.get("weekday") if action == "day_off" else None
            limit = 0 if action == "day_off" else intent.get("minutes")
            if type(limit) is not int or not 0 <= limit <= 720:
                raise ValueError("Enter a daily limit between 0 and 720 minutes.")
            if weekday is not None:
                if type(weekday) is not int or not 0 <= weekday <= 6:
                    raise ValueError("Choose a valid weekday.")
                constraints["free_weekdays"] = sorted({*constraints.get("free_weekdays", []), weekday})
                scope = "Recurring constraint"
                message = f"Keep every {WEEKDAYS[weekday].title()} free."
            else:
                constraints.setdefault("daily_limits", {})[day.isoformat()] = limit
                message = f"{day.strftime('%a, %b %d')} is {'free' if limit == 0 else f'limited to {limit} study minutes'}."
            moving = []
            loads = {}
            for task in sorted(tasks, key=lambda item: (not item["completed"], item["start"])):
                key = task["date"]
                task_day = date.fromisoformat(key)
                affected = task_day >= today and (task_day == day if weekday is None else task_day.weekday() == weekday)
                if not affected or task["kind"] == "Unavailable":
                    continue
                total = loads.get(key, 0) + task["minutes"]
                if not task["completed"] and total > capacity(settings, constraints, task_day):
                    moving.append(task)
                else:
                    loads[key] = total
        topics = {(task["subject_id"], task["topic"].casefold()) for task in moving if task["kind"] == "Study"}
        moved_ids = {task["id"] for task in moving}
        moving.extend(task for task in future if task["kind"] == "Revision" and task["id"] not in moved_ids
                      and (task["subject_id"], task["topic"].casefold()) in topics)
        scheduled, unscheduled = _move_sessions(tasks, moving, settings, constraints, today, minute, action == "move_evening")
        unscheduled = [*plan["unscheduled"], *unscheduled]

    changed = {task["id"]: task for task in scheduled}
    before = {task["id"]: task for task in tasks}
    exam_dates = {subject["id"]: subject["exam_date"] for subject in settings["subjects"]}
    for task in scheduled:
        if task["completed"] or task["kind"] == "Unavailable" or task == before.get(task["id"]):
            continue
        deadline = exam_dates.get(task["subject_id"])
        if deadline and task["date"] >= deadline:
            raise ValueError("An adjustment would put study on or after its exam date.")
        validate_placement(task, (other for other in scheduled if other is not task), settings, constraints)
    edits = sum(before.get(key) != changed.get(key) for key in before.keys() | changed.keys())
    if edits:
        message += f" {edits} calendar changes."
    if unscheduled:
        message += f" {len(unscheduled)} items still need study time."
    if not edits and settings == plan["settings"] and constraints == plan.get("constraints", {}) and unscheduled == plan["unscheduled"]:
        return None, "There are no matching sessions to adjust."
    focus_date = day.isoformat() if action in ("day_off", "limit") else None
    return {"settings": settings, "constraints": constraints, "tasks": scheduled, "unscheduled": unscheduled,
            "scope": scope, "message": message, "focus_date": focus_date}, message
