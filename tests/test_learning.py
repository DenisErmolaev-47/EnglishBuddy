import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

from database.repository import Dictionary
from handlers.reminders import send_reminders
from models.card import Card
from services.assessment import AssessmentError, AssessmentResult, assess_answer, local_check
from services.exercises import Exercise
from services.progress import calculate_review, get_statistics, record_answer


class TestAssessment(unittest.TestCase):
    def test_translations(self):
        cases = [
            ("яблоко", "яблоко", True),
            ("ЯБЛОКО", "яблоко", True),
            ("земля", "земля, суша (не море)", True),
            ("суша", "земля, суша (не море)", True),
            ("груша", "яблоко", False),
            ("море", "земля, суша (не море)", False),
        ]
        for answer, expected, correct in cases:
            with self.subTest(answer=answer):
                self.assertEqual(local_check(answer, expected), correct)


class TestProgress(unittest.TestCase):
    def test_review_intervals(self):
        for count, days in enumerate((1, 3, 7, 14, 30), 1):
            with self.subTest(count=count):
                status, date = calculate_review(count, True)
                expected = datetime.now(UTC) + timedelta(days=days)
                self.assertLess(abs((date - expected).total_seconds()), 5)
                self.assertEqual(status, "learned" if count >= 5 else "learning")

    def test_incorrect_answer(self):
        status, date = calculate_review(0, False)
        expected = datetime.now(UTC) + timedelta(minutes=10)
        self.assertEqual(status, "learning")
        self.assertLess(abs((date - expected).total_seconds()), 5)


class TestExercises(unittest.TestCase):
    def test_exercise_models(self):
        gap = Exercise(
            word_id=1,
            exercise_type="gap",
            question="I need to ___ a room.",
            answer="book",
            explanation="Book означает бронировать.",
        )
        self.assertEqual((gap.word_id, gap.answer, gap.options), (1, "book", []))
        choice = Exercise(
            word_id=2,
            exercise_type="choice",
            question="Как переводится apple?",
            answer="яблоко",
            explanation="Apple означает яблоко.",
            options=["яблоко", "груша", "банан", "апельсин"],
        )
        self.assertEqual(len(choice.options), 4)
        self.assertIn(choice.answer, choice.options)

    def test_invalid_models(self):
        for kind, question in [("unknown", "Test"), ("gap", "")]:
            with self.subTest(kind=kind, question=question), self.assertRaises(ValueError):
                Exercise(word_id=1, exercise_type=kind, question=question, answer="book", explanation="Test")


class TestDatabase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Dictionary(Path(self.temp.name) / "test.sqlite3")
        self.uid = 123456
        self.db.add(self.uid, [Card(en="apple", ru="яблоко")])
        self.wid = self.db.page(self.uid)[0]["id"]

    def test_statistics(self):
        stats = get_statistics(self.db, self.uid)
        self.assertEqual((stats["total"], stats["new"], stats["correct"]), (1, 1, 0))
        record_answer(self.db, self.uid, self.wid, False)
        stats = get_statistics(self.db, self.uid)
        self.assertEqual((stats["incorrect"], stats["accuracy"]), (1, 0))
        record_answer(self.db, self.uid, self.wid, True)
        stats = get_statistics(self.db, self.uid)
        self.assertEqual((stats["correct"], stats["incorrect"], stats["accuracy"]), (1, 1, 50))
        self.assertEqual(stats["learning"], 1)
        self.assertEqual(get_statistics(self.db, 999999)["total"], 0)

    def test_correct_answer(self):
        record_answer(self.db, self.uid, self.wid, True)
        stats = get_statistics(self.db, self.uid)
        self.assertEqual((stats["correct"], stats["learning"], stats["accuracy"]), (1, 1, 100))

    def test_reminder_settings(self):
        self.assertFalse(self.db.reminders_enabled(self.uid))
        self.db.set_reminders(self.uid, True)
        self.assertTrue(self.db.reminders_enabled(self.uid))
        self.assertFalse(self.db.reminders_enabled(999999))
        self.db.mark_sent(self.uid)
        with closing(self.db.connect()) as connection:
            row = connection.execute("SELECT last_sent FROM reminders WHERE user_id = ?", (self.uid,)).fetchone()
        self.assertIsNotNone(row["last_sent"])
        self.db.set_reminders(self.uid, False)
        self.assertFalse(self.db.reminders_enabled(self.uid))


class TestReminderDelivery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Dictionary(Path(self.temp.name) / "test.sqlite3")
        self.uid = 123456
        self.db.add(self.uid, [Card(en="apple", ru="яблоко")])
        self.db.set_reminders(self.uid, True)
        self.bot = AsyncMock()

    def set_review_date(self, hours):
        date = datetime.now(UTC) + timedelta(hours=hours)
        with closing(self.db.connect()) as connection, connection:
            connection.execute("UPDATE words SET next_review = ? WHERE user_id = ?", (date.isoformat(), self.uid))

    async def test_send_once(self):
        self.set_review_date(-1)
        await send_reminders(self.bot, self.db)
        self.bot.send_message.assert_awaited_once()
        uid, message = self.bot.send_message.call_args.args
        self.assertEqual(uid, self.uid)
        self.assertIn("Количество слов для повторения: 1", message)
        await send_reminders(self.bot, self.db)
        self.bot.send_message.assert_awaited_once()

    async def test_no_reminder(self):
        for enabled, hours in [(False, -1), (True, 24)]:
            with self.subTest(enabled=enabled, hours=hours):
                self.db.set_reminders(self.uid, enabled)
                self.set_review_date(hours)
                await send_reminders(self.bot, self.db)
                self.bot.send_message.assert_not_awaited()


class TestAIAssessment(unittest.IsolatedAsyncioTestCase):
    async def test_local_answer_without_api(self):
        with patch("services.assessment.assess_once", new_callable=AsyncMock) as api:
            result = await assess_answer("apple", "яблоко", "яблоко", "en_ru")
            self.assertTrue(result.correct)
            api.assert_not_awaited()

    async def test_ai_answers(self):
        cases = [("doctor", "врач", "доктор", True), ("apple", "яблоко", "груша", False)]
        for question, expected, answer, correct in cases:
            with self.subTest(answer=answer), patch("services.assessment.assess_once") as api:
                api.return_value = AssessmentResult(correct=correct, explanation="Пояснение.")
                result = await assess_answer(question, expected, answer, "en_ru")
                self.assertEqual(result.correct, correct)
                api.assert_awaited_once()

    async def test_api_errors(self):
        for available in (True, False):
            with (
                self.subTest(available=available),
                patch("services.assessment.assess_once", new_callable=AsyncMock) as api,
                patch("services.language.asyncio.sleep", new_callable=AsyncMock),
            ):
                result = AssessmentResult(correct=True, explanation="Допустимый перевод.")
                api.side_effect = [TimeoutError(), result if available else TimeoutError()]
                if available:
                    checked = await assess_answer("doctor", "врач", "доктор", "en_ru")
                    self.assertTrue(checked.correct)
                else:
                    with self.assertRaises(AssessmentError):
                        await assess_answer("doctor", "врач", "доктор", "en_ru")
                self.assertEqual(api.await_count, 2)


if __name__ == "__main__":
    unittest.main()
