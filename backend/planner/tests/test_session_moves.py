"""Exercise natural-language edits against real placement rules, without network calls."""
from copy import deepcopy
from datetime import date
from unittest import TestCase
from unittest.mock import patch

from planner.agent import interpret, propose_adjustment
from planner.language import Adjustment
from pydantic import ValidationError


class SessionMoves(TestCase):
    today = date(2026, 12, 23)

    def setUp(self):
        self.original = dict(id="dt", subject_id="ml", code="PCCST503", kind="Study", completed=False,
                             topic="M2 - Decision Trees and classification", date="2026-12-24",
                             start=540, minutes=60, manual=False)
        self.plan = {
            "settings": {"daily_minutes": 180, "preferred_start": 600, "subjects": [
                dict(id="ml", name="Machine Learning", code="PCCST503", exam_date="2026-12-28"),
                dict(id="ai", name="Artificial Intelligence", code="PECST522", exam_date="2026-12-29"),
            ]},
            "constraints": {"daily_limits": {"2026-12-26": 0}},
            "tasks": [self.original, dict(self.original, id="other", topic="Regression", start=610),
                      dict(self.original, id="ai", subject_id="ai", code="PECST522", topic="Search", date="2026-12-25"),
                      dict(self.original, id="done", completed=True, date="2026-12-23")],
            "unscheduled": [{"topic": "Keep this"}],
        }

    def query(self, prompt, history=()):
        before = deepcopy(self.plan)
        with patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": ""}):
            intent = interpret(prompt, history, self.plan, self.today, 900)
        result = propose_adjustment(self.plan, intent, self.today, 900)
        self.assertEqual(before, self.plan)
        return result

    def check_move(self, prompt, day, start, history=(), task_id="dt"):
        proposal, message = self.query(prompt, history)
        self.assertIsNotNone(proposal, message)
        expected = deepcopy(self.plan)
        next(t for t in expected["tasks"] if t["id"] == task_id).update(date=day, start=start)
        expected["tasks"].sort(key=lambda t: (t["date"], t["start"]))
        for key, value in expected.items():
            self.assertEqual(proposal[key], value, message)
        self.assertEqual(proposal["focus_date"], day)

    def test_one_session(self):
        for prompt, start in [
            ("move a single decision tree session to night 7 pm", 1170),
            ("Move decision trees to 7pm", 1170),
            ("please shift my ML decision tree session to 20:00", 1200),
            ("move my decision tree session to the evening", 1020),
            ("reschedule decision trees for 8 p.m.", 1200),
            ("move Thursday morning decision tree session to evening", 1020),
            ("Move the 9am session tomorrow to 10am", 680),
            ("Change my Thu 09:00 study session to 12:30", 810),
            ("Move Thursday's 9am session to 8 pm", 1200),
            ("move 9am to 19:45 on 24th december", 1185),
        ]:
            with self.subTest(prompt=prompt):
                self.check_move(prompt, "2026-12-24", start)

    def test_other_days(self):
        for prompt, start in [
            ("Move my decision tree session to another day", 610),
            ("move the 9am session from Dec 24 to Dec 25", 610),
            ("Move Thursday's 9am session to Friday at 7pm", 1170),
            ("shift decision trees from tomorrow to the day after tomorrow", 610),
            ("reschedule decision trees to 2026-12-25 at 15:00", 900),
            ("move decision tree to Friday morning", 610),
            ("Move my ML session on Thursday at 9am to Friday evening", 1020),
            ("Move Decision Trees to 8pm on Friday", 1200),
            ("move my decision tree session to a different day at 4pm", 960),
        ]:
            with self.subTest(prompt=prompt):
                self.check_move(prompt, "2026-12-25", start)

    def test_unsafe_or_ambiguous(self):
        for prompt in (
            "Move decision trees to Dec 28", "Move decision trees to December 29",
            "move decision trees to Saturday", "move decision trees to yesterday",
            "move the 9am session to 7pm", "move decision trees to 10pm",
            "Move Thursday's 9am session to 9am", "move Decision Trees to 25:30",
            "move the session to 7pm", "move all sessions to 7pm",
            "move the AI decision trees session to Friday", "move decision trees to Feb 31",
            "move decision trees to 7", "move Decision Trees to Friday at 7",
            "move decision trees to Thursday Dec 25", "move decision trees to Friday or Sunday",
            "don't move decision trees to Friday", "move my 9am clustering session Thursday to 8pm",
            "move my completed session to Friday", "move Decision Trees to 7pm or 8pm",
            "move Thursday's 9am session to Friday and Saturday",
        ):
            with self.subTest(prompt=prompt):
                self.assertIsNone(self.query(prompt)[0])

    def test_disambiguate_by_date_and_kind(self):
        self.plan["tasks"].append(dict(self.original, id="rev", kind="Revision", date="2026-12-27"))
        prompt = "move a single decision tree session to night 7 pm"
        proposal, message = self.query(prompt)
        self.assertIsNone(proposal)
        self.assertIn("Dec 27", message)
        history = [{"role": "user", "content": prompt}, {"role": "assistant", "content": message}]
        for reply in ("Thursday at 9am", "Thursday at 9", "the study one", "Dec 24"):
            with self.subTest(reply=reply):
                self.check_move(reply, "2026-12-24", 1170, history)
        self.check_move("the revision one", "2026-12-27", 1170, history, task_id="rev")
        self.check_move("move decision tree revision to 8pm", "2026-12-27", 1200, task_id="rev")
        self.assertIsNone(self.query("move decision tree revision to today at 8pm")[0])
        self.assertIsNone(self.query("move decision tree study session to Sunday at 8pm")[0])

    def test_capacity_and_weekly_conflict(self):
        self.plan["tasks"].append(dict(self.original, id="busy", date="2026-12-18", weekly=True,
                                       kind="Unavailable", subject_id="", start=600, minutes=120))
        self.check_move("move decision trees to Friday", "2026-12-25", 810)
        self.plan["settings"]["daily_minutes"] = 60
        self.assertIsNone(self.query("move decision trees to Friday")[0])
        self.check_move("move decision trees to another day", "2026-12-27", 540)

    def test_wording_matrix(self):
        for verb in ("move", "reschedule", "shift"):
            for selector in ("decision tree", "my ML study session at 9am", "the 09:00 session on Dec 24",
                             "Thursday's decision trees session", "my 9 am session tomorrow"):
                for target, day, start in (
                    ("night 7 pm", "2026-12-24", 1170),
                    ("20:00", "2026-12-24", 1200),
                    ("Friday at 5pm", "2026-12-25", 1020),
                    ("the next day", "2026-12-25", 610),
                    ("another day", "2026-12-25", 610),
                    ("Sunday afternoon", "2026-12-27", 810),
                ):
                    prompt = f"{verb} {selector} to {target}"
                    with self.subTest(prompt=prompt):
                        self.check_move(prompt, day, start)

    def model_query(self, prompt, **fields):
        answer = Adjustment(**fields).model_dump()
        before = deepcopy(self.plan)
        with patch.dict("os.environ", {"NUDGE_GEMINI_MODEL": "test", "GEMINI_API_KEY": "test"}), \
                patch("planner.agent.model_adjustment", return_value=answer) as model:
            intent = interpret(prompt, [], self.plan, self.today, 900)
            model.assert_called_once()
        result = propose_adjustment(self.plan, intent, self.today, 900)
        self.assertEqual(before, self.plan)
        return result

    def test_structured_move_without_local_grammar(self):
        proposal, message = self.model_query(
            "Could we bump Decision Trees over to Friday evening?",
            action="move_session", topic="Decision Trees", target_date="2026-12-25", target_period="evening")
        self.assertIsNotNone(proposal, message)
        expected = {t["id"]: t for t in self.plan["tasks"]}
        expected["dt"] = dict(self.original, date="2026-12-25", start=1020)
        self.assertEqual({t["id"]: t for t in proposal["tasks"]}, expected)
        proposal, message = self.model_query(
            "Please move that tricky decision tree session to 7 pm",
            action="move_session", topic="decision tree", start=1140)
        self.assertIn("19:30", message)
        self.assertEqual(proposal["settings"], self.plan["settings"])

    def test_invalid_model_fields_and_scope(self):
        for fields in (dict(start=1440), dict(source_start=-1), dict(kind="Unavailable"), dict(start=True)):
            with self.assertRaises(ValidationError):
                Adjustment(action="move_session", **fields)
        prompt = "Please move that tricky decision tree session to 7 pm"
        for fields in (dict(action="day_off"), dict(action="preferred_start"), dict(action="delete_exam"),
                       dict(action="move_session", topic="Regression", start=1140),
                       dict(action="move_session", topic="decision tree", start=720),
                       dict(action="move_session", topic="decision tree", start=1140, subject_id="missing"),
                       dict(action="move_session", topic="decision tree", start=1140, source_start=540),
                       dict(action="move_session", topic="decision tree", start=1140, target_date="2026-02-31")):
            with self.subTest(fields=fields):
                self.assertIsNone(self.model_query(prompt, **fields)[0])

    def test_model_cannot_bypass_duplicate_or_capacity_checks(self):
        self.plan["tasks"].append(dict(self.original, id="repeat", date="2026-12-27"))
        draft, message = self.model_query("Bump Decision Trees to Friday", action="move_session",
                                          topic="Decision Trees", target_date="2026-12-25")
        self.assertIsNone(draft)
        self.assertIn("Dec 27", message)
        self.plan["tasks"].pop()
        self.assertIsNone(self.model_query("Bump Decision Trees to Saturday", action="move_session",
                                           topic="Decision Trees", target_date="2026-12-26")[0])
