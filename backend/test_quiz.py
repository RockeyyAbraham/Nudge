import unittest
from unittest.mock import patch

from nudge import app
from planner.syllabus import syllabus_summary
from quiz.generation import Item, validated, generate, QuizError
from quiz.service import public_question, score, edit


class QuizTests(unittest.TestCase):
    def setUp(self):
        self.q = dict(
            id="q",
            topic_id="topic",
            topic="test",
            module=1,
            prompt="prompt",
            options=[{"id": "a", "text": "a"}, {"id": "b", "text": "b"}],
            correct_id="a",
            answer_id="b",
            checked=False,
            hint="hidden",
            explanation="hidden",
            flagged=False,
        )
        self.state = dict(questions=[self.q], version=1, status="active", mode="mock")

    def test_private(self):
        with app.test_client() as c:
            for path in ("capabilities", "saved", "attempts"):
                self.assertEqual(c.get("/api/quiz/" + path).status_code, 401)
        self.assertFalse(
            {"hint", "correct_id", "explanation", "feedback"}
            & public_question(self.q, False, False).keys()
        )

    def test_mock_feedback(self):
        with patch("quiz.service.load", return_value=self.state):
            for action in ("hint", "check"):
                with self.assertRaises(QuizError):
                    edit(None, "uid", "aid", action, dict(version=1, question_id="q"))

    def test_locked_and_stale(self):
        self.state["mode"] = "practice"
        self.q["checked"] = True
        with patch("quiz.service.load", return_value=self.state):
            for version in (0, 1):
                with self.assertRaises(QuizError) as err:
                    edit(
                        None,
                        "uid",
                        "aid",
                        "answer",
                        dict(version=version, question_id="q", answer_id="a"),
                    )
                self.assertEqual(err.exception.status, 409 if version == 0 else 400)

    def test_topic_scoring(self):
        result = score(
            [
                self.q,
                dict(self.q, answer_id="a"),
                dict(self.q, topic_id="other", answer_id=None),
            ]
        )
        self.assertEqual(result["score_percent"], 33.3)
        self.assertEqual(result["unanswered"], 1)
        self.assertEqual(
            result["topics"][0], dict(topic_id="topic", total=2, correct=1)
        )

    def test_missing_source(self):
        item = Item(
            prompt="test",
            options=list("abcd"),
            correct_index=2,
            explanation="why",
            hint="try",
            quote="four words not present",
            source_index=0,
        )
        with self.assertRaises(ValueError):
            validated(item, {}, [("file", 1, "totally different evidence")], "easy")

    def test_unavailable_module(self):
        topic = syllabus_summary("PCCST503", include_topics=True)["modules"][3][
            "topics"
        ][0]["id"]
        with self.assertRaises(QuizError):
            generate(None, "PCCST503", [topic], 5, "easy", [1, 2, 3])
        with self.assertRaises(QuizError):
            generate(None, "PECST522", [topic], 5, "easy")
