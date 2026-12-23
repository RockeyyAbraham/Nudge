"""Interpret student requests and prepare Planner proposals."""
import logging
import os
import re
from collections import defaultdict
from copy import deepcopy
from datetime import date, timedelta

from .scheduler import (
    LATEST_STUDY_START, STUDY_MINUTES, STUDY_WINDOWS, allocate_study, available_study_slot, build_schedule,
    capacity, reconcile_proposal_ids, remove_exam, timed_tasks, validate_placement,
)


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = {alias: number for number, name in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"), 1) for alias in (name, name[:3])}
MONTHS.update({"sept": 9, "decmeber": 12, "decmber": 12, "decemeber": 12})
MONTH_PATTERN = "|".join(MONTHS)
DAY_NUMBER = r"(?:[12][0-9]|3[01]|0?[1-9])(?:st|nd|rd|th)?"
DAY_LIST = rf"{DAY_NUMBER}(?:(?:\s*,\s*(?:and\s+)?|\s+(?:and|&)\s+){DAY_NUMBER})*"
WEEKDAY_PATTERN = "|".join(WEEKDAYS)
NAMED_DATES = re.compile(
    rf"\b(?:(?P<left>{DAY_LIST})\s+(?:(?:{WEEKDAY_PATTERN}),?\s+)?(?:of\s+)?(?P<after>{MONTH_PATTERN})\b|"
    rf"(?P<before>{MONTH_PATTERN})\s+(?P<right>{DAY_LIST})\b)(?:,?\s+(?P<year>\d{{4}})\b)?"
)
MORNING_TO_EVENING = re.compile(r"(?=[\s\S]*\bmornings?\b)[\s\S]*\b(?:to|in|into|for)\s+(?:the\s+)?evenings?\b")
SCHEDULE_EDIT = re.compile(r"\b(?:edit|move|change|adjust|shift|reschedule|switch)\b")
CLOCK_TIME = re.compile(r"(?<![\w:])(?:\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?|\d{1,2}:\d{2})(?![\w:])")
MOVE_DESTINATION = re.compile(r"\b(?:to|into|for(?!\s+(?:the\s+)?topic)|until)\b|->|\u2192")
MOVE_DATE = re.compile(rf"\b(?:today|tomorrow|yesterday|{WEEKDAY_PATTERN}|{MONTH_PATTERN}|\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}(?:st|nd|rd|th))\b")
OTHER_DAY = re.compile(r"\b(?:another|(?:a\s+)?different|some other|(?:the\s+)?next)\s+day\b")
PERIOD = {"morning": (540, 750), "afternoon": (810, 1020), "evening": (1020, 1290), "night": (1170, 1290)}
MOVE_FOLLOW_UP = re.compile(r"(?:please\s+)?(?:move|shift|reschedule)\s+(?:it|(?:that|the|this)\s+(?:session|one|topic))(?:\s+please)?[.!]?")
START_PREFERENCE = re.compile(r"\b(?:prefer|usual|usually|default|going forward|from now on|every day|daily)\b")
UNAVAILABLE = re.compile(
    r"\b(?:can(?:not|'t) (?:do|study|make)|won't be able to study|unavailable|"
    r"(?:lost|missed)\s+(?:\d+\s+days?\s+)?|keep\b.{0,60}\bfree|(?:days?|dates?) off)\b"
)
NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "half": 0.5}
READ_ONLY_ACTIONS = {"agenda", "progress", "module_progress", "exam_status", "availability", "answer"}


def get_exam_schedule(plan):
    return [{key: subject[key] for key in ("id", "name", "code", "exam_date")}
            for subject in plan["settings"]["subjects"] if subject["exam_date"]]


def get_progress_summary(plan, today, minute, subject=None):
    """Separate finished, missed, upcoming, and unscheduled work."""
    sessions = [task for task in plan["tasks"] if task["kind"] != "Unavailable"
                and (subject is None or task["subject_id"] == subject["id"])]
    completed = sum(task["completed"] for task in sessions)
    missed = sum(not task["completed"] and (task["date"] < today.isoformat() or
                 (task["date"] == today.isoformat() and task["start"] + task["minutes"] <= minute))
                 for task in sessions)
    unscheduled = {(item["code"], item["topic"], item["kind"]) for item in plan["unscheduled"]
                   if subject is None or item["code"] == subject["code"]}
    return {
        "sessions": len(sessions),
        "completed": completed,
        "missed": missed,
        "upcoming": len(sessions) - completed - missed,
        "unscheduled": len(unscheduled),
    }


def named_subjects(plan, prompt):
    matches = []
    for subject in plan["settings"]["subjects"]:
        name = subject["name"].lower()
        words = [word for word in re.findall(r"[a-z0-9]+", name) if word not in {"and", "of", "for", "the"}]
        initials = "".join(word[0] for word in words)
        aliases = {name, subject["code"].lower()}
        if len(initials) >= 2:
            aliases.add(initials)
        if subject["code"] == "PCCST402":
            aliases.add("dbms")
        if any(alias and re.search(rf"\b{re.escape(alias)}\b", prompt) for alias in aliases):
            matches.append(subject)
    return matches


def progress_answer(plan, subject, today, minute):
    counts = get_progress_summary(plan, today, minute, subject)
    scope = f" for {subject['name']}" if subject else ""
    completed, sessions = counts["completed"], counts["sessions"]
    remaining = []
    if counts["upcoming"]:
        remaining.append(f"{counts['upcoming']} still on the calendar")
    if counts["missed"]:
        remaining.append(f"{counts['missed']} missed")
    if counts["unscheduled"]:
        remaining.append(f"{counts['unscheduled']} work items without a scheduled time")
    if not sessions:
        result = f"You don't have any study or revision sessions on the calendar{scope} yet."
    elif completed == sessions and not remaining:
        result = f"You've checked off every session{scope}. Nice work!"
    else:
        result = f"You've checked off {completed} of {sessions} {'session' if sessions == 1 else 'sessions'}{scope}."
    if remaining:
        result += f" Here's what's left: {', '.join(remaining)}."
    return result


def module_progress_answer(plan, subject, today, minute):
    if subject is None:
        return "Which subject should I check? I can show you how many modules you've finished and what's still on the calendar."

    name = subject["name"]
    modules = defaultdict(set)
    for topic in subject["topics"]:
        if match := re.match(r"^M([1-4]) · ", topic):
            modules[int(match[1])].add(topic.casefold())
    if not modules:
        return (f"I can see your study sessions for {name}, but the topics aren't linked to syllabus modules. "
                "Choose how many modules to cover in Exams so I can track them.")

    today_key = today.isoformat()
    exam_day = subject["exam_date"]
    completed = defaultdict(int)
    upcoming = defaultdict(int)
    for task in plan["tasks"]:
        if task["subject_id"] != subject["id"] or task["kind"] != "Study":
            continue
        day = task["date"]
        if exam_day and day >= exam_day:
            continue
        topic = task["topic"].casefold()
        if task["completed"]:
            completed[topic] += task["minutes"]
        elif day > today_key or (day == today_key and task["start"] + task["minutes"] > minute):
            upcoming[topic] += task["minutes"]

    finished = 0
    on_track = 0
    details = []
    for number, topics in sorted(modules.items()):
        done = sum(completed[topic] >= STUDY_MINUTES for topic in topics)
        if done == len(topics):
            finished += 1
        else:
            on_track += all(completed[topic] + upcoming[topic] >= STUDY_MINUTES for topic in topics)
        details.append(f"Module {number}: {done}/{len(topics)} topics done")

    count = len(modules)
    label = "module" if count == 1 else "modules"
    if exam_day:
        exam_label = date.fromisoformat(exam_day).strftime("%b %d").replace(" 0", " ")
        result = f"For your {name} exam on {exam_label}, you've finished {finished} of the {count} {label} in your plan."
    else:
        result = f"You've finished {finished} of the {count} {name} {label} in your plan."
    if on_track:
        result += f" {'One more module has' if on_track == 1 else f'{on_track} more modules have'} enough study time on the calendar."
    if gaps := count - finished - on_track:
        result += f" {'One module still needs' if gaps == 1 else f'{gaps} modules still need'} more study time scheduled."
    return f"{result}\n\n" + "\n".join(details)


def exam_answer(plan, subject, today):
    exams = get_exam_schedule(plan)
    if subject:
        if not subject["exam_date"]:
            return f"No exam date is set for {subject['name']}."
        exams = [exam for exam in exams if exam["id"] == subject["id"]]
    else:
        exams = sorted((exam for exam in exams if exam["exam_date"] >= today.isoformat()),
                       key=lambda exam: exam["exam_date"])[:5]
    if not exams:
        return "No upcoming exams are saved in your Planner."
    lines = []
    for exam in exams:
        day = date.fromisoformat(exam["exam_date"])
        days = (day - today).days
        timing = " · today" if days == 0 else f" · in {days} {'day' if days == 1 else 'days'}" if days > 0 else ""
        lines.append(f"{exam['name']} · {day.strftime('%b %d, %Y')}{timing}")
    return "\n".join(lines)


def study_agenda(plan, day, today, minute):
    day_key = day.isoformat()
    sessions = sorted((task for task in plan["tasks"] if task["date"] == day_key
                       and task["kind"] != "Unavailable"), key=lambda task: task["start"])
    lines = [day.strftime("%A, %B %d").replace(" 0", " ")]
    names = {subject["id"]: subject["name"] for subject in plan["settings"]["subjects"]}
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
            name = names.get(task["subject_id"], task["code"])
            lines.append(f"{clock(start)}–{clock(end)} · {name} · {task['topic']} ({task['kind']})")
        if len(upcoming) > 5:
            lines.append(f"{len(upcoming) - 5} more sessions in the calendar.")
    else:
        lines.append("No study sessions left for this day." if sessions else "No study sessions scheduled for this day.")
    if completed:
        lines.append(f"Completed: {completed}.")
    if missed := len(pending) - len(upcoming):
        lines.append(f"Missed: {missed}. Ask me to reschedule missed sessions if you want to catch up.")
    return "\n".join(lines)


def calendar_dates(source, today, history=(), allow_relative=False):
    dates = {date.fromisoformat(match) for match in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", source)}
    groups = [(match["left"] or match["right"], MONTHS[match["after"] or match["before"]], match["year"])
              for match in NAMED_DATES.finditer(source)]
    if not dates and not groups:
        # A short correction can omit the month after mentioning it in the same conversation.
        bare = re.search(rf"\b(?:both|on|do)\s+({DAY_LIST})\b", source)
        if bare and len(re.findall(r"\d+", bare[1])) > 1:
            previous = next((match for turn in reversed(history) if turn["role"] == "user"
                             and (match := NAMED_DATES.search(turn["content"].lower()))), None)
            month = MONTHS[previous["after"] or previous["before"]] if previous else today.month
            groups.append((bare[1], month, previous["year"] if previous else None))
    for days, month, year in groups:
        for number in re.findall(r"\d+", days):
            closest_year = today.year - (month - today.month > 6) + (today.month - month > 6)
            dates.add(date(int(year) if year else closest_year, month, int(number)))
    if allow_relative:
        for word, offset in (("today", 0), ("tomorrow", 1), ("yesterday", -1)):
            if re.search(rf"\b{word}\b", source):
                dates.add(today + timedelta(days=offset))
        if not dates:
            dates.update(today + timedelta(days=(index - today.weekday()) % 7)
                         for index, name in enumerate(WEEKDAYS) if re.search(rf"\b{name}\b", source))
    return sorted(day.isoformat() for day in dates)


def single_move_date(prompt, today):
    try:
        dates = calendar_dates(prompt, today, allow_relative=True)
        weekdays = {index for index, name in enumerate(WEEKDAYS) if re.search(rf"\b{name}\b", prompt)}
        ordinals = {int(match) for match in re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)\b", prompt)}
        if not dates and len(ordinals) == 1:
            dates = [today.replace(day=next(iter(ordinals))).isoformat()]
        if len(dates) != 1:
            return None
        day = date.fromisoformat(dates[0])
    except ValueError:
        return None
    if (weekdays and weekdays != {day.weekday()}) or (ordinals and ordinals != {day.day}):
        return None
    if re.search(rf"\b(?:every|each|weekly)\b|\b(?:this|next) week\b|\bnext (?:{WEEKDAY_PATTERN})\b", prompt):
        return None
    return day.isoformat()


def evening_intent(prompt, today, subject_id):
    day = single_move_date(prompt, today)
    if day is None:
        return {"action": "answer", "answer": "Which single date should I move the morning sessions to the evening on?"}
    return {"action": "move_evening", "date": day, "subject_id": subject_id}


def clock_minutes(value):
    value = re.sub(r"[\s.]", "", value)
    suffix = value[-2:] if value.endswith(("am", "pm")) else ""
    clock = value.removesuffix(suffix)
    hour, _, minute = clock.partition(":")
    hour, minute = int(hour), int(minute or 0)
    if suffix:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if suffix == "pm" else 0)
    elif 1 <= hour <= 12 and ":" not in clock:
        return None
    return hour * 60 + minute if hour < 24 and minute < 60 else None


def move_topic(text, subjects):
    """Keep meaningful words from the session description, including unknown topics."""
    text = CLOCK_TIME.sub(" ", text)
    text = NAMED_DATES.sub(" ", text)
    text = MOVE_DATE.sub(" ", text)
    text = SCHEDULE_EDIT.sub(" ", text)
    for subject in subjects:
        name = subject["name"].lower()
        initials = "".join(w[0] for w in name.split() if w not in {"and", "of", "for", "the"})
        for alias in (name, subject["code"].lower(), initials, "dbms" if subject["code"] == "PCCST402" else ""):
            if alias:
                text = re.sub(rf"\b{re.escape(alias)}\b", " ", text)
    noise = set("man bro hey can could would you u please pls i want need just one single theone a an my the this "
                "that it on of for at in from by only current currently scheduled starting starts start study studying "
                "session topic block class lesson revision practice time slot me s".split())
    return {word.removesuffix("s") for word in re.findall(r"\w+", text)
            if word not in noise and word not in PERIOD}


def session_move_intent(prompt, today, subject_id, subjects=()):
    def ask(question):
        return {"action": "clarify", "question": question}

    # Split on a destination cue followed by a time, day or part of day.
    # For example, "for the topic Decision Trees" belongs to the source.
    prompt = re.sub(r"\b(mon|tue|wed|thu|fri|sat|sun)\b", lambda m: next(
        day for day in WEEKDAYS if day.startswith(m[0])), prompt)
    prompt = prompt.replace("day after tomorrow", (today + timedelta(days=2)).isoformat())
    prompt = re.sub(r"\b(tonight)\b", "today night", prompt)
    edit = SCHEDULE_EDIT.search(prompt)
    left, right = prompt, ""
    for cue in MOVE_DESTINATION.finditer(prompt, edit.end() if edit else 0):
        tail = prompt[cue.end():].strip()
        destination_text = re.sub(r"^(?:(?:the|this|on|at|around|about|exactly|in)\s+)+", "", tail)
        if (MOVE_DATE.match(destination_text) or OTHER_DAY.match(destination_text)
                or re.match(r"\d|next\b|morning\b|afternoon\b|evening\b|night\b", destination_text)):
            left, right = prompt[:cue.start()], tail
            break

    if re.search(r"\b(?:or|except|instead of|not|never|don't)\b", prompt):
        return ask("Which single session and destination should I use? Your plan is unchanged.")
    if re.search(rf"\b(?:at|to|for)\s+\d{{1,2}}\b(?!:|\s*(?:[ap]\.?m|{MONTH_PATTERN}))", prompt):
        return ask("What time did you mean? Please include AM or PM.")
    sources, targets = CLOCK_TIME.findall(left), CLOCK_TIME.findall(right)
    if len(sources) > 1 or len(targets) > 1 or re.search(r"\b(?:every|each|weekly|all|both|sessions|topics)\b", prompt):
        return ask("Which single session should I move? Give me its date and start time.")
    if any(clock_minutes(t) is None for t in sources + targets):
        return ask("What times should I use? Please include AM or PM or use a 24-hour clock.")
    source = clock_minutes(sources[0]) if sources else None
    destination = clock_minutes(targets[0]) if targets else None
    period = next((word for word in PERIOD if re.search(rf"\b{word}\b", right)), None)
    original_period = next((word for word in PERIOD if re.search(rf"\b{word}\b", left)), None)
    if period and destination is None:
        destination = PERIOD[period][0]
    day = single_move_date(left, today)
    target_day = single_move_date(right, today)
    other_day = bool(OTHER_DAY.search(right))
    if (MOVE_DATE.search(left) and not day) or (MOVE_DATE.search(right) and not target_day):
        return ask("Which single date is that session on? Please check the date and weekday.")
    # "to 7pm on Thursday" scopes the move, "to Thursday at 7pm" changes days.
    if not day and target_day and sources and targets and CLOCK_TIME.search(right).start() < MOVE_DATE.search(right).start():
        day, target_day = target_day, None
    # Never silently ignore a second topic, date or unsupported destination.
    remainder = OTHER_DAY.sub(" ", right)
    remainder = re.sub(r"\b(?:around|about|exactly|same|instead|day|later|now)\b", " ", remainder)
    if move_topic(remainder, subjects) or (other_day and target_day):
        return {**ask("Which day and time should I use for the new slot?"), "try_move": True}
    topic = move_topic(left, subjects)
    if destination is None and not target_day and not other_day:
        return {**ask("What time should I move it to? Include AM or PM."), "try_move": True}
    if not day and not topic and not subject_id and source is None and not original_period:
        return ask("Which single date is that session on?")
    kind = next((k for k in ("Revision", "Practice", "Study") if re.search(rf"\b{k.lower()}\b", left)), None)
    return {"action": "move_session", "date": day, "target_date": target_day, "other_day": other_day,
            "next_day": bool(re.search(r"\bnext day\b", right)),
            "subject_id": subject_id, "source_start": source, "start": destination, "topic": topic,
            "kind": kind, "period": original_period, "target_period": period}


def resume_session_move(prompt, plan, today, history):
    if not history or history[-1]["role"] != "assistant":
        return None
    previous_reply = history[-1]["content"].lower()
    if MOVE_FOLLOW_UP.fullmatch(prompt) and previous_reply.startswith("i can move "):
        return {"action": "answer", "answer": "The move is ready to review. Select Apply changes to save it."}
    choosing_source = previous_reply.startswith("which single date")
    choosing_target = previous_reply.startswith("what time should")
    if not (choosing_source or choosing_target or previous_reply.startswith(
            ("i can move ", "what time does", "when does the session", "ask me about your study plan"))):
        return None
    if SCHEDULE_EDIT.search(prompt) and not MOVE_FOLLOW_UP.fullmatch(prompt):
        return None
    if not (CLOCK_TIME.fullmatch(prompt) or MOVE_FOLLOW_UP.fullmatch(prompt) or
            (choosing_source and (single_move_date(prompt, today) or
                                  re.fullmatch(r"(?:the )?(?:study|revision|practice)(?: one| session)?", prompt))) or
            (choosing_target and (single_move_date(prompt, today) or OTHER_DAY.fullmatch(prompt)))):
        return None
    reply = prompt
    for turn in reversed(history[:-1]):
        if turn["role"] != "user":
            continue
        prior = turn["content"].lower().strip()
        if CLOCK_TIME.fullmatch(prior) or MOVE_FOLLOW_UP.fullmatch(prior):
            if MOVE_FOLLOW_UP.fullmatch(reply):
                reply = prior
            continue
        if not SCHEDULE_EDIT.search(prior):
            return None
        if choosing_source:
            # Resolve an unqualified hour only against the choices just shown.
            if bare := re.search(r"\bat (\d{1,2})\b(?!:|\s*[ap]\.?m)", reply):
                options = {time for time in CLOCK_TIME.findall(previous_reply)
                           if int(time.split(":")[0]) % 12 == int(bare[1]) % 12 and time.endswith(":00")}
                if len(options) != 1:
                    return {"action": "clarify", "question": "Which single date and time? Include AM or PM."}
                reply = reply[:bare.start()] + "at " + options.pop() + reply[bare.end():]
            prior = reply + " " + prior
        elif choosing_target:
            prior += " to " + reply
        matches = named_subjects(plan, prior)
        if len(matches) > 1:
            return {"action": "clarify", "question": "Which subject's session should I move?"}
        intent = session_move_intent(prior, today, matches[0]["id"] if matches else None, matches)
        if not choosing_source and not choosing_target and CLOCK_TIME.fullmatch(reply) and intent["action"] == "move_session":
            intent["start"] = clock_minutes(reply)
        return intent
    return None


def interpret_locally(message, plan, today, history=()):
    prompt = message.lower().replace("’", "'").strip()
    matches = named_subjects(plan, prompt)
    subject_id = matches[0]["id"] if len(matches) == 1 else None
    if resumed := resume_session_move(prompt, plan, today, history):
        return resumed
    singular = re.search(r"\b(?:session|topic|revision|practice|block|single|one)\b", prompt)
    if MORNING_TO_EVENING.match(prompt) and not singular and not CLOCK_TIME.search(prompt):
        # Only explicit group requests can reach the bulk morning action.
        description = re.sub(r"\b(?:mornings?|evenings?|sessions?|all|every|to|into)\b", " ", prompt)
        if move_topic(description, matches) and not re.search(r"\bsessions\b", prompt):
            singular = True
    if SCHEDULE_EDIT.search(prompt) and (
        CLOCK_TIME.search(prompt) or singular
        or (not MORNING_TO_EVENING.match(prompt) and not UNAVAILABLE.search(prompt) and re.search(r"\b(?:move|shift|reschedule)\b", prompt)
            and MOVE_DESTINATION.search(prompt) and not re.search(r"\b(?:exams?|sessions|missed|plans)\b", prompt))
    ):
        if re.search(r"\b(?:don't|do not|never)\s+(?:move|shift|reschedule)\b", prompt):
            return {"action": "clarify", "question": "Okay, I'll leave the session where it is."}
        if len(matches) > 1:
            return {"action": "clarify", "question": "Which subject's session should I move?"}
        return session_move_intent(prompt, today, subject_id, subjects=matches)
    if (re.search(r"\b(?:delete|remove|cancel|clear|drop)\b"
                  r"(?:(?!\b(?:sessions?|blocks?|before|after|for)\b).){0,80}\bexams?\b", prompt)
            and not re.search(r"\b(?:don't|do not|never|without|instead of)\b", prompt)
            and not prompt.startswith(("what if ", "how do i "))):
        if subject_id is None:
            return {"action": "answer", "answer": "Which subject's exam should I remove from your calendar?"}
        return {"action": "delete_exam", "subject_id": subject_id,
                "include_manual": bool(re.search(r"\b(?:sessions?|study blocks?)\b", prompt))}
    previous_user = next((turn["content"].lower() for turn in reversed(history) if turn["role"] == "user"), "")
    correction = re.search(r"\b(?:just|only)\b", prompt) and SCHEDULE_EDIT.search(prompt)
    evening_move = SCHEDULE_EDIT.search(prompt) and MORNING_TO_EVENING.match(prompt)
    if evening_move and re.search(r"\b(?:don't|do not|never)\s+(?:move|shift|reschedule)\s+(?:(?:the|my|any)\s+)?(?:morning|sessions?)\b", prompt):
        return {"action": "answer", "answer": "Okay, I'll leave those morning sessions in place."}
    if evening_move or (correction and MORNING_TO_EVENING.match(previous_user)):
        previous_matches = named_subjects(plan, previous_user) if correction and not matches else []
        if len(previous_matches) == 1:
            subject_id = previous_matches[0]["id"]
        return evening_intent(prompt, today, subject_id)
    if UNAVAILABLE.search(prompt) and not prompt.startswith(("what if ", "what did ", "how many ")):
        try:
            blocked = calendar_dates(re.split(r"\b(?:before|until|by)\b", prompt, maxsplit=1)[0], today, history)
        except ValueError:
            return {"action": "answer", "answer": "That date doesn't look valid. Which day or days should I keep free?"}
        if blocked:
            return {"action": "day_off", "dates": blocked}
    weekday = next((i for i, name in enumerate(WEEKDAYS) if re.search(rf"\b{name}s?\b", prompt)), None)
    target = today
    if "tomorrow" in prompt:
        target += timedelta(days=1)
    elif "yesterday" in prompt:
        target -= timedelta(days=1)
    elif weekday is not None:
        target += timedelta(days=(weekday - today.weekday()) % 7)
    if exact_date := single_move_date(prompt, today):
        target = date.fromisoformat(exact_date)
    recurring = bool(re.search(r"\b(every|each|weekly)\b", prompt) or
                     (weekday is not None and WEEKDAYS[weekday] + "s" in prompt))
    amount = re.search(r"\b(\d+|one|two|three|four|half)\s*(hours?|hrs?|h\b|minutes?|mins?)", prompt)
    minutes = None
    if amount:
        value = NUMBERS.get(amount[1])
        if value is None:
            value = int(amount[1])
        minutes = int(value * (60 if amount[2].startswith("h") else 1))
    if re.search(r"\bmod+ules?\b", prompt) and re.search(
        r"\b(?:how many|which|cover(?:ed|age)?|finish(?:ed)?|complet(?:e|ed)|progress)\b", prompt
    ) and not re.search(r"\b(?:plan|schedule|add|move|remove)\s+(?:\d+|a|my|modules?)\b", prompt):
        if not matches:
            for turn in reversed(history):
                if turn["role"] == "user":
                    matches = named_subjects(plan, turn["content"].lower())
                    if matches:
                        break
            if not matches:
                matches = plan["settings"]["subjects"]
        return {"action": "module_progress", "subject_id": matches[0]["id"] if len(matches) == 1 else None}
    if re.search(r"\b(?:progress|how (?:much|many).*(?:left|remaining|completed|finished|missed)|"
                 r"(?:have (?:i|we)|(?:i|we) have) (?:already )?(?:completed|finished|done)|"
                 r"(?:did (?:i|we)|(?:am i|are we)) (?:finish|complete|done|behind|on track)|"
                 r"(?:is|are) .+ (?:complete|completed|finished|done))\b", prompt):
        return {"action": "progress", "subject_id": subject_id}
    if re.search(r"\b(?:when .{0,70}exam|what(?:'s| is) (?:my |the )?next exam|"
                 r"how (?:long|many days) .{0,70}exam|(?:list|show)(?: me)? (?:my )?(?:upcoming )?exams)\b", prompt):
        return {"action": "exam_status", "subject_id": subject_id}
    if re.search(r"\b(?:how much (?:study )?time do i have|what(?:'s| is) my (?:daily |study )?capacity|"
                 r"is (?:today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday) free)\b", prompt):
        return {"action": "availability", "date": target.isoformat()}
    if re.search(r"\b(?:what (?:should|can|do) i (?:study|revise|practice)|"
                 r"what(?:'s| is) (?:on|in) (?:my |the )?(?:schedule|calendar|plan)|"
                 r"what(?:'s| is) my (?:study )?(?:schedule|plan)|"
                 r"show (?:me )?(?:my )?(?:study )?(?:schedule|plan|sessions))\b", prompt):
        return {"action": "agenda", "date": target.isoformat()}

    if not subject_id and ("next exam" in prompt or len(plan["settings"]["subjects"]) == 1):
        subject = min((item for item in get_exam_schedule(plan) if item["exam_date"] > today.isoformat()),
                      key=lambda item: item["exam_date"], default=None)
        subject_id = subject["id"] if subject else None
    if "missed" in prompt or "fell behind" in prompt:
        return {"action": "recover", "subject_id": matches[0]["id"] if len(matches) == 1 else None,
                "date": target.isoformat() if target < today or "today" in prompt else None}
    if re.search(r"\b(free|off|unavailable)\b", prompt):
        return {"action": "day_off", "date": None if recurring else target.isoformat(),
                "weekday": weekday if recurring else None}
    if START_PREFERENCE.search(prompt) and not SCHEDULE_EDIT.search(prompt) and not calendar_dates(prompt, today, allow_relative=True) and (
        clock := re.search(r"\b(?:after|from|at)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", prompt)
    ):
        hour = int(clock[1])
        if clock[3]:
            hour = hour % 12 + (12 if clock[3] == "pm" else 0)
        if hour < 24 and int(clock[2] or 0) < 60:
            return {"action": "preferred_start", "start": hour * 60 + int(clock[2] or 0)}
    if "revision" in prompt and minutes and subject_id:
        return {"action": "revision", "minutes": minutes, "subject_id": subject_id}
    if "prioriti" in prompt:
        if subject_id and (matches or "next exam" in prompt):
            return {"action": "prioritize", "subject_id": subject_id,
                    "date": target.isoformat() if target > today else None}
        return {"action": "clarify", "question": "Which subject from your Planner should I prioritize?"}
    if minutes is not None and re.search(r"\b(only|have|limit|available|max)\b", prompt):
        return {"action": "limit", "date": target.isoformat(), "minutes": minutes}
    return {"action": "clarify"}


def topic_words(text):
    return {word.removesuffix("s") for word in re.findall(r"\w+", text.casefold())}


def validated_move(intent, message, plan, today, local):
    """Convert model selectors into a bounded request for the same one-session executor."""
    unclear = {"action": "clarify", "question": "Which session should I move, and to what day or time?"}
    prompt = message.casefold()
    if re.search(r"\b(?:don't|never|do not|all|both|every|sessions|weekly)\b", prompt):
        return unclear
    if intent["dates"] or intent["weekday"] is not None or intent["include_manual"] or intent["minutes"] is not None:
        return unclear
    try:
        for key in ("date", "target_date"):
            value = intent[key]
            if value is not None and date.fromisoformat(value).isoformat() != value:
                return unclear
    except ValueError:
        return unclear
    # A model must not pick one of several identical topics by inventing a
    # source date/time, or silently substitute another explicit weekday.
    supplied = {intent["date"], intent["target_date"]} - {None}
    weekdays = {i for i, name in enumerate(WEEKDAYS) if re.search(rf"\b{name}\b", prompt)}
    if weekdays - {date.fromisoformat(day).weekday() for day in supplied}:
        return unclear
    dated_prompt = prompt.replace("day after tomorrow", (today + timedelta(days=2)).isoformat())
    try:
        mentioned = set(calendar_dates(dated_prompt, today, allow_relative=True))
    except ValueError:
        return unclear
    if mentioned and not mentioned <= supplied:
        return unclear
    if supplied and not MOVE_DATE.search(prompt):
        return unclear
    if intent["date"] and intent["target_date"] and len(mentioned) == 1 and len(supplied) > 1:
        return unclear
    clocks = [clock_minutes(token) for token in CLOCK_TIME.findall(prompt)]
    if clocks and (None in clocks or sorted(clocks) != sorted(
            t for t in (intent["source_start"], intent["start"]) if t is not None)):
        return unclear
    if intent["source_start"] is not None and not clocks:
        return unclear
    subject = intent["subject_id"]
    named = named_subjects(plan, prompt)
    if subject and not any(item["id"] == subject for item in plan["settings"]["subjects"]):
        return unclear
    if len(named) > 1 or (named and subject and named[0]["id"] != subject):
        return unclear
    if named:
        subject = named[0]["id"]
    topic = topic_words(intent["topic"] or "")
    if topic and not topic <= topic_words(prompt):
        return unclear
    if not (topic or subject or intent["source_start"] is not None or intent["date"]):
        return unclear
    choice = intent["day_choice"]
    if choice and intent["target_date"]:
        return unclear
    start = intent["start"]
    if start is None and intent["target_period"]:
        start = PERIOD[intent["target_period"]][0]
    if start is None and not intent["target_date"] and choice not in {"next", "another"}:
        return unclear
    move = {"action": "move_session", "date": intent["date"], "subject_id": subject,
            "topic": topic, "source_start": intent["source_start"], "kind": intent["kind"],
            "period": intent["period"], "start": start, "target_date": intent["target_date"],
            "target_period": intent["target_period"], "other_day": choice in {"next", "another"},
            "next_day": choice == "next"}
    if local["action"] == "move_session":
        if local["target_date"] != move["target_date"] or local["date"] != move["date"]:
            return unclear
        for key in ("source_start", "start", "kind", "period", "target_period"):
            if local[key] is not None and move[key] != local[key]:
                return unclear
        if local["topic"] and not topic:
            return unclear
        if local["other_day"] != move["other_day"] or local["next_day"] != move["next_day"]:
            return unclear
    return move


# Fields that the respective Python executors actually honor. Reject extra
# constraints instead of silently dropping them and widening a calendar edit.
EDIT_FIELDS = {
    "day_off": {"date", "dates", "weekday"},
    "limit": {"date", "minutes"},
    "recover": {"date", "subject_id"},
    "revision": {"subject_id", "minutes"},
    "prioritize": {"subject_id", "date"},
    "preferred_start": {"start"},
    "delete_exam": {"subject_id", "include_manual"},
    "move_evening": {"subject_id", "date"},
}


def clarify(question):
    return {"action": "clarify", "question": question}


def checked_adjustment(intent, local, prompt, plan, today, history):
    """Validate both model output and offline edits against the student's request."""
    action = intent["action"]
    fields = EDIT_FIELDS[action]
    unclear = clarify("Which change should I make? Please give me one change at a time.")
    date_question = clarify("Which exact date or dates should I use?")
    subject_question = clarify("Which subject from your Planner do you mean?")
    if re.search(r"\b(?:don't|do not|never|what if|how do i|without)\b", prompt):
        return clarify("I'll leave your calendar as it is. What would you like to check?")
    if local["action"] in EDIT_FIELDS and local["action"] != action:
        return unclear
    args = {k: v for k, v in intent.items() if v is not None and k not in {"action", "answer", "question"}
            and not (k == "include_manual" and v is False)}
    if args.keys() - fields:
        return unclear
    matches = named_subjects(plan, prompt)
    subject = args.get("subject_id")
    known = {item["id"]: item for item in plan["settings"]["subjects"]}
    if subject is not None and subject not in known:
        return subject_question
    if "subject_id" in fields:
        if len(matches) > 1:
            return subject_question
        expected = matches[0]["id"] if matches else local.get("subject_id")
        if expected:
            if subject and subject != expected:
                return subject_question
            subject = args["subject_id"] = expected
        if action in {"delete_exam", "revision", "prioritize"} and (
                not subject or not known[subject]["exam_date"]):
            return subject_question
    if action in {"limit", "day_off", "preferred_start"} and matches and re.search(
            r"\b(?:only|just)\b.{0,20}\b(?:sessions?|study|topics?)\b", prompt):
        return clarify("This changes availability for every subject. Do you want to move a specific session instead?")
    if action == "delete_exam":
        # The model may identify the action, but manual work needs explicit consent.
        if not matches or not re.search(r"\bexams?\b", prompt):
            return clarify("Which exam do you want to delete? Please name it explicitly.")
        if local["action"] == action:
            return local
        if not re.search(r"\bexams?\b.*\b(?:remove|delete|drop)\s+it\b", prompt):
            return clarify("Do you want to remove the exam itself or change the study sessions?")
        if re.search(r"\b(?:sessions?|blocks?)\b", prompt):
            return clarify("Should I delete the exam itself, or just its study sessions?")
        args["include_manual"] = False
    if action == "preferred_start":
        if not START_PREFERENCE.search(prompt) or MOVE_DATE.search(prompt) or SCHEDULE_EDIT.search(prompt):
            return clarify("Is this a one-time move or your usual study start time?")
        if args.get("start") is None:
            return clarify("What usual start time would you like before 9:15 PM?")
        if local.get("start") is not None and local["start"] != args["start"]:
            return unclear
    if action in {"limit", "revision"}:
        minutes = args.get("minutes")
        if minutes is None or not (15 if action == "revision" else 0) <= minutes <= 720:
            return clarify("How many study minutes should I set?")
        if local.get("minutes") is not None and minutes != local["minutes"]:
            return clarify("How many minutes did you mean?")
    if action == "recover" and not re.search(r"\b(?:missed|catch up|behind|overdue|recover|skipped|make up|lost|backlog)\b", prompt):
        return clarify("Do you want me to reschedule missed sessions?")
    if action == "revision" and MOVE_DATE.search(prompt):
        return clarify("I can set a revision goal for the exam. How many minutes in total would you like?")
    if "date" in fields:
        day, days, weekday = args.get("date"), args.get("dates"), args.get("weekday")
        if sum(value is not None for value in (day, days, weekday)) > 1:
            return date_question
        if local.get("weekday") is not None and weekday != local["weekday"]:
            return date_question
        if weekday is not None:
            if not 0 <= weekday <= 6 or not re.search(rf"\b{WEEKDAYS[weekday]}s?\b", prompt):
                return date_question
            if not re.search(rf"\b(?:every|each|weekly|{WEEKDAYS[weekday]}s)\b", prompt):
                return clarify("Do you mean one date or every week?")
        else:
            supplied = set(days or ([day] if day else []))
            if not supplied and action in {"day_off", "limit", "move_evening"}:
                return date_question
            try:
                if any(date.fromisoformat(d).isoformat() != d or
                       abs((date.fromisoformat(d) - today).days) > 365 for d in supplied):
                    return date_question
                source = re.split(r"\b(?:before|until|by)\b", prompt, maxsplit=1)[0] if action == "day_off" else prompt
                mentioned = set(calendar_dates(source, today, history, allow_relative=True))
            except ValueError:
                return date_question
            if not mentioned and (ordinal := single_move_date(source, today)):
                mentioned.add(ordinal)
            if mentioned and mentioned != supplied:
                return date_question
            if action == "day_off" and not mentioned:
                return date_question
            if action == "day_off" and local.get("dates") and set(local["dates"]) != supplied:
                return date_question
            if action == "day_off" and day and day < today.isoformat():
                args = {"dates": [day]}
            if action == "move_evening" and local["action"] != action and (not re.search(r"\bmornings?\b", prompt)
                    or not re.search(r"\bevenings?\b", prompt) or re.search(r"\b(?:one|single|session|topic)\b", prompt)):
                return unclear
            if action == "recover" and day and day > today.isoformat():
                return date_question
            if action == "prioritize" and day and day <= today.isoformat():
                return date_question
            if action in {"limit", "move_evening"} and day < today.isoformat():
                return date_question
            if days:
                args["dates"] = sorted(supplied)
    return {"action": action, **args}


def interpret(message, history, plan, today, minute):
    prompt = message.lower().replace("\u2019", "'").strip()
    try:
        local = interpret_locally(message, plan, today, history)
    except ValueError:
        return clarify("Which date should I use? Please check that it's a valid calendar date.")
    model_name = os.getenv("NUDGE_GEMINI_MODEL")
    if local["action"] in READ_ONLY_ACTIONS or (local.get("question") and not local.get("try_move")):
        return local
    if local["action"] == "move_session":
        words = local["topic"]
        if not words or any(words <= topic_words(task["topic"]) for task in plan["tasks"]):
            return local

    intent = local
    if model_name and (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
        try:
            intent = model_adjustment(message, history, plan, today, minute, model_name)
        except Exception as exc:
            logging.getLogger(__name__).warning("Planner interpreter unavailable (%s)", type(exc).__name__)
    action = intent["action"]
    if action in READ_ONLY_ACTIONS or action == "clarify":
        if action in {"agenda", "availability"} and intent.get("date"):
            try:
                date.fromisoformat(intent["date"])
            except ValueError:
                return clarify("Which date would you like me to check?")
        return intent
    if local["action"] == "move_session" or local.get("try_move"):
        if action != "move_session" or intent is local:
            return local
    if action == "move_session":
        if local["action"] in EDIT_FIELDS:
            return clarify("Did you mean to move just one session?")
        return validated_move(intent, message, plan, today, local)
    return checked_adjustment(intent, local, prompt, plan, today, history)


def model_adjustment(message, history, plan, today, minute, model_name):
    """Read-only language interpretation. Placement and writes stay outside the agent."""
    from langchain.agents import create_agent
    from langchain.agents.structured_output import ToolStrategy
    from langchain_google_genai import ChatGoogleGenerativeAI
    from .language import Adjustment

    def exams() -> list[dict]:
        """Read the Planner's subject IDs and exam dates."""
        return get_exam_schedule(plan)

    def progress() -> dict:
        """Read saved progress for each subject, including work without a scheduled time."""
        return {subject["code"]: {"id": subject["id"], "name": subject["name"],
                                  **get_progress_summary(plan, today, minute, subject)}
                for subject in plan["settings"]["subjects"]}

    def schedule() -> dict:
        """Read upcoming calendar availability and session types."""
        end = (today + timedelta(days=14)).isoformat()
        return {"daily_minutes": plan["settings"]["daily_minutes"], "constraints": plan.get("constraints", {}),
                "sessions": [{key: task[key] for key in ("date", "start", "minutes", "kind", "code", "topic", "completed")}
                             for task in plan["tasks"] if today.isoformat() <= task["date"] < end][:100]}

    agent = create_agent(
        model=ChatGoogleGenerativeAI(model=model_name, api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"),
                                     timeout=20, max_retries=0),
        tools=[exams, progress, schedule], response_format=ToolStrategy(Adjustment),
        system_prompt=f"""You are Nudge's Planning Agent. Today is {today}.
Talk to the student like a friendly study partner. Answer the question directly, use everyday language and contractions,
and keep the reply short. Offer a concrete next step if it fits the question and the student's actual schedule.
Answer questions about saved work, exam dates, and the calendar without proposing changes.
First read the relevant tools. Use progress or exam_status with the matching subject ID if the student names a subject.
Use module_progress for questions about how much of the syllabus is done or covered by the plan.
Use the most recent subject in the conversation for short follow-ups when the reference is clear.
Use agenda or availability for a date-specific question. Omit the date when they mean today.
For other informational questions or general study advice, use answer and put the reply in answer.
Use only tool results for student-specific facts. When the subject or request is unclear, use clarify.
Propose a schedule adjustment only if the student asks for one. Never claim a plan was saved.
Use delete_exam with the matching saved subject ID when the student asks to remove an exam.
Use delete_exam only when the exam itself is the target of the request.
Set include_manual only if they also explicitly ask to remove the associated study sessions.
Never use an earlier, unrelated request to interpret a short confirmation.
Use ISO dates and minutes since midnight. For repeating days off set weekday (Monday 0 through Sunday 6).
Return only fields for one action. If multiple edits are requested ask which to handle first.
preferred_start: start only, for a lasting preference. limit: date and minutes only.
day_off: exactly one of date, dates or weekday. Never repeat a one-day request.
revision: total minutes and subject_id for an exam, no date. prioritize: subject_id and optional study deadline date.
recover: omit date for all missed days, include subject_id only if requested.
delete_exam: subject_id and include_manual only. move_evening: date and optional subject_id only.
Never infer an exam deletion, persistent preference or recurring change from unrelated history.
Use move_session for moving ONE existing session. Read schedule first. Extract only details the student gave.
Source selectors: date, source_start, topic (copy the student's topic words), subject_id, kind, period.
Destination: target_date, start, target_period. Use day_choice next for the following day or another for any later day.
Leave target_date empty for same-day time changes. Never invent a source time or date to resolve duplicate topics.
For "push Decision Trees back to Friday evening", set topic Decision Trees, target_date Friday's ISO date
and target_period evening. Leave source_start, date and start empty. Python chooses the slot.
Do not change a preference, remove an exam, or move multiple sessions for a single-session request.
Use day_off with dates containing every unavailable day when the student gives specific dates.
Include past dates they say they missed and dates they can't study on going forward.
Keep exam dates out of dates when they're given as deadlines. Recover is only for work already missed without a day to keep free.
Use move_evening for moving morning sessions to the evening of one specific date. Include that date and any named subject.
Ask which date when the student hasn't specified one. Use recover for missed work.
Ask a concise clarification when the date is ambiguous or the requested change is unsupported.
Use a subject ID from the exams tool for revision or prioritization.""",
    )
    result = agent.invoke({"messages": [*history, {"role": "user", "content": message}]},
                          config={"recursion_limit": 12})
    return result["structured_response"].model_dump()


def _move_sessions(tasks, moving, settings, constraints, today, minute):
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
        study_day, study_end = ("", 0)
        if task["kind"] == "Revision":
            study_day, study_end = max(
                ((item["date"], item["start"] + item["minutes"]) for item in tasks
                 if item["kind"] == "Study" and item["subject_id"] == task["subject_id"] and
                 item["topic"].casefold() == task["topic"].casefold()), default=("", 0))
            if study_day:
                day = max(day, date.fromisoformat(study_day))
        def find_slot(candidate, minutes):
            after = study_end if candidate.isoformat() == study_day else 0
            return available_study_slot(settings, constraints, tasks, candidate, today, minute, minutes, after)

        remaining = allocate_study(tasks, task, task["minutes"], day, deadline, find_slot)
        if remaining:
            unscheduled.append({key: task[key] for key in ("code", "topic", "kind")} | {"minutes": remaining})
    return tasks, unscheduled


def session_move_slot(task, tasks, settings, constraints, day, today, minute, after):
    subject = next((item for item in settings["subjects"] if item["id"] == task["subject_id"]), None)
    target = day.isoformat()
    if (day < today or not subject or task["minutes"] > STUDY_MINUTES
            or (subject["exam_date"] and target >= subject["exam_date"])):
        return None
    others = [other for other in tasks if other["id"] != task["id"]]
    before = 24 * 60
    for other in others:
        if (other["subject_id"] != task["subject_id"]
                or other["topic"].casefold() != task["topic"].casefold()):
            continue
        if task["kind"] == "Revision" and other["kind"] == "Study":
            if other["date"] > target:
                return None
            if other["date"] == target:
                after = max(after, other["start"] + other["minutes"])
        if task["kind"] == "Study" and other["kind"] == "Revision":
            if other["date"] < target:
                return None
            if other["date"] == target:
                before = min(before, other["start"])
    slot = available_study_slot(settings, constraints, others, day, today, minute, task["minutes"], after)
    if slot and slot[1] == task["minutes"] and slot[0] + slot[1] <= before:
        return slot[0]
    return None


def session_move_proposal(plan, tasks, day, message):
    label = day.strftime("%a, %b %d").replace(" 0", " ")
    return {"settings": plan["settings"], "constraints": plan.get("constraints", {}),
            "tasks": sorted(tasks, key=lambda task: (task["date"], task["start"])),
            "unscheduled": plan["unscheduled"], "scope": f"{label} only", "message": message,
            "focus_date": day.isoformat()}, message


def move_one_session(plan, intent, today, minute):
    def clock(value):
        return f"{value // 60:02d}:{value % 60:02d}"

    def label(day):
        return day.strftime("%a, %b %d").replace(" 0", " ")

    def matches(task):
        if task["completed"] or task["kind"] == "Unavailable":
            return False
        if (task["date"], task["start"]) < (today.isoformat(), minute):
            return False
        for field in ("date", "subject_id", "kind"):
            if intent.get(field) and task[field] != intent[field]:
                return False
        if source is not None and task["start"] != source:
            return False
        if period := intent.get("period"):
            low, high = PERIOD[period]
            if not low <= task["start"] < high:
                return False
        return True

    source = intent["source_start"]
    tasks = timed_tasks(plan["tasks"])
    candidates = [task for task in tasks if matches(task)]
    if not candidates:
        when = f" at {clock(source)}" if source is not None else ""
        if intent["date"]:
            when += f" on {label(date.fromisoformat(intent['date']))}"
        return None, f"I couldn't find an upcoming study session{when}. Which date and time should I check?"
    if intent["topic"]:
        filtered = [t for t in candidates if intent["topic"] <= topic_words(t["topic"])]
        if not filtered:
            return None, f"I couldn't match that topic. I found {candidates[0]['topic']}. Which session did you want to move?"
        candidates = filtered
    if len(candidates) != 1:
        options = ", ".join(f"{label(date.fromisoformat(t['date']))} at {clock(t['start'])} ({t['kind']})"
                            for t in candidates[:4])
        return None, f"Which single date and time did you mean? I found {options}."

    task = candidates[0]
    origin = date.fromisoformat(task["date"])
    source = task["start"]
    day = date.fromisoformat(intent["target_date"]) if intent["target_date"] else origin
    destination = intent["start"]
    if day == origin and source == destination and not intent["other_day"]:
        return None, f"That session is already at {clock(source)} on {label(day)}."
    settings = {**plan["settings"], "preferred_start": None}
    constraints = plan.get("constraints", {})
    exam = next(item["exam_date"] for item in settings["subjects"] if item["id"] == task["subject_id"])
    if intent["other_day"]:
        horizon = 1 if intent["next_day"] else 14
        days = [origin + timedelta(days=n) for n in range(1, horizon + 1)]
    else:
        days = [day]
    unchanged = f"It's still at {clock(source)} on {label(origin)}."
    if len(days) == 1:
        day = days[0]
        if day < today:
            return None, f"{label(day)} has already passed. {unchanged}"
        if exam and day.isoformat() >= exam:
            return None, f"Choose a day before the exam on {label(date.fromisoformat(exam))}. {unchanged}"
        used = sum(t["minutes"] for t in tasks if t["date"] == day.isoformat()
                   and t["kind"] != "Unavailable" and t["id"] != task["id"])
        remaining = max(0, capacity(settings, constraints, day) - used)
        if remaining < task["minutes"]:
            return None, (f"You have {remaining} study minutes left on {label(day)}. "
                          f"This session needs {task['minutes']}. {unchanged}")
    for day in days:
        start = session_move_slot(task, tasks, settings, constraints, day, today, minute,
                                  source if destination is None else destination)
        if start is None and destination is None:
            start = session_move_slot(task, tasks, settings, constraints, day, today, minute, 0)
        if start is not None and (not intent["target_period"] or start < PERIOD[intent["target_period"]][1]):
            break
    else:
        where = "in the next 14 days" if len(days) > 1 else f"on {label(day)}"
        if exam:
            where += f" before the exam on {label(date.fromisoformat(exam))}"
        return None, f"I couldn't fit the full {task['minutes']}-minute session {where}. {unchanged}"
    if day == origin and start == source:
        return None, f"That move would leave the session at {clock(source)} on {label(day)}. Want to try another time?"
    task.update(date=day.isoformat(), start=start)
    message = (f"I can move {task['topic']} from {label(origin)} at {clock(source)} "
               f"to {label(day)} at {clock(start)}.")
    if destination is not None and start != destination:
        if STUDY_WINDOWS[1][1] <= destination < STUDY_WINDOWS[2][0]:
            message += f" {clock(destination)} falls in your protected dinner break, so {clock(start)} is the next slot that fits."
        else:
            message += f" The full session didn't fit at {clock(destination)}, so I found the next available slot."
    proposal, reply = session_move_proposal(plan, tasks, day, message)
    if day != origin:
        proposal["scope"] = f"{label(origin)} to {label(day)}"
    return proposal, reply


def move_morning_to_evening(plan, day, today, minute, subject_id):
    label = day.strftime("%a, %b %d").replace(" 0", " ")
    settings = plan["settings"]
    constraints = plan.get("constraints", {})
    tasks = timed_tasks(plan["tasks"])
    cutoff = minute if day == today else 0
    candidates = sorted(
        (task for task in tasks if task["date"] == day.isoformat() and not task["completed"]
         and task["kind"] != "Unavailable" and cutoff <= task["start"] < 12 * 60
         and (not subject_id or task["subject_id"] == subject_id)),
        key=lambda task: task["start"],
    )
    if day < today or not candidates:
        return None, f"I couldn't find any upcoming morning sessions to move on {label}."

    moved = 0
    for task in candidates:
        start = session_move_slot(task, tasks, settings, constraints, day, today, minute, 17 * 60)
        if start is not None:
            task["start"] = start
            moved += 1

    if not moved:
        return None, f"I couldn't fit a full morning session into the available evening time on {label}. Your sessions are still in place."
    count = f"{moved} morning {'session' if moved == 1 else 'sessions'}"
    message = f"I found evening time for {count} on {label}."
    if left := len(candidates) - moved:
        message += f" {left} {'stays' if left == 1 else 'stay'} in the morning because the full session wouldn't fit."
    return session_move_proposal(plan, tasks, day, message)


def propose_adjustment(plan, intent, today, minute):
    action = intent["action"]
    if action == "clarify":
        return None, intent.get("question") or "Ask me about your study plan, progress, or exams, or tell me what you want to change."
    if action == "answer":
        return None, (intent.get("answer") or "What would you like to know about your plan?")[:1800]
    subject_id = intent.get("subject_id")
    if action == "move_session":
        return move_one_session(plan, intent, today, minute)
    if action == "move_evening":
        if not intent.get("date"):
            return None, "Which single date should I move the morning sessions to the evening on?"
        return move_morning_to_evening(plan, date.fromisoformat(intent["date"]), today, minute, subject_id)
    if action == "delete_exam":
        subject = next((item for item in plan["settings"]["subjects"] if item["id"] == subject_id), None)
        if not subject:
            return None, "Which subject's exam should I remove from your calendar?"
        if not subject["exam_date"]:
            return None, f"There’s no {subject['name']} exam on your calendar."
        proposal = {key: deepcopy(plan.get(key, {})) for key in ("settings", "constraints", "tasks", "unscheduled")}
        remove_exam(proposal, subject_id, intent.get("include_manual", False))
        count = len(plan["tasks"]) - len(proposal["tasks"])
        message = f"I can remove the {subject['name']} exam"
        if count:
            message += f" and {count} unfinished {'session' if count == 1 else 'sessions'}"
        message += ". Select Apply changes to save."
        return {**proposal, "scope": "Exam removal", "message": message, "focus_date": subject["exam_date"]}, message
    if action in {"progress", "module_progress", "exam_status"}:
        subject = next((item for item in plan["settings"]["subjects"] if item["id"] == subject_id), None)
        if subject_id and subject is None:
            return None, "Which Planner subject would you like me to check?"
        if action == "progress":
            return None, progress_answer(plan, subject, today, minute)
        if action == "module_progress":
            return None, module_progress_answer(plan, subject, today, minute)
        return None, exam_answer(plan, subject, today)
    if action == "agenda":
        day = date.fromisoformat(intent["date"]) if intent.get("date") else today
        return None, study_agenda(plan, day, today, minute)
    if action == "availability":
        day = date.fromisoformat(intent["date"]) if intent.get("date") else today
        limit = capacity(plan["settings"], plan.get("constraints", {}), day)
        booked = sum(task["minutes"] for task in plan["tasks"]
                     if task["date"] == day.isoformat() and task["kind"] != "Unavailable")
        label = day.strftime("%A, %B %d").replace(" 0", " ")
        return None, f"{label}: {booked} study minutes scheduled against a {limit}-minute study limit."
    settings = deepcopy(plan["settings"])
    constraints = deepcopy(plan.get("constraints", {}))
    tasks = timed_tasks(plan["tasks"])
    pending = [task for task in tasks if not task["completed"] and task["kind"] != "Unavailable"]
    future = [task for task in pending if task["date"] >= today.isoformat()]
    scope = "Temporary adjustment"
    day = date.fromisoformat(intent["date"]) if intent.get("date") else today
    specified_days = {date.fromisoformat(value) for value in (intent.get("dates") or [])} if action == "day_off" else set()
    if any(abs((blocked - today).days) > 365 for blocked in specified_days):
        raise ValueError("Choose dates within one year of today.")
    if not specified_days and action in ("limit", "day_off") and not today <= day <= today + timedelta(days=365):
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
        subject_name = next(item["name"] for item in settings["subjects"] if item["id"] == subject_id)
        message = (f"This plan targets {intent['minutes']} minutes of {subject_name} revision before the exam."
                   if action == "revision" else f"This plan gives {subject_name} first choice of study time.")
        if action == "prioritize" and intent.get("date"):
            count = sum(task["subject_id"] == intent["subject_id"] and not task["completed"] and
                        task["kind"] == "Study" and task["date"] >= intent["date"] for task in scheduled)
            if count:
                message += f" {count} study sessions still fall on or after {intent['date']}."
    else:
        if action == "preferred_start":
            start = intent.get("start")
            if type(start) is not int or not 0 <= start <= LATEST_STUDY_START:
                raise ValueError("Automatic study ends at 9:30 PM to protect your sleep. Choose a preferred start of 9:15 PM or earlier.")
            settings["preferred_start"] = start
            scope = "Study preference"
            moving = [task for task in future if task["start"] < start]
            message = f"This would set your usual study start to {start // 60:02d}:{start % 60:02d}."
        elif action == "recover":
            moving = [task for task in pending if
                      (task["date"] < today.isoformat() or (task["date"] == today.isoformat() and
                       task["start"] + task["minutes"] <= minute)) and
                      (not subject_id or task["subject_id"] == subject_id) and
                      (not intent.get("date") or task["date"] == day.isoformat())]
            message = "I looked for time to catch up before your exams."
        else:
            weekday = intent.get("weekday") if action == "day_off" and not specified_days else None
            limit = 0 if action == "day_off" else intent.get("minutes")
            if type(limit) is not int or not 0 <= limit <= 720:
                raise ValueError("Enter a daily limit between 0 and 720 minutes.")
            if specified_days:
                limits = constraints.get("daily_limits", {}).copy()
                limits.update({blocked.isoformat(): 0 for blocked in specified_days if blocked >= today})
                if limits:
                    constraints["daily_limits"] = limits
                labels = " and ".join(blocked.strftime("%b %d").replace(" 0", " ")
                                      for blocked in sorted(specified_days))
                message = f"I've put together a proposal to move unfinished study off {labels}. Apply it to update your calendar."
            elif weekday is not None:
                if type(weekday) is not int or not 0 <= weekday <= 6:
                    raise ValueError("Choose a valid weekday.")
                constraints["free_weekdays"] = sorted({*constraints.get("free_weekdays", []), weekday})
                scope = "Recurring constraint"
                message = f"Keep every {WEEKDAYS[weekday].title()} free."
            else:
                constraints.setdefault("daily_limits", {})[day.isoformat()] = limit
                label = day.strftime("%a, %b %d")
                message = (f"The proposal keeps {label} free." if limit == 0 else
                           f"The proposal limits {label} to {limit} study minutes.")
            moving = []
            loads = {}
            for task in sorted(tasks, key=lambda item: (not item["completed"], item["start"])):
                key = task["date"]
                task_day = date.fromisoformat(key)
                affected = (task_day in specified_days if specified_days else
                            task_day >= today and (task_day == day if weekday is None else task_day.weekday() == weekday))
                if not affected or task["kind"] == "Unavailable":
                    continue
                total = loads.get(key, 0) + task["minutes"]
                if not task["completed"] and (task_day in specified_days or total > capacity(settings, constraints, task_day)):
                    moving.append(task)
                else:
                    loads[key] = total
        topics = {(task["subject_id"], task["topic"].casefold()) for task in moving if task["kind"] == "Study"}
        moved_ids = {task["id"] for task in moving}
        moving.extend(task for task in future if task["kind"] == "Revision" and task["id"] not in moved_ids
                      and (task["subject_id"], task["topic"].casefold()) in topics)
        scheduled, unscheduled = _move_sessions(tasks, moving, settings, constraints, today, minute)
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
        message += f" {edits} calendar change{'s' if edits != 1 else ''}."
    if unscheduled:
        message += (" One item still needs study time." if len(unscheduled) == 1
                    else f" {len(unscheduled)} items still need study time.")
    if not edits and settings == plan["settings"] and constraints == plan.get("constraints", {}) and unscheduled == plan["unscheduled"]:
        if specified_days:
            return None, f"There are no unfinished sessions left to move from {labels}."
        return None, "There are no matching sessions to adjust."
    focus_date = day.isoformat() if action in ("day_off", "limit") else None
    if specified_days:
        focus_date = min((blocked for blocked in specified_days if blocked >= today), default=min(specified_days)).isoformat()
    return {"settings": settings, "constraints": constraints, "tasks": scheduled, "unscheduled": unscheduled,
            "scope": scope, "message": message, "focus_date": focus_date}, message
