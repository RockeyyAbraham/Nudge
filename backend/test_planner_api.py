import unittest
from datetime import datetime, timedelta, timezone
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
        configured = patch("routes.planner._require_supabase", return_value=None)
        configured.start()
        self.addCleanup(configured.stop)
        authenticate = patch("routes.planner._get_user_from_bearer", side_effect=self.get_user)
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
    def test_agent_answers_from_saved_agenda_without_changing_a_proposal(self):
        today = datetime.now(timezone.utc).date()
        created = self.call("PUT", version=0, today=today.isoformat(), settings={
            "daily_minutes": 120, "revision_percent": 0, "preferred_start": 1020,
            "subjects": [{"name": "Databases", "code": "DBMS",
                          "exam_date": (today + timedelta(days=4)).isoformat(), "topics": ["Recovery"]}],
        }).json
        draft = self.call("POST", "/proposal", version=created["version"], today=today.isoformat(),
                          minute=600, message="I prefer studying after 10 PM").json["proposal"]
        answer = self.call("POST", "/proposal", version=created["version"], today=today.isoformat(),
                           minute=600, message="What should I study today?")
        self.assertEqual(answer.status_code, 200)
        self.assertIn("17:00–18:00 · DBMS · Recovery", answer.json["message"])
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
        draft = self.call("POST", "/proposal", message="I prefer studying after 10 PM", **request_data).json["proposal"]
        response = self.call("POST", "/proposal", message=question, **request_data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Machine Learning: 0 of 1", response.json["message"])
        self.assertNotIn("Artificial Intelligence", response.json["message"])
        self.assertIsNone(response.json["proposal"])
        self.assertTrue(response.json["preserve_proposal"])
        exam_answer = self.call("POST", "/proposal", message="When is my ML exam?", **request_data).json
        self.assertIn("Machine Learning", exam_answer["message"])
        self.assertIn("in 4 days", exam_answer["message"])
        self.assertEqual(self.call("GET").json, created)
        self.assertEqual(self.call("POST", "/proposal/accept", token=draft["token"], **request_data).status_code, 200)
        plan = self.call("GET").json
        task = next(task for task in plan["tasks"] if task["code"] == "PCCST503")
        completed = self.call("PATCH", f"/tasks/{task['id']}", version=plan["version"], completed=True).json
        request_data["version"] = completed["version"]
        response = self.call("POST", "/proposal", message=question, **request_data)
        self.assertEqual(response.json["message"], "The only saved session for Machine Learning is marked complete.")
        self.assertEqual(self.call("GET").json, completed)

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
                          message="I prefer studying after 10 PM")
        self.assertEqual(draft.status_code, 200, draft.get_data(as_text=True))
        proposal = draft.json["proposal"]
        self.assertEqual(self.call("GET").json, completed)
        self.assertEqual(self.call("POST", "/proposal/accept", user="bob", version=0,
                                   token=proposal["token"]).status_code, 409)
        self.assertEqual(self.call("POST", "/proposal/reject", version=2, token=proposal["token"]).status_code, 200)
        self.assertEqual(self.call("POST", "/proposal/accept", version=2, token=proposal["token"]).status_code, 409)
        proposal = self.call("POST", "/proposal", version=2, today=today.isoformat(),
                             message="I prefer studying after 10 PM").json["proposal"]
        accepted = self.call("POST", "/proposal/accept", version=2, token=proposal["token"])
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json["settings"]["preferred_start"], 1320)
        self.assertIn(completed["tasks"][0], accepted.json["tasks"])
        self.assertTrue(all(task["start"] >= 1320 for task in accepted.json["tasks"] if not task["completed"]))
        self.assertEqual(self.call("POST", "/proposal/accept", version=2, token=proposal["token"]).status_code, 409)


if __name__ == "__main__":
    unittest.main()
