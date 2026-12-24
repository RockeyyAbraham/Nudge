import json
import sqlite3

from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
from db import PlannerConnection
from flask import Blueprint, current_app, jsonify, request

from .agent import READ_ONLY_ACTIONS, interpret, propose_adjustment
from .scheduler import (DEFAULT_SETTINGS, build_schedule, calendar_task, remove_exam, timed_tasks,
                     validate_placement, validate_settings)
from routes.auth import _get_user_from_bearer, _require_supabase, _value
from .syllabus import syllabus_summary


planner_bp = Blueprint("planner", __name__)
ELECTIVE_SLOTS = {
    4: {"PE-1"},
    5: {"PE-2"},
    6: {"PE-3", "OE/ILE-1"},
    7: {"PE-4", "PE-5", "OE/ILE-2", "UE"},
    8: {"PE-6", "OE/ILE-3"},
}


class PlanConflict(Exception):
    pass


def _lock(connection, user_id):
    if isinstance(connection, PlannerConnection):
        connection.lock(user_id)
    else:
        connection.execute("BEGIN IMMEDIATE")


def _connect():
    if current_app.config["PLANNER_DATABASE"] == "postgres":
        return PlannerConnection()
    database = Path(current_app.config["PLANNER_DATABASE"])
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database)
    try:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS study_plans (
                user_id TEXT PRIMARY KEY,
                document TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS planner_proposals (
                user_id TEXT PRIMARY KEY,
                token TEXT NOT NULL,
                version INTEGER NOT NULL,
                document TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS profile_electives (
                user_id TEXT NOT NULL,
                semester INTEGER NOT NULL,
                selections TEXT NOT NULL,
                PRIMARY KEY (user_id, semester)
            )
        """)
    except sqlite3.Error:
        connection.close()
        raise
    return connection


def _read(connection, user_id):
    row = connection.execute(
        "SELECT document FROM study_plans WHERE user_id = ?", (user_id,)
    ).fetchone()
    if row:
        return json.loads(row[0])
    return {"version": 0, "settings": DEFAULT_SETTINGS, "tasks": [], "unscheduled": []}


def _snapshot(plan):
    return {key: value for key, value in plan.items() if key not in ("version", "_undo")}


def _mutate(user_id, version, update, undo=False):
    with closing(_connect()) as connection, connection:
        _lock(connection, user_id)
        plan = _read(connection, user_id)
        if type(version) is not int or version != plan["version"]:
            raise PlanConflict
        before = json.loads(json.dumps(_snapshot(plan)))
        update(plan, connection)
        if undo:
            plan.pop("_undo", None)
        else:
            plan["_undo"] = before
        plan["version"] += 1
        connection.execute("""
            INSERT INTO study_plans (user_id, document) VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET document = excluded.document
        """, (user_id, json.dumps(plan, ensure_ascii=False)))
        return plan


def _error(message, status):
    return jsonify({"message": message}), status


def _today(data):
    utc_today = datetime.now(timezone.utc).date()
    day = data.get("today")
    if day is None:
        return utc_today
    try:
        today = date.fromisoformat(day)
    except (TypeError, ValueError):
        raise ValueError("Enter a valid local date.") from None
    if abs((today - utc_today).days) > 1:
        raise ValueError("Check the date on your device and try again.")
    return today


def _plan_response(user, plan):
    email = _value(user, "email") or ""
    return jsonify({**_snapshot(plan), "tasks": timed_tasks(plan["tasks"]), "version": plan["version"],
                    "can_undo": "_undo" in plan, "initial": email[:1].upper()})


def _profile_electives(user_id, semester):
    slots = ELECTIVE_SLOTS.get(semester, set())
    if not 1 <= semester <= 8:
        raise ValueError("Choose a valid semester.")
    with closing(_connect()) as connection, connection:
        if request.method == "GET":
            row = connection.execute(
                "SELECT selections FROM profile_electives WHERE user_id = ? AND semester = ?",
                (user_id, semester),
            ).fetchone()
            return jsonify({"electives": json.loads(row[0]) if row else {}})

        data = request.get_json(silent=True)
        picks = data.get("electives") if isinstance(data, dict) else None
        if not isinstance(picks, dict) or not picks.keys() <= slots:
            raise ValueError("Choose elective slots from this semester.")
        selections = {}
        courses = set()
        for slot, pick in picks.items():
            if not isinstance(pick, dict):
                raise ValueError("Enter a course code or name for each elective.")
            code, name = pick.get("code", ""), pick.get("name", "")
            if not isinstance(code, str) or not isinstance(name, str):
                raise ValueError("Enter a course code or name for each elective.")
            code, name = code.strip().upper(), name.strip()
            if len(code) > 12 or len(name) > 80 or not (code or name):
                raise ValueError("Enter an elective code of up to 12 characters or a name of up to 80 characters.")
            identity = (code or name).casefold()
            if identity in courses:
                raise ValueError("Choose a different course for each elective slot.")
            courses.add(identity)
            selections[slot] = {"code": code, "name": name}
        connection.execute("""
            INSERT INTO profile_electives (user_id, semester, selections) VALUES (?, ?, ?)
            ON CONFLICT(user_id, semester) DO UPDATE SET selections = excluded.selections
        """, (user_id, semester, json.dumps(selections, ensure_ascii=False)))
    return jsonify({"electives": selections})


@planner_bp.route("", methods=["GET", "PUT"])
@planner_bp.route("/electives/<int:semester>", methods=["GET", "PUT"])
@planner_bp.get("/syllabus/<course_code>")
@planner_bp.post("/replan")
@planner_bp.patch("/tasks/<task_id>")
@planner_bp.delete("/tasks/<task_id>")
@planner_bp.delete("/exams/<subject_id>")
@planner_bp.post("/tasks")
@planner_bp.post("/undo")
@planner_bp.post("/proposal")
@planner_bp.post("/proposal/accept")
@planner_bp.post("/proposal/reject")
def study_plan(task_id=None, semester=None, course_code=None, subject_id=None):
    if not request.headers.get("Authorization", "").startswith("Bearer "):
        return _error("Sign in to use your study planner.", 401)
    if config_error := _require_supabase():
        return config_error
    try:
        user, error = _get_user_from_bearer(request)
    except Exception as exc:
        if getattr(exc, "status", None) in (400, 401, 403):
            return _error("Your session has expired. Sign in to continue.", 401)
        current_app.logger.warning("Planner authentication unavailable: %s", type(exc).__name__)
        return _error("Sign-in verification is temporarily unavailable.", 503)
    if error:
        return error
    user_id = _value(user, "id")
    if not user_id:
        return _error("Sign in to use your study planner.", 401)
    try:
        if course_code is not None:
            return jsonify(syllabus_summary(course_code, include_topics=request.args.get("include") == "topics"))
        if semester is not None:
            return _profile_electives(user_id, semester)
        if request.method == "GET":
            with closing(_connect()) as connection:
                return _plan_response(user, _read(connection, user_id))

        data = request.get_json(silent=True)
        if not isinstance(data, dict) or type(data.get("version")) is not int:
            return _error("Send a valid plan version.", 400)
        today = _today(data)
        minute = data.get("minute", 0)
        if type(minute) is not int or not 0 <= minute < 1440:
            raise ValueError("Enter a valid local time.")
        action = request.url_rule.rule.removeprefix("/api/planner")

        if action == "/proposal":
            message = data.get("message")
            if not isinstance(message, str) or not 1 <= len(message.strip()) <= 1200:
                raise ValueError("Enter a planning request of up to 1,200 characters.")
            history = data.get("history", [])
            if not isinstance(history, list):
                raise ValueError("Enter valid conversation history.")
            history = [{"role": item["role"], "content": item["content"][:1200]} for item in history[-12:]
                       if isinstance(item, dict) and item.get("role") in ("user", "assistant")
                       and isinstance(item.get("content"), str)]
            with closing(_connect()) as connection:
                plan = _read(connection, user_id)
            if plan["version"] != data["version"]:
                raise PlanConflict
            plan["tasks"] = timed_tasks(plan["tasks"])
            intent = interpret(message, history, plan, today, minute)
            proposal, reply = propose_adjustment(plan, intent, today, minute)
            with closing(_connect()) as connection, connection:
                _lock(connection, user_id)
                if _read(connection, user_id)["version"] != data["version"]:
                    raise PlanConflict
                if intent["action"] in READ_ONLY_ACTIONS or (intent["action"] == "delete_exam" and not proposal):
                    return jsonify({"message": reply, "proposal": None, "preserve_proposal": True})
                connection.execute("DELETE FROM planner_proposals WHERE user_id = ?", (user_id,))
                if not proposal:
                    return jsonify({"message": reply, "proposal": None})
                token = str(uuid4())
                connection.execute("INSERT INTO planner_proposals VALUES (?, ?, ?, ?)",
                                   (user_id, token, data["version"], json.dumps(proposal)))
            return jsonify({"message": reply, "proposal": {**proposal, "token": token}})

        if action == "/proposal/reject":
            with closing(_connect()) as connection, connection:
                connection.execute("DELETE FROM planner_proposals WHERE user_id = ? AND token = ?",
                                   (user_id, data.get("token") if isinstance(data.get("token"), str) else ""))
            return jsonify({"message": "Proposal discarded."})

        if action == "/proposal/accept":
            def update(plan, connection):
                token = data.get("token")
                if not isinstance(token, str):
                    raise LookupError
                row = connection.execute(
                    "SELECT document FROM planner_proposals WHERE user_id = ? AND token = ? AND version = ?",
                    (user_id, token, plan["version"]),
                ).fetchone()
                if not row:
                    raise PlanConflict
                proposal = json.loads(row[0])
                plan.update({key: proposal[key] for key in ("settings", "constraints", "tasks", "unscheduled")})
                connection.execute("DELETE FROM planner_proposals WHERE user_id = ?", (user_id,))
        elif action == "/undo":
            def update(plan, _connection):
                previous = plan.get("_undo")
                if previous is None:
                    raise ValueError("There is no change to undo.")
                for key in _snapshot(plan):
                    del plan[key]
                plan.update(previous)
        elif subject_id is not None:
            def update(plan, _connection):
                remove_exam(plan, subject_id)
        elif task_id is not None or action == "/tasks":
            def update(plan, _connection):
                tasks = timed_tasks(plan["tasks"])
                original = next((task for task in tasks if task["id"] == task_id), None)
                if task_id and not original:
                    raise LookupError
                if request.method == "DELETE":
                    tasks.remove(original)
                elif "task" in data:
                    task = calendar_task(data["task"], plan["settings"], original)
                    others = [item for item in tasks if item is not original]
                    validate_placement(task, others, plan["settings"], plan.get("constraints", {}))
                    tasks = [*others, task]
                elif original and type(data.get("completed")) is bool and original["kind"] != "Unavailable":
                    original["completed"] = data["completed"]
                else:
                    raise ValueError("Send valid session details or completion status.")
                plan["tasks"] = sorted(tasks, key=lambda task: (task["date"], task["start"]))
        else:
            def update(plan, _connection):
                if request.method == "PUT":
                    plan["settings"] = validate_settings(data.get("settings"), today)
                    constraints = plan.get("constraints", {})
                    limits = data.get("remove_limits", [])
                    weekdays = data.get("remove_weekdays", [])
                    if (not isinstance(limits, list) or any(not isinstance(day, str) for day in limits)
                            or not isinstance(weekdays, list) or any(type(day) is not int for day in weekdays)):
                        raise ValueError("Enter valid constraints to remove.")
                    if "daily_limits" in constraints:
                        constraints["daily_limits"] = {day: limit for day, limit in constraints["daily_limits"].items()
                                                       if day not in limits}
                    if "free_weekdays" in constraints:
                        constraints["free_weekdays"] = [day for day in constraints["free_weekdays"] if day not in weekdays]
                    valid = {subject["id"] for subject in plan["settings"]["subjects"]}
                    plan["tasks"] = [task for task in plan["tasks"] if task["completed"] or
                                     task["kind"] == "Unavailable" or task["subject_id"] in valid]
                plan["tasks"], plan["unscheduled"] = build_schedule(
                    plan["settings"], plan["tasks"], today, plan.get("constraints"), minute
                )

        return _plan_response(user, _mutate(user_id, data["version"], update, undo=action == "/undo"))
    except PlanConflict:
        return _error("The plan changed in another tab. Reload it and try again.", 409)
    except LookupError:
        message = "This exam is no longer on the calendar." if subject_id is not None else "This study block is no longer in the plan."
        return _error(message, 404)
    except ValueError as exc:
        return _error(str(exc), 400)
    except (OSError, sqlite3.Error, psycopg.Error):
        current_app.logger.exception("Planner storage unavailable")
        return _error("Your study plan is temporarily unavailable.", 503)
