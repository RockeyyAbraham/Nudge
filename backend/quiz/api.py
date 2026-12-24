import hashlib
import json
import os

import httpx
from flask import Blueprint, request, jsonify, current_app
from psycopg.types.json import Jsonb

from db import connect
from routes.auth import _get_user_from_bearer, _value
from . import service
from .generation import QuizError

quiz_bp = Blueprint("quiz", __name__)


def dispatch(db, uid, data, aid, qid, action):
    path = request.path.removeprefix("/api/quiz/")
    if path == "capabilities":
        codes = (
            service.enrolled(db, uid)
            if os.getenv("GEMINI_API_KEY") and os.getenv("NUDGE_GEMINI_MODEL")
            else {}
        )
        return dict(
            version=1,
            modules=codes,
            features=["history", "resume", "bank", "retry", "saved_practice", "hints"],
            configurations=[
                dict(subject_id=c, mode=m, count=n, difficulty=d)
                for c in codes
                for m in service.MODES
                for n in service.COUNTS
                for d in service.LEVELS
            ],
        )
    if path == "saved":
        return service.saved_view(db, uid)
    if path.startswith("saved/"):
        return service.bookmark(db, uid, qid, request.method == "PUT")
    if path == "attempts":
        if request.method == "POST":
            return service.view(db, uid, service.create(db, uid, data))
        rows = db.execute(
            """SELECT id,started_at,state->>'subject',state->>'mode',state->>'status'
            FROM quizzes WHERE user_id=%s ORDER BY started_at DESC""",
            (uid,),
        )
        return dict(
            attempts=[
                dict(
                    id=str(i),
                    started_at=t.isoformat(),
                    subject=s,
                    mode=m,
                    status=status,
                )
                for i, t, s, m, status in rows
            ]
        )
    if qid:
        return service.edit(db, uid, aid, "hint", dict(question_id=qid))
    if action:
        if action not in ("answer", "flag", "check", "submit"):
            raise QuizError("Unknown quiz action.", 404)
        return service.edit(db, uid, aid, action, data)
    return service.view(db, uid, service.load(db, uid, aid))


@quiz_bp.get("/capabilities")
@quiz_bp.route("/attempts", methods=["GET", "POST"])
@quiz_bp.get("/attempts/<aid>")
@quiz_bp.post("/attempts/<aid>/<action>")
@quiz_bp.get("/attempts/<aid>/hints/<qid>")
@quiz_bp.get("/saved")
@quiz_bp.route("/saved/<qid>", methods=["PUT", "DELETE"])
def quiz(aid=None, qid=None, action=None):
    if not request.headers.get("Authorization", "").startswith("Bearer "):
        return jsonify(message="Sign in to use quizzes."), 401
    try:
        user, error = _get_user_from_bearer(request)
        if error:
            return error
        uid = _value(user, "id")
        if not uid:
            raise QuizError("Please sign in again.", 401)
        write = request.method in ("POST", "PUT", "DELETE")
        data = request.get_json(silent=True) if write else {}
        key = request.headers.get("Idempotency-Key", "")
        if write and (not isinstance(data, dict) or not 1 <= len(key) <= 128):
            raise QuizError("Invalid quiz request.")
        with connect() as db:
            if write or qid:
                db.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (str(uid),)
                )
            if write:
                digest = hashlib.sha256(
                    json.dumps(
                        [request.method, request.path, data], sort_keys=True
                    ).encode()
                ).hexdigest()
                old = db.execute(
                    "SELECT fingerprint,response FROM quiz_requests WHERE user_id=%s AND key=%s",
                    (uid, key),
                ).fetchone()
                if old:
                    if old[0] != digest:
                        raise QuizError("Request changed. Refresh your attempt.", 409)
                    return jsonify(old[1])
            result = dispatch(db, uid, data, aid, qid, action)
            if write:
                db.execute(
                    "INSERT INTO quiz_requests VALUES (%s,%s,%s,%s)",
                    (uid, key, digest, Jsonb(result)),
                )
            return jsonify(result)
    except QuizError as exc:
        return jsonify(message=str(exc)), exc.status
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            return (
                jsonify(
                    message="The question service has reached its limit. Try again in a few minutes."
                ),
                429,
            )
        return (
            jsonify(message="I couldn't reach the question service. Please retry."),
            503,
        )
    except Exception as exc:
        if getattr(exc, "status", None) in (400, 401, 403):
            return jsonify(message="Please sign in again."), 401
        current_app.logger.warning("Quiz unavailable: %s", type(exc).__name__)
        return (
            jsonify(message="I couldn't load your quiz right now. Please try again."),
            503,
        )


@quiz_bp.after_request
def no_cache(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response
