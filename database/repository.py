import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from models.card import LEVELS, key


class DuplicateWord(ValueError):
    pass


class Dictionary:
    def __init__(self, path):
        self.path = path
        schema = Path(__file__).with_name("schema.sql")
        with closing(self.connect()) as db:
            db.executescript(schema.read_text(encoding="utf-8"))
            self.upgrade_progress(db)

    @staticmethod
    def upgrade_progress(db):
        columns = db.execute("PRAGMA table_info(words)").fetchall()
        if any(column["name"] == "streak" for column in columns):
            return

        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("ALTER TABLE words ADD COLUMN streak INTEGER NOT NULL DEFAULT 0")
            db.execute("""
                UPDATE words SET streak = CASE
                    WHEN status = 'learned' THEN 5
                    WHEN status = 'learning'
                         AND julianday(next_review) - julianday(last_review) > 0.9
                    THEN MIN(correct, 4)
                    ELSE 0
                END
            """)

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def level(self, uid, value=None):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO users(user_id) VALUES (?)", (uid,))
            if value in LEVELS:
                db.execute("UPDATE users SET level=? WHERE user_id=?", (value, uid))
            return db.execute("SELECT level FROM users WHERE user_id=?", (uid,)).fetchone()[0]

    def add(self, uid, cards, topic="Мои слова"):
        saved, duplicates = [], []
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO users(user_id) VALUES (?)", (uid,))
            for card in cards:
                result = db.execute(
                    """
                    INSERT INTO words(user_id, normalized, card, topic) VALUES (?,?,?,?)
                    ON CONFLICT(user_id,normalized) DO NOTHING
                """,
                    (uid, key(card.en), card.model_dump_json(), topic),
                )
                if result.rowcount:
                    saved.append(card.en)
                else:
                    duplicates.append(card.en)
        return saved, duplicates

    def page(self, uid, offset=0):
        with closing(self.connect()) as db:
            return db.execute(
                """
                SELECT * FROM words WHERE user_id=? ORDER BY id DESC LIMIT 9 OFFSET ?
            """,
                (uid, offset),
            ).fetchall()

    def get(self, uid, wid):
        with closing(self.connect()) as db:
            return db.execute("SELECT * FROM words WHERE user_id=? AND id=?", (uid, wid)).fetchone()

    def get_by_word(self, uid, text):
        with closing(self.connect()) as db:
            return db.execute("SELECT * FROM words WHERE user_id=? AND normalized=?", (uid, key(text))).fetchone()

    def edit(self, uid, wid, card):
        normalized = key(card.en)
        with closing(self.connect()) as db, db:
            db.execute(
                """
                UPDATE words SET correct=0, incorrect=0, streak=0, status='new',
                    last_review=NULL, next_review=NULL, added_at=CURRENT_TIMESTAMP
                WHERE user_id=? AND id=? AND normalized<>?
            """,
                (uid, wid, normalized),
            )
            try:
                result = db.execute(
                    """
                    UPDATE words SET normalized=?, card=? WHERE user_id=? AND id=?
                """,
                    (normalized, card.model_dump_json(), uid, wid),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateWord from exc
            return result.rowcount

    def delete(self, uid, wid):
        with closing(self.connect()) as db, db:
            return db.execute("DELETE FROM words WHERE user_id=? AND id=?", (uid, wid)).rowcount

    @contextmanager
    def answer(self, uid, word_id):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM words WHERE id=? AND user_id=?", (word_id, uid)).fetchone()
            if row is None:
                yield None
                return
            word = dict(row)
            yield word
            db.execute(
                """
                UPDATE words SET correct=:correct, incorrect=:incorrect, streak=:streak,
                    status=:status, last_review=:last_review, next_review=:next_review
                WHERE id=:id AND user_id=:user_id
            """,
                word,
            )

    def training_rows(self, uid, limit):
        with closing(self.connect()) as db:
            return db.execute(
                """
                SELECT id, card, CASE
                    WHEN julianday(next_review) <= julianday('now') THEN 0
                    WHEN status = 'new' THEN 1
                    ELSE 2
                END AS priority
                FROM words WHERE user_id=?
                ORDER BY priority, incorrect DESC, RANDOM() LIMIT ?
            """,
                (uid, limit),
            ).fetchall()

    def statistics(self, uid):
        with closing(self.connect()) as db:
            return db.execute(
                """
                SELECT COUNT(*) AS total,
                    COALESCE(SUM(correct), 0) AS correct,
                    COALESCE(SUM(incorrect), 0) AS incorrect,
                    COUNT(*) FILTER (WHERE status='new') AS new,
                    COUNT(*) FILTER (WHERE status='learning') AS learning,
                    COUNT(*) FILTER (WHERE status='learned') AS learned,
                    COUNT(*) FILTER (WHERE julianday(next_review)<=julianday('now')) AS due
                FROM words WHERE user_id=?
            """,
                (uid,),
            ).fetchone()

    def reminders_enabled(self, uid):
        with closing(self.connect()) as db:
            row = db.execute("SELECT enabled FROM reminders WHERE user_id=?", (uid,)).fetchone()
            return bool(row and row["enabled"])

    def set_reminders(self, uid, enabled):
        with closing(self.connect()) as db, db:
            db.execute(
                """
                INSERT INTO reminders(user_id, enabled) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled
            """,
                (uid, int(enabled)),
            )

    def mark_sent(self, uid):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE reminders SET last_sent=CURRENT_TIMESTAMP WHERE user_id=?", (uid,))

    def due_reminders(self):
        with closing(self.connect()) as db:
            return db.execute("""
                SELECT r.user_id, COUNT(*) AS due
                FROM reminders r JOIN words w ON w.user_id=r.user_id
                WHERE r.enabled=1 AND julianday(w.next_review)<=julianday('now')
                  AND (r.last_sent IS NULL OR julianday(r.last_sent)<=julianday('now','-1 day'))
                GROUP BY r.user_id
            """).fetchall()
