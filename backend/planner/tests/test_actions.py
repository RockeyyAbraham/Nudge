"""Exercise the real Planner executor with deterministic Gemini outputs."""
from copy import deepcopy
from datetime import date
from unittest import TestCase
from unittest.mock import patch

from planner.agent import interpret, propose_adjustment
from planner.language import Adjustment


@patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": "test", "GEMINI_API_KEY": "test"})
class PlannerActions(TestCase):
    today = date(2026, 12, 23)

    def setUp(self):
        self.plan = {
            "settings": {"daily_minutes": 180, "revision_percent": 0, "subjects": [
                dict(id="ml", name="Machine Learning", code="ML", topics=["Trees"], exam_date="2026-12-28"),
                dict(id="ai", name="Artificial Intelligence", code="AI", topics=["Search"], exam_date="2026-12-29"),
            ]},
            "constraints": {}, "unscheduled": [], "tasks": [],
        }
        for day in (22, 24, 25):
            for i, subject in enumerate(self.plan["settings"]["subjects"]):
                self.plan["tasks"].append(dict(
                    id=f"{day}-{i}", kind="Study", completed=False, subject_id=subject["id"],
                    topic=subject["topics"][0], code=subject["code"], date=f"2026-12-{day}",
                    start=540 + i * 70, minutes=60))

    def query(self, prompt, **fields):
        before = deepcopy(self.plan)
        with patch("planner.agent.model_adjustment", return_value=Adjustment(**fields).model_dump()) as model:
            intent = interpret(prompt, [], self.plan, self.today, 900)
            model.assert_called_once()
        result = propose_adjustment(self.plan, intent, self.today, 900)
        self.assertEqual(self.plan, before)
        return result

    def test_action_contracts(self):
        cases = [
            ("Keep Dec 24 and 25 free", dict(action="day_off", dates=["2026-12-24", "2026-12-25"])),
            ("Keep every Thursday free", dict(action="day_off", weekday=3)),
            ("Cap Friday at 45 minutes", dict(action="limit", date="2026-12-25", minutes=45)),
            ("I usually start studying at 5pm", dict(action="preferred_start", start=1020)),
            ("Give AI first dibs on study time", dict(action="prioritize", subject_id="ai")),
            ("Allow 60 minutes of ML revision", dict(action="revision", subject_id="ml", minutes=60)),
            ("Delete my AI exam", dict(action="delete_exam", subject_id="ai")),
            ("Move Thursday morning ML sessions to evening", dict(action="move_evening", date="2026-12-24", subject_id="ml")),
            ("Catch up on the ML sessions I missed", dict(action="recover", subject_id="ml")),
        ]
        for prompt, fields in cases:
            with self.subTest(prompt=prompt):
                proposal, message = self.query(prompt, **fields)
                self.assertIsNotNone(proposal, message)
                action = fields["action"]
                if action == "recover":
                    self.assertIn(self.plan["tasks"][1], proposal["tasks"])
                    self.assertNotIn(self.plan["tasks"][0], proposal["tasks"])
                elif action == "move_evening":
                    self.assertIn(self.plan["tasks"][3], proposal["tasks"])
                    self.assertIn(self.plan["tasks"][4], proposal["tasks"])
                    self.assertNotIn(self.plan["tasks"][2], proposal["tasks"])
                elif action == "limit":
                    self.assertEqual(proposal["constraints"]["daily_limits"], {"2026-12-25": 45})
                elif action == "day_off":
                    self.assertFalse(any(t["date"] in fields.get("dates", ["2026-12-24"]) for t in proposal["tasks"]))
                elif action == "delete_exam":
                    self.assertIsNone(proposal["settings"]["subjects"][1]["exam_date"])
                elif action == "revision":
                    self.assertEqual(proposal["constraints"]["revision_targets"], {"ml": 60})
                elif action == "preferred_start":
                    self.assertEqual(proposal["settings"]["preferred_start"], 1020)

    def test_conflicts_and_missing_fields_do_not_create_proposals(self):
        for prompt, fields in [
            ("Keep Friday free", dict(action="day_off", weekday=4)),
            ("Keep every Friday free", dict(action="day_off", date="2026-12-25")),
            ("Keep Dec 24 and 25 free", dict(action="day_off", date="2026-12-24")),
            ("Keep Dec 24 free", dict(action="day_off", dates=["2026-12-24", "2026-12-25"])),
            ("Keep Thursday free", dict(action="day_off", date="2026-02-31")),
            ("I only have one hour tomorrow", dict(action="limit", minutes=90, date="2026-12-24")),
            ("I only have one hour tomorrow", dict(action="limit", minutes=60)),
            ("Clear Friday", dict(action="delete_exam", subject_id="ml")),
            ("Delete the AI exam", dict(action="delete_exam", subject_id="ml")),
            ("Give AI priority", dict(action="prioritize", subject_id="unknown")),
            ("Reserve time for ML revision", dict(action="revision", subject_id="ml")),
            ("Catch up on missed ML", dict(action="recover", subject_id="ai")),
            ("Keep Friday free", dict(action="recover")),
            ("Do not keep Friday free", dict(action="day_off", date="2026-12-25")),
            ("Move Thursday morning sessions to evening", dict(action="move_evening", date="2026-12-25")),
            ("Make it later", dict(action="preferred_start", start=1140)),
        ]:
            with self.subTest(prompt=prompt, fields=fields):
                self.assertIsNone(self.query(prompt, **fields)[0])

    def test_provider_failure_keeps_scoped_fallback(self):
        with patch("planner.agent.model_adjustment", side_effect=TimeoutError), self.assertLogs("planner.agent"):
            intent = interpret("I only have 45 minutes on Dec 25", [], self.plan, self.today, 900)
        self.assertEqual(intent, {"action": "limit", "date": "2026-12-25", "minutes": 45})
