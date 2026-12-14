from datetime import date, timedelta
from uuid import UUID, uuid4


DEFAULT_SETTINGS = {"daily_minutes": 210, "revision_percent": 20, "subjects": []}
STUDY_MINUTES = 60
MIN_BLOCK_MINUTES = 15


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
        try:
            subject_id = str(UUID(subject["id"])) if subject.get("id") else str(uuid4())
            exam = date.fromisoformat(subject["exam_date"])
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError(f"Enter a valid exam date and subject ID for {name}.") from None
        if exam > today + timedelta(days=365):
            raise ValueError(f"Set an exam date within the next year for {name}.")
        if code in codes or subject_id in ids:
            raise ValueError("Use a unique code for each subject.")
        ids.add(subject_id)
        codes.add(code)

        topics = subject.get("topics")
        if not isinstance(topics, list) or not 1 <= len(topics) <= 60:
            raise ValueError(f"Add between 1 and 60 topics for {name}.")
        topics = [_required_text(topic, 120, "Topic") for topic in topics]
        if len({topic.casefold() for topic in topics}) != len(topics):
            raise ValueError(f"Use each topic name only once in {name}.")
        normalized.append({
            "id": subject_id, "name": name, "code": code,
            "exam_date": exam.isoformat(), "topics": topics,
        })

    return {"daily_minutes": daily, "revision_percent": revision, "subjects": normalized}


def _allocate(tasks, used, subject, topic, kind, minutes, first_day, deadline, daily_minutes):
    day = first_day
    while minutes and day < deadline:
        day_key = day.isoformat()
        available = daily_minutes - used.get(day_key, 0)
        block = min(available, minutes)
        if block >= min(MIN_BLOCK_MINUTES, minutes):
            tasks.append({
                "id": str(uuid4()), "date": day_key, "subject_id": subject["id"],
                "code": subject["code"], "topic": topic, "kind": kind,
                "minutes": block, "completed": False,
            })
            used[day_key] = used.get(day_key, 0) + block
            minutes -= block
        day += timedelta(days=1)
    return minutes


def build_schedule(settings, existing_tasks, today):
    """Schedule study before each exam and retain completed work on a replan."""
    tasks = [task for task in existing_tasks if task["completed"]]
    used = {}
    completed = {}
    for task in tasks:
        day = task["date"]
        used[day] = used.get(day, 0) + task["minutes"]
        key = (task["subject_id"], task["topic"].casefold(), task["kind"])
        completed[key] = completed.get(key, 0) + task["minutes"]

    unscheduled = []
    daily = settings["daily_minutes"]
    revision_percent = settings["revision_percent"]
    subjects = sorted(settings["subjects"], key=lambda subject: subject["exam_date"])
    revision_work = []
    for subject in subjects:
        deadline = date.fromisoformat(subject["exam_date"])
        if deadline <= today:
            continue
        days = (deadline - today).days
        # With a short runway, leave at least one day for new study.
        reserved = min(days - 1, (days * revision_percent + 99) // 100)
        revision_start = deadline - timedelta(days=reserved)
        for topic in subject["topics"]:
            key = (subject["id"], topic.casefold())
            remaining = max(0, STUDY_MINUTES - completed.get((*key, "Study"), 0))
            if remaining:
                remaining = _allocate(tasks, used, subject, topic, "Study", remaining, today, revision_start, daily)
            if remaining:
                unscheduled.append({
                    "code": subject["code"], "topic": topic, "minutes": remaining, "kind": "Study",
                })
            elif reserved:
                revision_work.append((subject, topic, revision_start, deadline))

    for subject, topic, start, deadline in revision_work:
        key = (subject["id"], topic.casefold(), "Revision")
        remaining = max(0, 30 - completed.get(key, 0))
        remaining = _allocate(tasks, used, subject, topic, "Revision", remaining, start, deadline, daily)
        if remaining:
            unscheduled.append({
                "code": subject["code"], "topic": topic, "minutes": remaining, "kind": "Revision",
            })

    tasks.sort(key=lambda task: task["date"])
    return tasks, unscheduled
