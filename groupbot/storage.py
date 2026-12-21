"""SQLite storage. Compatible with the old state.db: only adds tables, never drops."""
import hmac
import sqlite3
import time

from . import config


class Store:
    def __init__(self, path: str, salt: str):
        self.salt = salt
        self.db = sqlite3.connect(path)
        x = self.db.execute
        x("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v REAL)")
        x("CREATE TABLE IF NOT EXISTS pair (a TEXT, b TEXT, tension REAL DEFAULT 0, last_contact REAL, PRIMARY KEY (a, b))")
        for col in ("ab", "ba"):  # replies a->b and b->a, to spot one-sided pairs
            try:
                x(f"ALTER TABLE pair ADD COLUMN {col} REAL DEFAULT 0")
            except sqlite3.OperationalError:
                pass  # column exists
        x("CREATE TABLE IF NOT EXISTS topic (kind TEXT, tag TEXT, weight REAL, last_seen REAL, PRIMARY KEY (kind, tag))")
        x("CREATE TABLE IF NOT EXISTS pair_topic (a TEXT, b TEXT, tag TEXT, weight REAL, last_seen REAL, PRIMARY KEY (a, b, tag))")
        x("CREATE TABLE IF NOT EXISTS tip_log (kind TEXT, theme TEXT, ts REAL)")
        x("CREATE TABLE IF NOT EXISTS context (id INTEGER PRIMARY KEY CHECK (id = 1), summary TEXT, updated REAL)")
        x("CREATE TABLE IF NOT EXISTS usage (user TEXT, day TEXT, kind TEXT, n INTEGER, PRIMARY KEY (user, day, kind))")
        x("CREATE TABLE IF NOT EXISTS answer (id INTEGER PRIMARY KEY)")  # bot answers that replies can follow up
        self.db.commit()

    # ---- meta
    def get(self, k: str, default: float = 0.0) -> float:
        row = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return row[0] if row else default

    def put(self, k: str, v: float) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta (k, v) VALUES (?, ?)", (k, v))
        self.db.commit()

    def inc(self, k: str, by: float = 1.0) -> None:
        self.put(k, self.get(k) + by)

    # ---- identities and pairs
    def hid(self, user_id: int) -> str:
        return hmac.new(self.salt.encode(), str(user_id).encode(), "sha256").hexdigest()[:12]

    def touch_pair(self, x: str, y: str, tension_add: float = 0.0, contact: bool = True,
                   sent_by: str | None = None) -> None:
        a, b = (x, y) if x < y else (y, x)
        now = time.time()
        q = self.db.execute
        q("INSERT OR IGNORE INTO pair (a, b, tension, last_contact) VALUES (?, ?, 0, ?)", (a, b, now))
        if sent_by:
            col = "ab" if sent_by == a else "ba"
            q(f"UPDATE pair SET {col}={col}+1 WHERE a=? AND b=?", (a, b))
        if contact:
            q("UPDATE pair SET last_contact=? WHERE a=? AND b=?", (now, a, b))
        if tension_add:
            q("UPDATE pair SET tension=MIN(1.0, MAX(0.0, tension+?)) WHERE a=? AND b=?", (tension_add, a, b))
        self.db.commit()

    def pair_notes(self, now: float | None = None) -> list[str]:
        """Anonymous notes for pairs that are strained, one-sided or drifted apart."""
        now = now or time.time()
        notes = []
        for a, b, tension, last, ab, ba in self.db.execute(
                "SELECT a, b, tension, last_contact, ab, ba FROM pair").fetchall():
            if tension >= config.STRAINED_TENSION:
                st = "strained"
            elif max(ab, ba) >= 4 and min(ab, ba) < 1:
                st = "one-sided (one person keeps addressing the other, little response)"
            elif now - last > config.DRIFT_DAYS * config.DAY:
                st = "drifted apart"
            else:
                continue
            shared = [r[0] for r in self.db.execute(
                "SELECT tag FROM pair_topic WHERE a=? AND b=? ORDER BY weight DESC LIMIT 2", (a, b))]
            notes.append(f"pair {len(notes) + 1}: {st}; shared interests: {', '.join(shared) or 'none'}")
        return notes

    # ---- topics and plans
    def add_topic(self, kind: str, tag: str, w: float = 1.0) -> None:
        self.db.execute(
            "INSERT INTO topic (kind, tag, weight, last_seen) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(kind, tag) DO UPDATE SET weight=weight+excluded.weight, last_seen=excluded.last_seen",
            (kind, tag, w, time.time()))
        self.db.commit()

    def drop_topic(self, kind: str, tag: str) -> None:
        self.db.execute("DELETE FROM topic WHERE kind=? AND tag=?", (kind, tag))
        self.db.commit()

    def add_pair_topic(self, x: str, y: str, tag: str, w: float = 1.0) -> None:
        a, b = (x, y) if x < y else (y, x)
        self.db.execute(
            "INSERT INTO pair_topic (a, b, tag, weight, last_seen) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(a, b, tag) DO UPDATE SET weight=weight+excluded.weight, last_seen=excluded.last_seen",
            (a, b, tag, w, time.time()))
        self.db.commit()

    def tags(self, kind: str, limit: int = 10) -> list[str]:
        return [r[0] for r in self.db.execute(
            "SELECT tag FROM topic WHERE kind=? ORDER BY weight DESC LIMIT ?", (kind, limit))]

    # ---- rolling context and tip log
    def context(self) -> str:
        row = self.db.execute("SELECT summary FROM context WHERE id=1").fetchone()
        return row[0] if row else ""

    def set_context(self, summary: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO context (id, summary, updated) VALUES (1, ?, ?)",
                        (summary[:config.CONTEXT_MAX_CHARS], time.time()))
        self.db.commit()

    def log_tip(self, kind: str, theme: str) -> None:
        self.db.execute("INSERT INTO tip_log (kind, theme, ts) VALUES (?, ?, ?)", (kind, theme, time.time()))
        self.db.commit()

    def recent_themes(self, kind: str, limit: int) -> list[str]:
        return [r[0] for r in self.db.execute(
            "SELECT theme FROM tip_log WHERE kind=? ORDER BY ts DESC, rowid DESC LIMIT ?", (kind, limit))]

    def counts(self) -> dict[str, int]:
        def one(sql):
            return self.db.execute(sql).fetchone()[0]
        return {
            "topics": one("SELECT COUNT(*) FROM topic WHERE kind='topic'"),
            "plans": one("SELECT COUNT(*) FROM topic WHERE kind='plan'"),
            "pairs": one("SELECT COUNT(*) FROM pair"),
            "context_chars": len(self.context()),
        }

    # ---- on-demand limits and answer ids (survive restarts)
    def use(self, user: str, day: str, kind: str, limit: int) -> bool:
        """Count one use of `kind` today; False once the limit is reached."""
        q = self.db.execute
        q("DELETE FROM usage WHERE day != ?", (day,))
        row = q("SELECT n FROM usage WHERE user=? AND day=? AND kind=?", (user, day, kind)).fetchone()
        if row and row[0] >= limit:
            self.db.commit()
            return False
        q("INSERT INTO usage VALUES (?, ?, ?, 1) ON CONFLICT(user, day, kind) DO UPDATE SET n=n+1", (user, day, kind))
        self.db.commit()
        return True

    def add_answer(self, message_id: int) -> None:
        self.db.execute("INSERT OR IGNORE INTO answer VALUES (?)", (message_id,))
        self.db.execute("DELETE FROM answer WHERE id NOT IN (SELECT id FROM answer ORDER BY id DESC LIMIT 500)")
        self.db.commit()

    def is_answer(self, message_id: int) -> bool:
        return self.db.execute("SELECT 1 FROM answer WHERE id=?", (message_id,)).fetchone() is not None

    # ---- daily decay and cleanup (minimal storage)
    def decay(self, now: float | None = None) -> None:
        now = now or time.time()
        c = config
        q = self.db.execute
        q("UPDATE pair SET tension=tension*?, ab=ab*?, ba=ba*?", (c.DECAY_TENSION, c.DECAY_REPLIES, c.DECAY_REPLIES))
        q("UPDATE topic SET weight=weight*?", (c.DECAY_TOPIC,))
        q("UPDATE pair_topic SET weight=weight*?", (c.DECAY_TOPIC,))
        q("DELETE FROM topic WHERE weight < 0.3 OR last_seen < ?", (now - c.TOPIC_TTL_DAYS * c.DAY,))
        q("DELETE FROM pair_topic WHERE weight < 0.3 OR last_seen < ?", (now - c.TOPIC_TTL_DAYS * c.DAY,))
        q("DELETE FROM pair WHERE tension < 0.05 AND last_contact < ?", (now - c.PAIR_TTL_DAYS * c.DAY,))
        q("DELETE FROM tip_log WHERE rowid NOT IN (SELECT rowid FROM tip_log ORDER BY ts DESC LIMIT 200)")
        self.db.commit()

    # ---- observation period (relationship study only)
    def observe_days(self) -> float:
        return self.get("observe_days", config.OBSERVE_DAYS)

    def observing(self, now: float | None = None) -> bool:
        return (now or time.time()) - self.get("started_at") < self.observe_days() * config.DAY

    def observe_left_days(self) -> float:
        return max(0.0, (self.get("started_at") + self.observe_days() * config.DAY - time.time()) / config.DAY)

    def set_observation(self, days: float) -> None:
        self.put("observe_days", days)
        self.put("started_at", time.time())
