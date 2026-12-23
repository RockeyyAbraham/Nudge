import unittest
from collections import Counter
from datetime import date

from planner.scheduler import build_schedule, validate_settings


class PlannerTests(unittest.TestCase):
    today = date(2026, 12, 15)

    def settings(self, daily=60, revision=20, exam="2026-12-19", topics=None):
        return validate_settings({
            "daily_minutes": daily,
            "revision_percent": revision,
            "subjects": [{
                "name": "Database Management Systems", "code": "dbms",
                "exam_date": exam, "topics": topics or ["Transactions", "Recovery"],
            }],
        }, self.today)

    def test_blocks_fit_capacity_and_revision_stays_before_exam(self):
        tasks, unscheduled = build_schedule(self.settings(), [], self.today)
        load = Counter()
        for task in tasks:
            load[task["date"]] += task["minutes"]
        self.assertFalse(unscheduled)
        self.assertTrue(all(minutes <= 60 for minutes in load.values()))
        self.assertEqual({task["date"] for task in tasks if task["kind"] == "Revision"}, {"2026-12-18"})
        self.assertTrue(all(task["date"] < "2026-12-19" for task in tasks))

    def test_replan_preserves_partial_completion_and_reports_overflow(self):
        settings = self.settings(daily=30, revision=0, exam="2026-12-17")
        original, _ = build_schedule(settings, [], self.today)
        original[0]["completed"] = True
        tasks, unscheduled = build_schedule(settings, original, self.today)
        self.assertEqual(tasks[0], original[0])
        self.assertNotEqual(tasks[1]["id"], original[1]["id"])
        self.assertEqual(sum(task["minutes"] for task in tasks), 60)
        self.assertEqual(unscheduled, [{"code": "DBMS", "topic": "Recovery", "minutes": 60, "kind": "Study"}])

    def test_rejects_duplicate_topics(self):
        with self.assertRaisesRegex(ValueError, "once"):
            self.settings(topics=["Transactions", "transactions"])


if __name__ == "__main__":
    unittest.main()
