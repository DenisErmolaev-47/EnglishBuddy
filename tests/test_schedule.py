import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from database.repository import Dictionary, DuplicateWord
from models.card import Card
from services import vocabulary as bot
from services.progress import get_statistics, get_training_words, record_answer


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite3"
        self.db = Dictionary(self.path)
        self.db.add(1, [Card(en="book", ru="книга")])
        self.start = datetime(2026, 1, 1, tzinfo=UTC)

    def answer(self, correct, time):
        self.assertTrue(record_answer(self.db, 1, 1, correct, now=time))
        return self.db.get(1, 1)

    def test_early_practice(self):
        for minute in range(6):
            row = self.answer(True, self.start + timedelta(minutes=minute))
        self.assertEqual(row["correct"], 6)
        self.assertEqual(row["streak"], 1)
        self.assertEqual(row["status"], "learning")
        self.assertEqual(row["next_review"], (self.start + timedelta(days=1)).isoformat())

    def test_learn_forget_relearn(self):
        now = self.start
        for step, days in enumerate([1, 3, 7, 14, 30], 1):
            row = self.answer(True, now)
            self.assertEqual(row["streak"], step)
            due = now + timedelta(days=days)
            self.assertEqual(row["next_review"], due.isoformat())
            now = due
        self.assertEqual(row["status"], "learned")
        row = self.answer(False, now)
        self.assertEqual(row["streak"], 0)
        self.assertEqual(row["next_review"], (now + timedelta(minutes=10)).isoformat())
        self.assertEqual(self.answer(True, now + timedelta(minutes=9))["streak"], 0)
        row = self.answer(True, now + timedelta(minutes=10))
        self.assertEqual((row["streak"], row["status"]), (1, "learning"))
        self.assertEqual((row["correct"], row["incorrect"]), (7, 1))

    def test_edit(self):
        self.answer(True, self.start)
        self.db.edit(1, 1, Card(en="BOOK", ru="книжка"))
        self.assertEqual(self.db.get(1, 1)["streak"], 1)
        self.db.edit(1, 1, Card(en="pear", ru="груша"))
        word = self.db.get(1, 1)
        self.assertEqual((word["correct"], word["incorrect"], word["streak"]), (0, 0, 0))
        self.assertEqual(word["status"], "new")
        self.assertIsNone(word["next_review"])
        self.assertIsNone(word["last_review"])

    def test_duplicate_edit_rolls_back(self):
        self.answer(True, self.start)
        self.db.add(1, [Card(en="cat", ru="кот")])
        with self.assertRaises(DuplicateWord):
            self.db.edit(1, 1, Card(en="CAT", ru="кошка"))
        self.assertEqual(self.db.get(1, 1)["streak"], 1)
        self.assertFalse(record_answer(self.db, 2, 1, False))

    def test_upgrade_twice(self):
        self.db.add(1, [Card(en="cat", ru="кот"), Card(en="dog", ru="пёс")])
        with closing(self.db.connect()) as db, db:
            db.execute("ALTER TABLE words DROP COLUMN streak")
            db.execute("UPDATE words SET correct=6, status='learned' WHERE id=1")
            db.execute("""UPDATE words SET correct=3, status='learning', last_review='2026-01-01T10:00:00+00:00',
                          next_review='2026-01-08T10:00:00+00:00' WHERE id=2""")
            db.execute("""UPDATE words SET correct=3, status='learning', last_review='2026-01-01T10:00:00+00:00',
                          next_review='2026-01-01T10:10:00+00:00' WHERE id=3""")
        for _ in range(2):
            upgraded = Dictionary(self.path)
            self.assertEqual([upgraded.get(1, n)["streak"] for n in (1, 2, 3)], [5, 3, 0])
            self.assertEqual(get_statistics(upgraded, 1)["correct"], 12)

    def test_due_priority(self):
        self.db.add(1, [Card(en="tea", ru="чай")])
        self.answer(False, datetime.now(UTC) - timedelta(hours=1))
        words = get_training_words(self.db, 1, best_group_only=True)
        self.assertEqual([wid for wid, card in words], [1])


class InputTests(unittest.IsolatedAsyncioTestCase):
    async def test_mixed_list(self):
        items = bot.read_items("book = книга; чай; cat = кот; dog")
        translated = [Card(en="tea", ru="чай"), Card(en="dog", ru="пёс")]
        with patch("services.vocabulary.generate", return_value=translated) as model:
            cards = await bot.resolve("A2", items)
            model.assert_awaited_once_with("A2", items=[{"ru": "чай"}, {"en": "dog"}])
        self.assertEqual([card.en for card in cards], ["book", "tea", "cat", "dog"])
