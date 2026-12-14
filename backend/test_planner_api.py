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


if __name__ == "__main__":
    unittest.main()
