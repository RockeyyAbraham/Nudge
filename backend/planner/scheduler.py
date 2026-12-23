from collections import defaultdict, deque
from datetime import date, timedelta
from uuid import UUID, uuid4

from .syllabus import syllabus_topics


DEFAULT_SETTINGS = {"daily_minutes": 210, "revision_percent": 20, "subjects": []}
STUDY_MINUTES = 60
MIN_BLOCK_MINUTES = 15
STUDY_BREAK_MINUTES = 10
# Local study windows leave the night, breakfast, lunch, and dinner free.
STUDY_WINDOWS = ((9 * 60, 12 * 60 + 30), (13 * 60 + 30, 18 * 60 + 30), (19 * 60 + 30, 21 * 60 + 30))
LATEST_STUDY_START = STUDY_WINDOWS[-1][1] - MIN_BLOCK_MINUTES


def remove_exam(plan, subject_id, include_manual=False):
    """Clear a scheduled exam and its pending work while preserving study history."""
    subject = next((item for item in plan["settings"]["subjects"] if item["id"] == subject_id), None)
    if not subject or not subject["exam_date"]:
        raise LookupError
    subject["exam_date"] = None
    plan["tasks"] = [task for task in plan["tasks"] if task["subject_id"] != subject_id or task["completed"]
                     or (task.get("manual") and not include_manual)]
    plan["unscheduled"] = [item for item in plan["unscheduled"] if item["code"] != subject["code"]]
    plan.get("constraints", {}).get("revision_targets", {}).pop(subject_id, None)


def _integer(value, minimum, maximum, label):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}.")
    return value


def _required_text(value, limit, label):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError(f"{label} must have 1 to {limit} characters.")
    return value.strip()


def validate_settings(data, today):
    if not isinstance(data, dict):
        raise ValueError("Enter valid plan settings.")
    daily = _integer(data.get("daily_minutes"), 15, 720, "Daily study minutes")
    revision = _integer(data.get("revision_percent"), 0, 80, "Revision percentage")
    subjects = data.get("subjects")
    if not isinstance(subjects, list) or len(subjects) > 12:
        raise ValueError("Add up to 12 subjects.")

    normalized = []
    ids = set()
    codes = set()
    for subject in subjects:
        if not isinstance(subject, dict):
            raise ValueError("Enter valid subject details.")
        name = _required_text(subject.get("name"), 80, "Subject name")
        code = _required_text(subject.get("code"), 12, "Subject code").upper()
        exam_date = subject.get("exam_date")
        try:
            subject_id = str(UUID(subject["id"])) if subject.get("id") else str(uuid4())
            exam = None if exam_date in (None, "") else date.fromisoformat(exam_date)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError(f"Enter a valid exam date and subject ID for {name}.") from None
        if exam and exam > today + timedelta(days=365):
            raise ValueError(f"Set an exam date within the next year for {name}.")
        if code in codes or subject_id in ids:
            raise ValueError("Use a unique code for each subject.")
        ids.add(subject_id)
        codes.add(code)

        module_count = subject.get("module_count")
        if module_count is not None:
            module_count = _integer(module_count, 1, 4, "Modules to cover")
            topics = syllabus_topics(code, module_count)
        else:
            topics = subject.get("topics")
        if not isinstance(topics, list) or len(topics) > 60:
            raise ValueError(f"Add up to 60 topics for {name}.")
        topics = [_required_text(topic, 120, "Topic") for topic in topics]
        if len({topic.casefold() for topic in topics}) != len(topics):
            raise ValueError(f"Use each topic name only once in {name}.")
        normalized.append({
            "id": subject_id, "name": name, "code": code,
            "exam_date": exam.isoformat() if exam else None, "topics": topics,
        })
        if module_count is not None:
            normalized[-1]["module_count"] = module_count

    start = data.get("preferred_start")
    if start is not None:
        start = _integer(start, 0, 1425, "Preferred start")
    return {"daily_minutes": daily, "revision_percent": revision, "subjects": normalized,
            "preferred_start": start}


def allocate_study(tasks, task, minutes, first_day, deadline, find_slot):
    """Place study blocks with a rest break, keeping an existing ID for the first moved block."""
    day = first_day
    task_id = task.get("id")
    while minutes and day < deadline:
        slot = find_slot(day, min(STUDY_MINUTES, minutes))
        if slot is None:
            day += timedelta(days=1)
            continue
        start, block = slot
        tasks.append({**task, "id": task_id or str(uuid4()), "date": day.isoformat(),
                      "start": start, "minutes": block})
        task_id = None
        minutes -= block
    return minutes


def build_schedule(settings, existing_tasks, today, constraints=None, minute=0, intent=None):
    """Schedule study before each exam and retain completed work on a replan."""
    constraints = constraints or {}
    intent = intent or {}
    tasks = [task for task in timed_tasks(existing_tasks)
             if task["completed"] or task["kind"] == "Unavailable" or
             (task.get("manual") and task["date"] >= today.isoformat())]
    completed = {}
    for task in tasks:
        if task["kind"] == "Unavailable":
            continue
        key = (task["subject_id"], task["topic"].casefold(), task["kind"])
        completed[key] = completed.get(key, 0) + task["minutes"]

    unscheduled = []
    revision_percent = settings["revision_percent"]
    priority = intent.get("subject_id") if intent.get("action") == "prioritize" else None
    subjects = sorted((subject for subject in settings["subjects"] if subject["exam_date"] and subject["topics"]), key=lambda subject: (
        subject["id"] != priority, subject["exam_date"]))
    revision_work = []

    def study_slot(day, minutes):
        return available_study_slot(settings, constraints, tasks, day, today, minute, minutes)

    for subject in subjects:
        deadline = date.fromisoformat(subject["exam_date"])
        if deadline <= today:
            continue
        days = (deadline - today).days
        # With a short runway, leave at least one day for new study.
        reserved = min(days - 1, (days * revision_percent + 99) // 100)
        extra = constraints.get("revision_targets", {}).get(subject["id"], 0)
        if extra:
            reserved = min(days - 1, max(reserved, (extra + settings["daily_minutes"] - 1) // settings["daily_minutes"]))
        revision_start = deadline - timedelta(days=reserved)
        study_deadline = revision_start
        if subject["id"] == priority and intent.get("date"):
            study_deadline = max(today, min(study_deadline, date.fromisoformat(intent["date"])))
        revision_each = (extra + len(subject["topics"]) - 1) // len(subject["topics"])
        for topic in subject["topics"]:
            key = (subject["id"], topic.casefold())
            task = {"subject_id": subject["id"], "code": subject["code"], "topic": topic,
                    "kind": "Study", "completed": False}
            remaining = max(0, STUDY_MINUTES - completed.get((*key, "Study"), 0))
            if remaining:
                remaining = allocate_study(tasks, task, remaining, today, study_deadline, study_slot)
            if remaining and study_deadline < revision_start:
                remaining = allocate_study(tasks, task, remaining, study_deadline, revision_start, study_slot)
            if remaining:
                unscheduled.append({
                    "code": subject["code"], "topic": topic, "minutes": remaining, "kind": "Study",
                })
            elif reserved or extra:
                revision_work.append((subject, topic, revision_start if reserved else today, deadline, max(30, revision_each)))

    for subject, topic, start, deadline, target in revision_work:
        key = (subject["id"], topic.casefold(), "Revision")
        remaining = max(0, target - completed.get(key, 0))
        placements = [(task["date"], task["start"] + task["minutes"]) for task in tasks
                      if task["kind"] == "Study" and task["subject_id"] == subject["id"]
                      and task["topic"].casefold() == key[1]]
        study_date, study_end = max(placements, default=("", 0))
        if study_date:
            start = max(start, date.fromisoformat(study_date))

        def revision_slot(day, minutes):
            after = study_end if day.isoformat() == study_date else 0
            return available_study_slot(settings, constraints, tasks, day, today, minute, minutes, after)

        task = {"subject_id": subject["id"], "code": subject["code"], "topic": topic,
                "kind": "Revision", "completed": False}
        remaining = allocate_study(tasks, task, remaining, start, deadline, revision_slot)
        if remaining:
            unscheduled.append({
                "code": subject["code"], "topic": topic, "minutes": remaining, "kind": "Revision",
            })

    tasks.sort(key=lambda task: (task["date"], task["start"]))
    return tasks, unscheduled


def reconcile_proposal_ids(tasks, existing_tasks):
    """Match equivalent sessions so the proposal can describe moves."""
    pinned = {task["id"] for task in tasks if task["completed"] or task.get("manual") or task["kind"] == "Unavailable"}
    consumed = set()
    old = [task for task in existing_tasks if task["id"] not in pinned]

    def signature(task, exact):
        work = (task["subject_id"], task["topic"], task["kind"], task["minutes"])
        return (*work, task["date"], task["start"]) if exact else work

    for exact in (True, False):
        available = defaultdict(deque)
        for task in old:
            if task["id"] not in consumed:
                available[signature(task, exact)].append(task["id"])
        for task in tasks:
            if task["id"] in pinned:
                continue
            matches = available[signature(task, exact)]
            if matches:
                task["id"] = matches.popleft()
                pinned.add(task["id"])
                consumed.add(task["id"])


def timed_tasks(tasks):
    """Give date-only plans deterministic times without changing their ordering."""
    result = []
    used = {}
    for original in tasks:
        task = dict(original)
        day = task["date"]
        task.setdefault("start", used.get(day, 0))
        used[day] = max(used.get(day, 0), task["start"] + task["minutes"])
        result.append(task)
    return result


def occurs(task, day):
    key = day.isoformat()
    return task["date"] == key or (
        task.get("weekly") and key > task["date"] and
        date.fromisoformat(task["date"]).weekday() == day.weekday())


def capacity(settings, constraints, day):
    if day.weekday() in constraints.get("free_weekdays", []):
        return 0
    return min(settings["daily_minutes"], constraints.get("daily_limits", {}).get(day.isoformat(), 1440))


def available_study_slot(settings, constraints, tasks, day, today, minute, requested, after=0):
    relevant = [task for task in tasks if occurs(task, day)]
    remaining = capacity(settings, constraints, day) - sum(
        task["minutes"] for task in relevant if task["kind"] != "Unavailable")
    minimum = min(MIN_BLOCK_MINUTES, requested)
    if remaining < minimum:
        return None
    preferred = settings.get("preferred_start") or 0
    # Older plans could save preferences after the protected overnight cutoff.
    lower = max(minute if day == today else 0, after, preferred if preferred <= LATEST_STUDY_START else 0)
    busy = []
    for task in relevant:
        rest = 0 if task["kind"] == "Unavailable" else STUDY_BREAK_MINUTES
        busy.append((task["start"] - rest, task["start"] + task["minutes"] + rest))
    busy.sort()
    best = None
    for opening, end in STUDY_WINDOWS:
        start = max(opening, lower)
        for occupied_start, occupied_end in busy + [(end, end)]:
            length = min(occupied_start, end, start + requested, start + remaining) - start
            if length == requested:
                return start, length
            if length >= minimum and (best is None or length > best[1]):
                best = start, length
            if occupied_start >= end:
                break
            start = max(start, occupied_end)
    return best


def calendar_task(data, settings, existing=None):
    if not isinstance(data, dict):
        raise ValueError("Enter valid session details.")
    kind = data.get("kind")
    if kind not in ("Study", "Revision", "Practice", "Unavailable"):
        raise ValueError("Choose a session type.")
    topic = _required_text(data.get("topic"), 120, "Topic or activity")
    try:
        day = date.fromisoformat(data.get("date")).isoformat()
    except (TypeError, ValueError):
        raise ValueError("Enter a valid date.") from None
    start = _integer(data.get("start"), 0, 1439, "Start time")
    minutes = _integer(data.get("minutes"), 1, 1440 - start, "Duration")
    task = {"id": existing["id"] if existing else str(uuid4()), "manual": True,
            "kind": kind, "topic": topic, "date": day, "start": start, "minutes": minutes,
            "completed": data.get("completed") is True and kind != "Unavailable"}
    if kind == "Unavailable":
        task.update(subject_id="", code="", weekly=data.get("weekly") is True)
    else:
        subject = next((item for item in settings["subjects"] if item["id"] == data.get("subject_id")), None)
        if not subject:
            raise ValueError("Choose a subject from the Planner.")
        if not task["completed"] and subject["exam_date"] and day >= subject["exam_date"]:
            raise ValueError("Schedule this session before its exam date.")
        task.update(subject_id=subject["id"], code=subject["code"])
    return task


def validate_placement(task, others, settings, constraints):
    day = date.fromisoformat(task["date"])
    scheduled = task["minutes"]
    for other in others:
        if other["date"] == task["date"] and other["kind"] != "Unavailable":
            scheduled += other["minutes"]
        other_day = date.fromisoformat(other["date"])
        if not (occurs(other, day) or occurs(task, other_day)):
            continue
        if task["start"] < other["start"] + other["minutes"] and other["start"] < task["start"] + task["minutes"]:
            raise ValueError(f"This time overlaps with {other['topic']}.")
    if task["kind"] != "Unavailable" and not task["completed"]:
        if scheduled > capacity(settings, constraints, day):
            raise ValueError("This session exceeds the study capacity for that day.")
