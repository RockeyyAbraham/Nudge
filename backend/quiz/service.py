"""Server-only quiz state and scoped student-facing views."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from learning import MODEL
from .generation import QuizError, generate

COUNTS = (5, 10, 20, 30)
LEVELS = ("mixed", "easy", "medium", "hard")
MODES = ("practice", "mock")


def enrolled(db, uid):
    row = db.execute(
        """SELECT e.selections::jsonb FROM public.profiles p
        LEFT JOIN profile_electives e ON p.id=e.user_id AND e.semester=5
        WHERE p.id=%s AND p.semester::text='5'""",
        (uid,),
    ).fetchone()
    if not row:
        return {}
    codes = ["PCCST503"]
    if (row[0] or {}).get("PE-2", {}).get("code") == "PECST522":
        codes.append("PECST522")
    return dict(
        db.execute(
            """SELECT code,array_agg(DISTINCT module) FROM notes JOIN pages USING(object_key)
        WHERE scheme=2024 AND code=ANY(%s) AND model=%s AND embedding IS NOT NULL GROUP BY code""",
            (codes, MODEL),
        )
    )


def load(db, uid, aid):
    row = db.execute(
        """SELECT state, greatest(0,extract(epoch from
        (coalesce(submitted_at,clock_timestamp())-started_at))::int)
        FROM quizzes WHERE user_id=%s AND id::text=%s""",
        (uid, aid),
    ).fetchone()
    if not row:
        raise QuizError("I couldn't find that attempt.", 404)
    state, elapsed = row
    state["elapsed_seconds"] = elapsed
    return state


def find(state, qid):
    for q in state["questions"]:
        if q["id"] == qid:
            return q
    raise QuizError("That question isn't in this quiz.", 404)


def public_question(q, saved, reveal):
    out = {
        k: q[k]
        for k in (
            "id",
            "module",
            "topic_id",
            "topic",
            "prompt",
            "options",
            "answer_id",
            "flagged",
        )
    }
    out["saved"] = saved
    if reveal:
        out["feedback"] = dict(correct_id=q["correct_id"], explanation=q["explanation"])
    return out


def view(db, uid, state):
    saved = {
        str(r[0])
        for r in db.execute(
            "SELECT question_id FROM saved_questions WHERE user_id=%s", (uid,)
        )
    }
    return dict(
        state,
        questions=[
            public_question(
                q,
                q["id"] in saved,
                state["status"] == "submitted"
                or (state["mode"] == "practice" and q["checked"]),
            )
            for q in state["questions"]
        ],
    )


def bank(db, uid):
    return db.execute(
        """SELECT state,question_id::text FROM saved_questions
        JOIN quizzes ON quizzes.user_id=saved_questions.user_id AND quizzes.id=quiz_id
        WHERE saved_questions.user_id=%s ORDER BY saved_at DESC""",
        (uid,),
    ).fetchall()


def saved_view(db, uid):
    questions = []
    for state, qid in bank(db, uid):
        q = find(state, qid)
        done = state["status"] == "submitted"
        questions.append(
            dict(
                public_question(q, True, done or q["checked"]),
                subject_id=state["subject_id"],
                subject=state["subject"],
                can_practise=done,
            )
        )
    return {"questions": questions}


def bookmark(db, uid, qid, save):
    if save:
        row = db.execute(
            """SELECT id FROM quizzes WHERE user_id=%s AND
            state->'questions' @> %s ORDER BY started_at LIMIT 1""",
            (uid, Jsonb([{"id": qid}])),
        ).fetchone()
        if not row:
            raise QuizError("Question unavailable.", 404)
        db.execute(
            "INSERT INTO saved_questions(user_id,question_id,quiz_id) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
            (uid, qid, row[0]),
        )
    else:
        db.execute(
            "DELETE FROM saved_questions WHERE user_id=%s AND question_id::text=%s",
            (uid, qid),
        )
    return {"saved": save}


def create(db, uid, data):
    questions = None
    if "saved_ids" in data:
        ids = data["saved_ids"]
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 30
            or not all(isinstance(i, str) for i in ids)
        ):
            raise QuizError("Choose up to 30 saved questions.")
        pairs = [
            (s, find(s, i))
            for s, i in bank(db, uid)
            if i in ids and s["status"] == "submitted"
        ]
        if len(pairs) != len(ids):
            raise QuizError(
                "Finish the original quiz before practising these questions."
            )
        subjects = {s["subject_id"]: s["subject"] for s, q in pairs}
        code, title = (
            next(iter(subjects.items()))
            if len(subjects) == 1
            else ("revision", "Saved questions")
        )
        questions = [q for s, q in pairs]
        mode, level = "practice", "mixed"
    elif "retry_id" in data:
        old = load(db, uid, data["retry_id"])
        if old["status"] != "submitted":
            raise QuizError("Finish the quiz before retrying.")
        code, title, mode, level = (
            old[k] for k in ("subject_id", "subject", "mode", "difficulty")
        )
        if mode == "mock":
            if code not in enrolled(db, uid):
                raise QuizError("This subject is no longer available.")
            topics = list(dict.fromkeys(q["topic_id"] for q in old["questions"]))
            title, questions = generate(db, code, topics, len(old["questions"]), level)
        else:
            questions = old["questions"]
    else:
        available = enrolled(db, uid)
        code, mode, level, count = (
            data.get(k) for k in ("subject_id", "mode", "difficulty", "count")
        )
        if (
            mode not in MODES
            or level not in LEVELS
            or type(count) != int
            or count not in COUNTS
            or not isinstance(code, str)
            or code not in available
        ):
            raise QuizError("Choose an available subject and quiz configuration.")
        title, questions = generate(
            db, code, data.get("topic_ids"), count, level, available[code]
        )
    for q in questions:
        # Preserve the original course even in a mixed revision attempt.
        q.setdefault("subject_id", code)
        q.update(answer_id=None, flagged=False, checked=False, hint_used=False)
    state = dict(
        id=str(uuid4()),
        version=1,
        subject_id=code,
        subject=title,
        mode=mode,
        difficulty=level,
        status="active",
        elapsed_seconds=0,
        questions=questions,
    )
    db.execute(
        "INSERT INTO quizzes(user_id,id,state) VALUES (%s,%s,%s)",
        (uid, state["id"], Jsonb(state)),
    )
    return state


def score(questions):
    counts = dict(correct=0, incorrect=0, unanswered=0)
    topics = {}
    for q in questions:
        outcome = (
            "unanswered"
            if q["answer_id"] is None
            else ("correct" if q["answer_id"] == q["correct_id"] else "incorrect")
        )
        q["outcome"] = outcome
        counts[outcome] += 1
        t = topics.setdefault(
            q["topic_id"], dict(topic_id=q["topic_id"], correct=0, total=0)
        )
        t["total"] += 1
        t["correct"] += int(outcome == "correct")
    return dict(
        counts,
        score_percent=round(100 * counts["correct"] / len(questions), 1),
        topics=list(topics.values()),
    )


def edit(db, uid, aid, action, data):
    a = load(db, uid, aid)
    if a["status"] != "active" or (
        action != "hint"
        and (type(data.get("version")) != int or a["version"] != data["version"])
    ):
        raise QuizError("This attempt changed. Reopen it from Previous attempts.", 409)
    if action == "submit":
        a.update(status="submitted", result=score(a["questions"]))
        with db.cursor() as cur:
            cur.executemany(
                """INSERT INTO quiz_attempts
                (user_id,quiz_id,question_id,topic_id,outcome,difficulty,mode,hint_used)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                [
                    (
                        uid,
                        aid,
                        q["id"],
                        q["topic_id"],
                        q["outcome"],
                        q["difficulty"],
                        a["mode"],
                        q["hint_used"],
                    )
                    for q in a["questions"]
                ],
            )
    else:
        q = find(a, data.get("question_id"))
        if action == "flag" and type(data.get("flagged")) == bool:
            q["flagged"] = data["flagged"]
        elif (
            action == "answer"
            and not q["checked"]
            and data.get("answer_id") in [o["id"] for o in q["options"]]
        ):
            q["answer_id"] = data["answer_id"]
        elif (
            action == "check"
            and a["mode"] == "practice"
            and q["answer_id"] is not None
            and not q["checked"]
        ):
            q["checked"] = True
        elif action == "hint" and a["mode"] == "practice" and not q["checked"]:
            q["hint_used"] = True
        else:
            raise QuizError("That action isn't available for this question.")
    if action != "hint":
        a["version"] += 1
    db.execute(
        """UPDATE quizzes SET state=%s,
        submitted_at=CASE WHEN %s THEN clock_timestamp() ELSE NULL END WHERE user_id=%s AND id=%s""",
        (Jsonb(a), action == "submit", uid, aid),
    )
    return {"hint": q["hint"]} if action == "hint" else view(db, uid, a)
