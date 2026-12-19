from datetime import UTC, datetime, timedelta

from models.card import Card

REVIEW_INTERVALS = (1, 3, 7, 14, 30)


def calculate_review(streak, is_correct, now=None):
    if now is None:
        now = datetime.now(UTC)
    if not is_correct:
        return "learning", now + timedelta(minutes=10)

    if streak >= len(REVIEW_INTERVALS):
        return "learned", now + timedelta(days=REVIEW_INTERVALS[-1])

    days = REVIEW_INTERVALS[streak - 1]
    return "learning", now + timedelta(days=days)


def record_answer(dictionary, uid, word_id, is_correct, *, now=None):
    now = now or datetime.now(UTC)
    with dictionary.answer(uid, word_id) as word:
        if word is None:
            return False
        word["last_review"] = now.isoformat()
        if is_correct:
            word["correct"] += 1
            due = word["next_review"]
            if due and now < datetime.fromisoformat(due):
                return word
            word["streak"] += 1
        else:
            word["incorrect"] += 1
            word["streak"] = 0

        status, date = calculate_review(word["streak"], is_correct, now)
        word["status"] = status
        word["next_review"] = date.isoformat()
    return word


def progress_text(word):
    if word["status"] == "new":
        return "Новое слово"
    target = len(REVIEW_INTERVALS)
    if word["status"] == "learned":
        label = "Выучено"
    else:
        label = f"Изучается · серия {word['streak']} из {target}"
    if not word["next_review"]:
        return label
    date = datetime.fromisoformat(word["next_review"])
    return f"{label}\nПовторение · {date:%d.%m.%Y %H:%M} UTC"


def get_statistics(dictionary, uid):
    stats = dict(dictionary.statistics(uid))
    attempts = stats["correct"] + stats["incorrect"]
    stats["accuracy"] = round(stats["correct"] / attempts * 100, 1) if attempts else 0

    return stats


def get_training_words(dictionary, uid, limit=5, *, best_group_only=False):
    rows = dictionary.training_rows(uid, limit)
    if best_group_only and rows:
        priority = rows[0]["priority"]
        rows = [row for row in rows if row["priority"] == priority]
    return [(row["id"], Card.model_validate_json(row["card"])) for row in rows]
