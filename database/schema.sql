CREATE TABLE IF NOT EXISTS users(
    user_id INTEGER PRIMARY KEY,
    level TEXT NOT NULL DEFAULT 'A2'
);
CREATE TABLE IF NOT EXISTS words(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(user_id),
    normalized TEXT NOT NULL,
    card TEXT NOT NULL,
    topic TEXT NOT NULL,
    added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    correct INTEGER NOT NULL DEFAULT 0,
    incorrect INTEGER NOT NULL DEFAULT 0,
    streak INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'new',
    last_review TEXT,
    next_review TEXT,
    UNIQUE(user_id, normalized)
);

CREATE TABLE IF NOT EXISTS reminders (
    user_id INTEGER PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    last_sent TEXT
);
