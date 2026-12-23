import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from nudge import app


class PlannerApiTests(unittest.TestCase):
    def setUp(self):
        database = TemporaryDirectory()
        self.addCleanup(database.cleanup)
        self.addCleanup(app.config.update, dict(app.config))
        app.config["PLANNER_DATABASE"] = Path(database.name) / "planner.sqlite3"
        self.client = app.test_client()
        configured = patch("planner.api._require_supabase", return_value=None)
        configured.start()
        self.addCleanup(configured.stop)
        authenticate = patch("planner.api._get_user_from_bearer", side_effect=self.get_user)
        authenticate.start()
        self.addCleanup(authenticate.stop)

    @staticmethod
    def get_user(request):
        user_id = request.headers["Authorization"].removeprefix("Bearer ")
        return {"id": user_id, "email": f"{user_id}@example.test"}, None

    def call(self, method, path="", user="alice", **data):
        return self.client.open(
            f"/api/planner{path}", method=method,
            headers={"Authorization": f"Bearer {user}"}, json=data,
        )

    @patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": "test", "GEMINI_API_KEY": "test"})
    @patch("planner.api._today", return_value=date(2026, 12, 23))
    def test_structured_limit_requires_acceptance_and_survives_reload(self, _today):
        from planner.language import Adjustment
        plan = self.call("PUT", version=0, settings={
            "daily_minutes": 120, "revision_percent": 0,
            "subjects": [{"name": "Machine Learning", "code": "ML", "exam_date": "2026-12-28",
                          "topics": ["Trees", "Regression", "Classification", "Clustering"]}],
        }).json
        data = {"version": plan["version"], "message": "Give Thursday a lighter load, 45 minutes tops"}
        with patch("planner.agent.model_adjustment", return_value=Adjustment(
                action="limit", date="2026-12-24", minutes=45).model_dump()) as model:
            draft = self.call("POST", "/proposal", **data).json["proposal"]
            model.assert_called_once()
        self.assertEqual(self.call("GET").json, plan)
        self.assertEqual(draft["constraints"]["daily_limits"], {"2026-12-24": 45})
        self.assertLessEqual(sum(t["minutes"] for t in draft["tasks"] if t["date"] == "2026-12-24"), 45)
        self.assert_automatic_study_windows(draft["tasks"])
        saved = self.call("POST", "/proposal/accept", version=plan["version"], token=draft["token"]).json
        self.assertEqual(saved["tasks"], draft["tasks"])
        self.assertEqual(self.call("GET").json, saved)

    def test_confirmed_electives_are_scoped_to_student_and_semester(self):
        path = "/electives/5"
        self.assertEqual(self.client.get("/api/planner/electives/5").status_code, 401)
        choices = {"PE-2": {"code": "pecst522", "name": "Artificial Intelligence"}}
        confirmed = self.call("PUT", path, electives=choices)
        self.assertEqual(confirmed.status_code, 200)
        stored = {"PE-2": {"code": "PECST522", "name": "Artificial Intelligence"}}
        self.assertEqual(self.call("GET", path).json["electives"], stored)
        self.assertEqual(self.call("GET", path, user="bob").json["electives"], {})
        self.assertEqual(self.call("GET", "/electives/4").json["electives"], {})
        self.assertEqual(self.call("PUT", "/electives/4", electives=choices).status_code, 400)
        self.assertEqual(self.call("GET").json["version"], 0)
        manual = {"OE/ILE-1": {"name": "Robotics"}}
        self.assertEqual(self.call("PUT", "/electives/6", electives=manual).status_code, 200)
        self.assertEqual(self.call("GET", "/electives/6").json["electives"], {
            "OE/ILE-1": {"code": "", "name": "Robotics"},
        })
        self.assertEqual(self.call("PUT", path, electives={}).json["electives"], {})

    def test_authenticated_plan_persistence_and_isolation(self):
        self.assertEqual(self.client.get("/api/planner").status_code, 401)
        self.assertEqual(self.call("GET").json["version"], 0)
        exam = datetime.now(timezone.utc).date() + timedelta(days=5)
        response = self.call("PUT", version=0, settings={
            "daily_minutes": 60, "revision_percent": 20,
            "subjects": [{"name": "Databases", "code": "DBMS", "exam_date": exam.isoformat(), "topics": ["Recovery"]}],
        })
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        plan = response.json
        task = plan["tasks"][0]
        completed = self.call("PATCH", f"/tasks/{task['id']}", version=1, completed=True)
        self.assertEqual(completed.status_code, 200)
        self.assertTrue(self.call("GET").json["tasks"][0]["completed"])
        self.assertEqual(self.call("GET", user="bob").json["tasks"], [])
        self.assertEqual(self.call("PATCH", f"/tasks/{task['id']}", user="bob", version=0, completed=True).status_code, 404)
        self.assertEqual(self.call("POST", "/replan", version=1).status_code, 409)
        replanned = self.call("POST", "/replan", version=2)
        self.assertEqual(replanned.status_code, 200)
        self.assertEqual(replanned.json["tasks"][0]["id"], task["id"])
        self.assertTrue(replanned.json["tasks"][0]["completed"])

    def test_subject_and_study_session_can_be_added_before_exam(self):
        today = datetime.now(timezone.utc).date()
        tomorrow = (today + timedelta(days=1)).isoformat()
        exam = (today + timedelta(days=5)).isoformat()
        created = self.call("PUT", version=0, today=today.isoformat(), settings={
            "daily_minutes": 120, "revision_percent": 20,
            "subjects": [{"name": "Databases", "code": "DBMS", "topics": ["Recovery"]}],
        })
        self.assertEqual(created.status_code, 200)
        plan = created.json
        self.assertEqual(plan["tasks"], [])
        subject = plan["settings"]["subjects"][0]
        self.assertIsNone(subject["exam_date"])
        session = self.call("POST", "/tasks", version=plan["version"], task={
            "kind": "Practice", "topic": "Recovery", "date": tomorrow,
            "subject_id": subject["id"], "start": 1020, "minutes": 30,
        })
        self.assertEqual(session.status_code, 200)

        subject["exam_date"] = exam
        updated = self.call("PUT", version=session.json["version"], today=today.isoformat(),
                            settings=plan["settings"])
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json["settings"]["subjects"][0]["exam_date"], exam)
        self.assertIn(session.json["tasks"][0], updated.json["tasks"])
        self.assertTrue(any(task["kind"] == "Study" for task in updated.json["tasks"]))
        self.assertTrue(all(task["date"] < exam for task in updated.json["tasks"]))

    def test_exam_only_course_is_saved_and_can_be_scheduled_after_adding_topics(self):
        today = datetime.now(timezone.utc).date()
        exam = (today + timedelta(days=6)).isoformat()
        response = self.call("PUT", version=0, today=today.isoformat(), settings={
            "daily_minutes": 120, "revision_percent": 20,
            "subjects": [{"name": "Compiler Design", "code": "PCCST601", "exam_date": exam, "topics": []}],
        })
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        plan = self.call("GET").json
        self.assertEqual(plan["tasks"], [])
        self.assertEqual(plan["unscheduled"], [])
        subject = plan["settings"]["subjects"][0]
        self.assertEqual(subject["exam_date"], exam)
        subject["topics"] = ["Lexical analysis"]
        scheduled = self.call("PUT", version=plan["version"], today=today.isoformat(), settings=plan["settings"])
        self.assertEqual(scheduled.status_code, 200)
        self.assertTrue(scheduled.json["tasks"])
        self.assertTrue(all(task["date"] < exam for task in scheduled.json["tasks"]))

    @patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": ""})
    def test_exam_deletion_button_and_agent_preserve_unrelated_work_and_support_undo(self):
        today = datetime.now(timezone.utc).date()
        exam = (today + timedelta(days=6)).isoformat()
        plan = self.call("PUT", version=0, today=today.isoformat(), settings={
            "daily_minutes": 180, "revision_percent": 0,
            "subjects": [{"name": "DBMS", "code": "PCCST402", "exam_date": exam, "topics": ["Indexes", "Recovery"]},
                         {"name": "Machine Learning", "code": "PCCST503", "exam_date": exam, "topics": ["Regression"]}],
        }).json
        subject_id = plan["settings"]["subjects"][0]["id"]
        history = next(task for task in plan["tasks"] if task["subject_id"] == subject_id)
        plan = self.call("PATCH", f"/tasks/{history['id']}", version=plan["version"], completed=True).json
        plan = self.call("POST", "/tasks", version=plan["version"], task={
            "kind": "Practice", "topic": "Past paper", "subject_id": subject_id,
            "date": (today + timedelta(days=1)).isoformat(), "start": 1020, "minutes": 30,
        }).json
        path = f"/exams/{subject_id}"
        self.assertEqual(self.call("DELETE", path, user="bob", version=0).status_code, 404)
        self.assertEqual(self.call("DELETE", path, version=0).status_code, 409)
        deleted = self.call("DELETE", path, version=plan["version"]).json
        self.assertIsNone(deleted["settings"]["subjects"][0]["exam_date"])
        self.assertEqual(deleted["settings"]["subjects"][1]["exam_date"], exam)
        self.assertEqual([task["topic"] for task in deleted["tasks"] if task["subject_id"] == subject_id],
                         [history["topic"], "Past paper"])
        restored = self.call("POST", "/undo", version=deleted["version"]).json
        self.assertEqual(restored["tasks"], plan["tasks"])
        request_data = {"version": restored["version"], "today": today.isoformat()}
        response = self.call("POST", "/proposal", **request_data,
                             message="delete the dbms exams and its related session remove it from the claneder").json
        proposal = response["proposal"]
        self.assertIn("DBMS exam and 2 unfinished sessions", response["message"])
        self.assertIsNone(proposal["settings"]["subjects"][0]["exam_date"])
        self.assertEqual(self.call("GET").json, restored)
        accepted = self.call("POST", "/proposal/accept", token=proposal["token"], **request_data).json
        self.assertEqual([task for task in accepted["tasks"] if task["subject_id"] == subject_id],
                         [{**history, "completed": True}])
        self.assertEqual([task for task in accepted["tasks"] if task["subject_id"] != subject_id],
                         [task for task in plan["tasks"] if task["subject_id"] != subject_id])

    def test_authenticated_quiz_topics_are_stable_and_preserve_syllabus_text(self):
        from planner.syllabus import course_modules
        path = "/syllabus/PCCST503?include=topics"
        self.assertEqual(self.client.get("/api/planner" + path).status_code, 401)
        modules = self.call("GET", path).json["modules"]
        self.assertEqual(modules, self.call("GET", path.lower(), user="bob").json["modules"])
        self.assertEqual(len(modules), 4)
        ids = []
        for group, source in zip(modules, course_modules("PCCST503")):
            self.assertEqual([t["name"] for t in group["topics"]], source["topics"])
            ids.extend(t["id"] for t in group["topics"])
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn("topics", self.call("GET", "/syllabus/PCCST503").json["modules"][0])

    def test_selected_syllabus_modules_generate_only_their_study_sessions(self):
        today = datetime.now(timezone.utc).date()
        exam = (today + timedelta(days=30)).isoformat()
        syllabus = self.call("GET", "/syllabus/PCCST601")
        self.assertEqual(syllabus.status_code, 200)
        self.assertEqual(syllabus.json["modules"][:2], [
            {"number": 1, "pages": [213]}, {"number": 2, "pages": [213]},
        ])
        self.assertEqual(self.call("GET", "/syllabus/PCCSL607").json["modules"], [])
        settings = {"daily_minutes": 180, "revision_percent": 20, "subjects": [{
            "name": "Compiler Design", "code": "PCCST601", "exam_date": exam,
            "module_count": 2, "topics": ["Unverified topic supplied by the client"],
        }]}
        created = self.call("PUT", version=0, today=today.isoformat(), settings=settings)
        self.assertEqual(created.status_code, 200, created.get_data(as_text=True))
        plan = created.json
        subject = plan["settings"]["subjects"][0]
        self.assertEqual(subject["module_count"], 2)
        self.assertTrue(any("Lex" in topic for topic in subject["topics"]))
        self.assertTrue(any("LL(1)" in topic for topic in subject["topics"]))
        self.assertEqual({topic[:2] for topic in subject["topics"]}, {"M1", "M2"})
        self.assertEqual({task["topic"] for task in plan["tasks"]}, set(subject["topics"]))
        self.assertTrue(all(task["date"] < exam for task in plan["tasks"]))

        first = plan["tasks"][0]
        completed = self.call("PATCH", f"/tasks/{first['id']}", version=plan["version"], completed=True).json
        subject["module_count"] = 3
        expanded = self.call("PUT", version=completed["version"], today=today.isoformat(),
                             settings=plan["settings"])
        self.assertEqual(expanded.status_code, 200)
        self.assertTrue(any(task["topic"].startswith("M3") for task in expanded.json["tasks"]))
        self.assertTrue(any(task["id"] == first["id"] and task["completed"] for task in expanded.json["tasks"]))
        subject["module_count"] = 5
        self.assertEqual(self.call("PUT", version=expanded.json["version"], today=today.isoformat(),
                                   settings=plan["settings"]).status_code, 400)

    def test_timed_sessions_unavailability_and_undo(self):
        today = datetime.now(timezone.utc).date()
        tomorrow = (today + timedelta(days=1)).isoformat()
        subject = {"name": "Databases", "code": "DBMS", "topics": ["Recovery"],
                   "exam_date": (today + timedelta(days=12)).isoformat()}
        plan = self.call("PUT", version=0, settings={
            "daily_minutes": 120, "revision_percent": 0, "subjects": [subject],
        }).json
        block = {"kind": "Unavailable", "topic": "College", "date": tomorrow,
                 "weekly": True, "start": 1320, "minutes": 90}
        blocked = self.call("POST", "/tasks", version=1, task=block)
        self.assertEqual(blocked.status_code, 200)
        session = {"kind": "Practice", "topic": "Recovery", "date": tomorrow,
                   "subject_id": plan["settings"]["subjects"][0]["id"], "start": 1350, "minutes": 30}
        self.assertEqual(self.call("POST", "/tasks", version=2, task=session).status_code, 400)
        session["date"] = (today + timedelta(days=8)).isoformat()
        self.assertEqual(self.call("POST", "/tasks", version=2, task=session).status_code, 400)
        session.update(date=tomorrow, start=1410)
        created = self.call("POST", "/tasks", version=2, task=session)
        self.assertEqual(created.status_code, 200, created.get_data(as_text=True))
        task = next(task for task in created.json["tasks"] if task["kind"] == "Practice")
        updated = self.call("PATCH", f"/tasks/{task['id']}", version=3,
                            task={**session, "start": 1200, "minutes": 45})
        self.assertEqual(updated.status_code, 200)
        undone = self.call("POST", "/undo", version=4)
        self.assertEqual(undone.json["tasks"], created.json["tasks"])

    @patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": ""})
    def test_automatic_study_protects_nights_meals_and_breaks_under_exam_pressure(self):
        today = datetime.now(timezone.utc).date()
        exam = (today + timedelta(days=2)).isoformat()
        plan = self.call("PUT", version=0, today=today.isoformat(), minute=3, settings={
            "daily_minutes": 720, "revision_percent": 0, "preferred_start": 1320,
            "subjects": [{"name": "Machine Learning", "code": "PCCST503", "exam_date": exam,
                          "topics": [f"Topic {number}" for number in range(24)]}],
        }).json
        replanned = self.call("POST", "/replan", version=plan["version"], today=today.isoformat(), minute=3).json
        self.assertEqual(replanned["tasks"][0]["start"], 540)
        self.assertTrue(replanned["unscheduled"])
        self.assertEqual(
            sum(task["minutes"] for task in replanned["tasks"]) + sum(item["minutes"] for item in replanned["unscheduled"]),
            24 * 60,
        )
        self.assertTrue(all(task["date"] < exam for task in replanned["tasks"]))
        self.assert_automatic_study_windows(replanned["tasks"])
        late = self.call("POST", "/proposal", version=replanned["version"], today=today.isoformat(),
                         message="I prefer studying after 10 PM")
        self.assertEqual(late.status_code, 400)
        self.assertIn("protect your sleep", late.json["message"])

    def assert_automatic_study_windows(self, tasks):
        last_end = {}
        for task in sorted(tasks, key=lambda item: (item["date"], item["start"])):
            self.assertIn(task["kind"], ("Study", "Revision", "Practice"))
            start, end = task["start"], task["start"] + task["minutes"]
            self.assertLessEqual(task["minutes"], 60)
            self.assertTrue(any(opening <= start and end <= closing
                                for opening, closing in [(540, 750), (810, 1110), (1170, 1290)]), task)
            self.assertGreaterEqual(start - last_end.get(task["date"], 0), 10, task)
            last_end[task["date"]] = end

    @patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": ""})
    def test_agent_answers_from_saved_agenda_without_changing_a_proposal(self):
        today = datetime.now(timezone.utc).date()
        created = self.call("PUT", version=0, today=today.isoformat(), settings={
            "daily_minutes": 120, "revision_percent": 0, "preferred_start": 1020,
            "subjects": [{"name": "Databases", "code": "DBMS",
                          "exam_date": (today + timedelta(days=4)).isoformat(), "topics": ["Recovery"]}],
        }).json
        draft = self.call("POST", "/proposal", version=created["version"], today=today.isoformat(),
                          minute=600, message="I prefer studying after 7:30 PM").json["proposal"]
        answer = self.call("POST", "/proposal", version=created["version"], today=today.isoformat(),
                           minute=600, message="What should I study today?")
        self.assertEqual(answer.status_code, 200)
        self.assertIn("17:00–18:00 · Databases · Recovery", answer.json["message"])
        self.assertIsNone(answer.json["proposal"])
        self.assertTrue(answer.json["preserve_proposal"])
        self.assertEqual(self.call("GET").json, created)
        self.assertEqual(self.call("POST", "/proposal/accept", version=created["version"],
                                   today=today.isoformat(), minute=600, token=draft["token"]).status_code, 200)

    @patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": ""})
    def test_agent_answers_ml_completion_and_exam_questions_without_replanning(self):
        today = datetime.now(timezone.utc).date()
        exam = today + timedelta(days=4)
        created = self.call("PUT", version=0, today=today.isoformat(), settings={
            "daily_minutes": 120, "revision_percent": 0, "preferred_start": 1020,
            "subjects": [
                {"name": "Machine Learning", "code": "PCCST503", "exam_date": exam.isoformat(),
                 "topics": ["Supervised learning"]},
                {"name": "Artificial Intelligence", "code": "PECST522",
                 "exam_date": (exam + timedelta(days=1)).isoformat(), "topics": ["Search"]},
            ],
        }).json
        question = "man we have completed the ml plan right"
        request_data = {"version": created["version"], "today": today.isoformat(), "minute": 600}
        draft = self.call("POST", "/proposal", message="I prefer studying after 7:30 PM", **request_data).json["proposal"]
        response = self.call("POST", "/proposal", message=question, **request_data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("You've checked off 0 of 1 session for Machine Learning", response.json["message"])
        self.assertNotIn("Artificial Intelligence", response.json["message"])
        self.assertIsNone(response.json["proposal"])
        self.assertTrue(response.json["preserve_proposal"])
        exam_answer = self.call("POST", "/proposal", message="When is my ML exam?", **request_data).json
        self.assertIn("Machine Learning", exam_answer["message"])
        self.assertIn("in 4 days", exam_answer["message"])
        self.assertEqual(self.call("GET").json, created)
        self.assertEqual(self.call("POST", "/proposal/accept", token=draft["token"], **request_data).status_code, 200)
        plan = self.call("GET").json
        completed = plan
        for task in plan["tasks"]:
            if task["code"] == "PCCST503":
                completed = self.call("PATCH", f"/tasks/{task['id']}", version=completed["version"], completed=True).json
        request_data["version"] = completed["version"]
        response = self.call("POST", "/proposal", message=question, **request_data)
        self.assertIn("You've checked off every session for Machine Learning", response.json["message"])
        self.assertEqual(self.call("GET").json, completed)

    @patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": ""})
    def test_agent_counts_syllabus_modules_and_understands_a_follow_up(self):
        today = datetime.now(timezone.utc).date()
        exam = today + timedelta(days=30)
        plan = self.call("PUT", version=0, today=today.isoformat(), settings={
            "daily_minutes": 90, "revision_percent": 20, "preferred_start": 1020,
            "subjects": [
                {"name": "Machine Learning", "code": "PCCST503", "exam_date": exam.isoformat(), "module_count": 2},
                {"name": "Artificial Intelligence", "code": "PECST522", "topics": ["Search"]},
            ],
        }).json
        study = [task for task in plan["tasks"] if task["kind"] == "Study"]
        self.assertTrue(any(task["minutes"] < 60 for task in study if task["topic"].startswith("M1")))
        revision = next(task for task in plan["tasks"] if task["kind"] == "Revision"
                        and task["topic"].startswith("M2"))
        for task in [*(task for task in study if task["topic"].startswith("M1")), revision]:
            plan = self.call("PATCH", f"/tasks/{task['id']}", version=plan["version"], completed=True).json

        question = f"man how many moddules we completed of ml before the exam on {exam:%d %B}"
        request_data = {"version": plan["version"], "today": today.isoformat(), "minute": 600}
        draft = self.call("POST", "/proposal", message="I prefer studying after 7:30 PM", **request_data).json["proposal"]
        reply = self.call("POST", "/proposal", message=question, **request_data).json
        self.assertIn("Machine Learning exam", reply["message"])
        self.assertIn("you've finished 1 of the 2 modules", reply["message"])
        self.assertIn("One more module has enough study time on the calendar", reply["message"])
        self.assertIn("Module 2: 0/", reply["message"])
        follow_up = self.call("POST", "/proposal", message="how many modules covered", history=[
            {"role": "user", "content": question}, {"role": "assistant", "content": reply["message"]},
        ], **request_data).json
        self.assertEqual(follow_up, reply)
        self.assertTrue(reply["preserve_proposal"])
        self.assertEqual(self.call("GET").json, plan)
        ambiguous = self.call("POST", "/proposal", message="How many modules are covered?", **request_data).json
        self.assertIn("Which subject", ambiguous["message"])
        manual = self.call("POST", "/proposal", message="How many AI modules are covered?", **request_data).json
        self.assertIn("aren't linked to syllabus modules", manual["message"])
        with patch("planner.api._today", return_value=today + timedelta(days=14)):
            missed = self.call("POST", "/proposal", message=question, **request_data).json
        self.assertIn("One module still needs more study time scheduled", missed["message"])
        self.assertEqual(self.call("POST", "/proposal/accept", token=draft["token"], **request_data).status_code, 200)

    @patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": ""})
    def test_topic_move_across_dates_persists_only_after_acceptance(self):
        with patch("planner.api._today", return_value=date(2026, 12, 23)):
            plan = self.call("PUT", version=0, minute=1350, settings={
                "daily_minutes": 120, "revision_percent": 0,
                "subjects": [{"name": "Machine Learning", "code": "PCCST503", "exam_date": "2026-12-28",
                              "topics": ["Decision Trees", "Regression", "Classification", "Clustering"]}],
            }).json
            data = {"version": plan["version"], "minute": 1350}
            blocked = self.call("POST", "/proposal", message="move decision tree to Friday", **data).json
            self.assertIsNone(blocked["proposal"])
            self.assertIn("0 study minutes left", blocked["message"])
            with patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": "test", "GEMINI_API_KEY": "test"}):
                reply = self.call("POST", "/proposal", message="move decision tree to another day at 7pm", **data).json
            proposal = reply["proposal"]
            self.assertEqual(self.call("GET").json, plan)
            self.assertEqual(proposal["focus_date"], "2026-12-26")
            expected = {t["id"]: t.copy() for t in plan["tasks"]}
            next(t for t in expected.values() if t["topic"] == "Decision Trees").update(date="2026-12-26", start=1170)
            self.assertEqual({t["id"]: t for t in proposal["tasks"]}, expected)
            saved = self.call("POST", "/proposal/accept", token=proposal["token"], **data).json
            self.assertEqual(self.call("GET").json, saved)
            self.assertEqual(saved["tasks"], proposal["tasks"])
            self.assertEqual(saved["settings"], plan["settings"])

    @patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": ""})
    def test_agent_moves_only_the_named_time_and_keeps_dinner_protected(self):
        today = date(2026, 12, 23)
        with patch("planner.api._today", return_value=today):
            plan = self.call("PUT", version=0, minute=1350, settings={
                "daily_minutes": 180, "revision_percent": 0,
                "subjects": [{"name": "Machine Learning", "code": "PCCST503", "exam_date": "2026-12-28",
                              "topics": ["M2 · Decision Trees – classification", *[f"Topic {number}" for number in range(2, 7)]]}],
            }).json
            data = {"version": plan["version"], "minute": 1350}
            before = {task["id"]: task for task in plan["tasks"]}
            source = next(task for task in before.values() if task["date"] == "2026-12-24" and task["start"] == 540)
            missing = self.call("POST", "/proposal", message="Move the 8 AM session to 7 PM on Thursday", **data).json
            self.assertIsNone(missing["proposal"])
            self.assertIn("08:00", missing["message"])
            no_date = self.call("POST", "/proposal", message="Move the 9 AM session to 7 PM", **data).json
            self.assertIsNone(no_date["proposal"])
            self.assertIn("Which single date", no_date["message"])

            for prompt in ("Move my 9 AM session on Thursday to 8 PM", "Move ML from 09:00 to 20:00 on Dec 24"):
                with self.subTest(prompt=prompt):
                    proposal = self.call("POST", "/proposal", message=prompt, **data).json["proposal"]
                    self.assertEqual(next(task["start"] for task in proposal["tasks"] if task["id"] == source["id"]), 1200)

            prompt = "man move one topic just theone at 9 am to 7 pm on 24th thursday"
            with patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": "test", "GEMINI_API_KEY": "test"}):
                reply = self.call("POST", "/proposal", message=prompt, **data).json
            proposal = reply["proposal"]
            self.assertIn("19:00 falls in your protected dinner break", reply["message"])
            detailed = "man on 24th december move the 9 am study session for the topic decision tree to 7 pm"
            described = self.call("POST", "/proposal", message=detailed, **data).json
            self.assertEqual(described["proposal"]["tasks"], proposal["tasks"])
            wrong = self.call("POST", "/proposal", message=detailed.replace("decision tree", "clustering"), **data).json
            self.assertIsNone(wrong["proposal"])
            self.assertIn("Decision Trees", wrong["message"])

            prior_question = "What time does the session start now, and what time should it move to? Include AM or PM."
            history = [{"role": "user", "content": detailed}, {"role": "assistant", "content": prior_question}]
            follow_up = self.call("POST", "/proposal", message="7pm", history=history, **data).json
            self.assertEqual(follow_up["proposal"]["tasks"], proposal["tasks"])
            confirm = self.call("POST", "/proposal", message="move the session", history=[
                *history, {"role": "user", "content": "7pm"}, {"role": "assistant", "content": follow_up["message"]},
            ], **data).json
            self.assertTrue(confirm["preserve_proposal"])
            self.assertIn("Apply changes", confirm["message"])
            retry = self.call("POST", "/proposal", message="move the session", history=[
                *history, {"role": "user", "content": "7pm"},
                {"role": "assistant", "content": "Ask me about your study plan, progress, or exams."},
            ], **data).json
            self.assertEqual(retry["proposal"]["tasks"], proposal["tasks"])

            partial = "Move the 9 AM session on Dec 24"
            clarification = self.call("POST", "/proposal", message=partial, **data).json
            self.assertEqual(clarification["message"], "What time should I move it to? Include AM or PM.")
            recovered = self.call("POST", "/proposal", message="7pm", history=[
                {"role": "user", "content": partial}, {"role": "assistant", "content": clarification["message"]},
            ], **data).json
            self.assertEqual(recovered["proposal"]["tasks"], proposal["tasks"])
            proposal = recovered["proposal"]
            self.assertEqual(proposal["focus_date"], "2026-12-24")
            self.assertEqual(proposal["settings"], plan["settings"])
            self.assertEqual(proposal["unscheduled"], plan["unscheduled"])
            self.assertEqual({task["id"]: task for task in proposal["tasks"]}, before | {
                source["id"]: {**source, "start": 1170},
            })
            self.assertEqual(self.call("GET").json, plan)
            applied = self.call("POST", "/proposal/accept", token=proposal["token"], **data).json
            self.assertEqual(applied["tasks"], proposal["tasks"])

            blocked = self.call("POST", "/tasks", version=applied["version"], task={
                "kind": "Unavailable", "topic": "Busy", "date": "2026-12-25", "start": 1170, "minutes": 120,
            }).json
            reply = self.call("POST", "/proposal", version=blocked["version"], minute=1350,
                              message="Move Friday's 9 AM session to 7 PM").json
            self.assertIsNone(reply["proposal"])
            self.assertIn("still at 09:00", reply["message"])
            self.assertEqual(self.call("GET").json, blocked)

    @patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": ""})
    def test_agent_moves_morning_sessions_only_within_the_requested_date(self):
        today = date(2026, 12, 24)
        with patch("planner.api._today", return_value=today):
            plan = self.call("PUT", version=0, settings={
                "daily_minutes": 180, "revision_percent": 0,
                "subjects": [{"name": "Machine Learning", "code": "PCCST503", "exam_date": "2026-12-28",
                              "topics": [f"Topic {number}" for number in range(1, 10)]}],
            }).json
            friday = "2026-12-25"
            plan = self.call("POST", "/tasks", version=plan["version"], task={
                "kind": "Unavailable", "topic": "Family plans", "date": friday, "start": 1080, "minutes": 210,
            }).json
            data = {"version": plan["version"]}
            original = "move my Friday December 25 morning sessions to the evening"
            correction = "man i asked u to edit just 25th friday december u are moving evry dates sessions"
            history = [{"role": "user", "content": original}, {"role": "assistant", "content": "Proposal discarded."}]
            for message in (original, "Move the morning sessions on 2026-12-25 to evening",
                            "Move Friday morning sessions to the evening", correction):
                with self.subTest(message=message):
                    reply = self.call("POST", "/proposal", message=message, history=history, **data).json
                    proposal = reply["proposal"]
                    self.assertEqual(proposal["scope"], "Fri, Dec 25 only")
                    before = {task["id"]: task for task in plan["tasks"]}
                    after = {task["id"]: task for task in proposal["tasks"]}
                    self.assertEqual(after.keys(), before.keys())
                    changed = [task for task in after.values() if task != before[task["id"]]]
                    self.assertEqual(len(changed), 1)
                    self.assertEqual(changed[0]["date"], friday)
                    self.assertEqual(changed[0]["start"], 1020)
                    self.assertEqual(changed[0]["minutes"], 60)
                    self.assertIn("2 stay in the morning", reply["message"])
                    self.assertEqual(proposal["unscheduled"], plan["unscheduled"])
                    self.assertEqual(self.call("GET").json, plan)

            for message in ("Move my morning study to the evening", "Move morning sessions on Dec 25 and 26 to evening",
                            "Move Thursday Dec 25 morning sessions to evening"):
                with self.subTest(message=message):
                    rejected = self.call("POST", "/proposal", message=message, **data).json
                    self.assertIsNone(rejected["proposal"])
                    self.assertIn("Which single date", rejected["message"])
            declined = self.call("POST", "/proposal", message="Don't move my morning sessions to evening", **data).json
            self.assertTrue(declined["preserve_proposal"])
            applied = self.call("POST", "/proposal/accept", token=proposal["token"], **data).json
            self.assertEqual(applied["tasks"], proposal["tasks"])
            full = self.call("POST", "/tasks", version=applied["version"], task={
                "kind": "Unavailable", "topic": "Appointment", "date": "2026-12-26", "start": 1020, "minutes": 270,
            }).json
            reply = self.call("POST", "/proposal", message="Move Saturday morning sessions to the evening",
                              version=full["version"]).json
            self.assertIsNone(reply["proposal"])
            self.assertIn("still in place", reply["message"])
            self.assertEqual(self.call("GET").json, full)

    @patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": ""})
    def test_agent_moves_all_requested_dates_before_the_exam_after_acceptance(self):
        start = date(2026, 12, 19)
        today = start + timedelta(days=1)
        with patch("planner.api._today", return_value=start):
            plan = self.call("PUT", version=0, settings={
                "daily_minutes": 120, "revision_percent": 0, "preferred_start": 1020,
                "subjects": [{"name": "Machine Learning", "code": "PCCST503", "exam_date": "2026-12-28",
                              "topics": [f"Topic {number}" for number in range(1, 7)]}],
            }).json
            completed = plan["tasks"][0]
            plan = self.call("PATCH", f"/tasks/{completed['id']}", version=plan["version"], completed=True).json
        with patch("planner.api._today", return_value=today):
            data = {"version": plan["version"], "minute": 8}
            original = ("man i lost 2 days there was a important function so lost 19th and 20th decmeber topics "
                        "so i am curently laggin in ml can u retsurtcure our plan to finsih my plan beofr ethe ml exam")
            draft = self.call("POST", "/proposal", message=original, **data).json
            self.assertIn("Dec 19 and Dec 20", draft["message"])
            self.assertIn("Apply it", draft["message"])
            future = draft["proposal"]["tasks"]
            self.assertTrue(any(task["id"] == completed["id"] and task["completed"] for task in future))
            self.assertTrue(all("2026-12-20" < task["date"] < "2026-12-28" for task in future if not task["completed"]))
            self.assert_automatic_study_windows(future)
            self.assertEqual(len(future), len(plan["tasks"]))
            self.assertEqual(draft["proposal"]["focus_date"], "2026-12-20")
            self.assertEqual(draft["proposal"]["constraints"]["daily_limits"], {"2026-12-20": 0})
            self.assertEqual(self.call("GET").json, plan)
            self.assertEqual(self.call("POST", "/proposal/reject", token=draft["proposal"]["token"], **data).status_code, 200)
            self.assertEqual(self.call("GET").json, plan)

            follow_up = self.call("POST", "/proposal", message="i told you i cannot do both 19 and 20",
                                  history=[{"role": "user", "content": original}], **data).json
            self.assertIn("Dec 19 and Dec 20", follow_up["message"])
            single = self.call("POST", "/proposal", **data, message=(
                "i cannot do december 20 move the plans from that date to other dya but before ml exam on december 28"
            )).json
            self.assertNotIn("Dec 28", single["message"])
            self.assertTrue(all(task["date"] != "2026-12-20" for task in single["proposal"]["tasks"]))
            applied = self.call("POST", "/proposal/accept", token=single["proposal"]["token"], **data)
            self.assertEqual(applied.status_code, 200)
            self.assertEqual(self.call("GET").json, applied.json)
            for task in plan["tasks"]:
                if task["date"] != "2026-12-20":
                    self.assertIn(task, applied.json["tasks"])

    @patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": ""})
    def test_proposal_requires_confirmation_and_current_version(self):
        today = datetime.now(timezone.utc).date()
        plan = self.call("PUT", version=0, today=today.isoformat(), settings={
            "daily_minutes": 120, "revision_percent": 0,
            "subjects": [{"name": "Databases", "code": "DBMS",
                          "exam_date": (today + timedelta(days=8)).isoformat(), "topics": ["Recovery", "Indexes"]}],
        }).json
        completed = self.call("PATCH", f"/tasks/{plan['tasks'][0]['id']}", version=1, completed=True).json
        draft = self.call("POST", "/proposal", version=2, today=today.isoformat(),
                          message="I prefer studying after 7:30 PM")
        self.assertEqual(draft.status_code, 200, draft.get_data(as_text=True))
        proposal = draft.json["proposal"]
        self.assertEqual(self.call("GET").json, completed)
        self.assertEqual(self.call("POST", "/proposal/accept", user="bob", version=0,
                                   token=proposal["token"]).status_code, 409)
        self.assertEqual(self.call("POST", "/proposal/reject", version=2, token=proposal["token"]).status_code, 200)
        self.assertEqual(self.call("POST", "/proposal/accept", version=2, token=proposal["token"]).status_code, 409)
        proposal = self.call("POST", "/proposal", version=2, today=today.isoformat(),
                             message="I prefer studying after 7:30 PM").json["proposal"]
        accepted = self.call("POST", "/proposal/accept", version=2, token=proposal["token"])
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json["settings"]["preferred_start"], 1170)
        self.assertIn(completed["tasks"][0], accepted.json["tasks"])
        self.assertTrue(all(task["start"] >= 1170 for task in accepted.json["tasks"] if not task["completed"]))
        self.assertEqual(self.call("POST", "/proposal/accept", version=2, token=proposal["token"]).status_code, 409)


if __name__ == "__main__":
    unittest.main()
