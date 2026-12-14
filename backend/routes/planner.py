import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from planner import DEFAULT_SETTINGS, build_schedule, validate_settings
from routes.auth import _get_user_from_bearer, _require_supabase, _value


planner_bp = Blueprint("planner", __name__)


class PlanConflict(Exception):
    pass


def _connect():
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


def _mutate(user_id, version, update):
    with closing(_connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        plan = _read(connection, user_id)
        if type(version) is not int or version != plan["version"]:
            raise PlanConflict
        update(plan)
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
    return jsonify({**plan, "initial": email[:1].upper()})


@planner_bp.route("", methods=["GET", "PUT"])
@planner_bp.post("/replan")
@planner_bp.patch("/tasks/<task_id>")
def study_plan(task_id=None):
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
        if request.method == "GET":
            with closing(_connect()) as connection:
                return _plan_response(user, _read(connection, user_id))

        data = request.get_json(silent=True)
        if not isinstance(data, dict) or type(data.get("version")) is not int:
            return _error("Send a valid plan version.", 400)
        if task_id is not None:
            if type(data.get("completed")) is not bool:
                return _error("Send a valid completion status.", 400)

            def update(plan):
                for task in plan["tasks"]:
                    if task["id"] == task_id:
                        task["completed"] = data["completed"]
                        return
                raise LookupError
        else:
            today = _today(data)

            def update(plan):
                if request.method == "PUT":
                    plan["settings"] = validate_settings(data.get("settings"), today)
                plan["tasks"], plan["unscheduled"] = build_schedule(
                    plan["settings"], plan["tasks"], today
                )

        return _plan_response(user, _mutate(user_id, data["version"], update))
    except PlanConflict:
        return _error("The plan changed in another tab. Reload it and try again.", 409)
    except LookupError:
        return _error("This study block is no longer in the plan.", 404)
    except ValueError as exc:
        return _error(str(exc), 400)
    except (OSError, sqlite3.Error):
        current_app.logger.exception("Planner storage unavailable")
        return _error("Your study plan is temporarily unavailable.", 503)
