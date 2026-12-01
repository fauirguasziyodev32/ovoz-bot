"""Foydalanuvchilar va statistika uchun baza: SQLite fayl yoki Postgres (Neon)."""

import asyncio
import re
import sqlite3
import threading
from datetime import date, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY,
    username    TEXT,
    full_name   TEXT,
    voice       TEXT    NOT NULL DEFAULT 'f1',
    style       TEXT    NOT NULL DEFAULT 'warm',
    pace        TEXT    NOT NULL DEFAULT 'normal',
    fmt         TEXT    NOT NULL DEFAULT 'voice',
    script      TEXT    NOT NULL DEFAULT 'lat',
    is_vip      INTEGER NOT NULL DEFAULT 0,
    is_banned   INTEGER NOT NULL DEFAULT 0,
    is_blocked  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL,
    last_seen   TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
    user_id   INTEGER NOT NULL,
    day       TEXT    NOT NULL,
    kind      TEXT    NOT NULL,          -- 'tts' | 'stt'
    count     INTEGER NOT NULL DEFAULT 0,
    chars     INTEGER NOT NULL DEFAULT 0,
    seconds   REAL    NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day, kind)
);
"""

SETTINGS = ("voice", "style", "pace", "fmt", "script")
# Eski bazalarga yangi ustunlarni qo'shish (migratsiya)
MIGRATIONS = {
    "script": "ALTER TABLE users ADD COLUMN script TEXT NOT NULL DEFAULT 'lat'",
    "is_vip": "ALTER TABLE users ADD COLUMN is_vip INTEGER NOT NULL DEFAULT 0",
}


# Postgres (Neon) uchun: Telegram ID lari 32 bitga sig'maydi — BIGINT
PG_SCHEMA = (SCHEMA.replace("id          INTEGER PRIMARY KEY", "id          BIGINT PRIMARY KEY")
             .replace("user_id   INTEGER NOT NULL", "user_id   BIGINT NOT NULL")
             .replace("REAL    NOT NULL DEFAULT 0", "DOUBLE PRECISION NOT NULL DEFAULT 0")
             .replace("-- 'tts' | 'stt'", ""))
PG_MIGRATIONS = [sql.replace("ADD COLUMN", "ADD COLUMN IF NOT EXISTS") for sql in MIGRATIONS.values()]
# Postgres'da jadvallar "ovoz_" bilan boshlanadi — bitta bazada boshqa loyihalarning "users" jadvali bilan to'qnashmaydi
_PG_TABLES = re.compile(r"\b(users|usage)\b")


def _pg_sql(sql: str) -> str:
    return _PG_TABLES.sub(r"ovoz_\1", sql).replace("?", "%s")


class Database:
    """SQLite (standart) yoki Postgres (`url` berilsa, masalan Neon) — so'rovlar ikkalasida bir xil."""

    def __init__(self, path: Path, url: str = ""):
        self._lock = threading.Lock()
        self._url = url
        self.kind = "postgres" if url else "sqlite"
        if url:
            self._connect_pg()
            for stmt in [s for s in PG_SCHEMA.split(";") if s.strip()] + PG_MIGRATIONS:
                self._conn.execute(_pg_sql(stmt))
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(users)")}
        for col, sql in MIGRATIONS.items():
            if col not in cols:
                self._conn.execute(sql)
        self._conn.commit()

    def _connect_pg(self) -> None:
        import psycopg
        from psycopg.rows import dict_row

        # prepare_threshold=None: Neon'ning pooler (pgbouncer) ulanishlarida tayyorlangan so'rovlar ishlamaydi
        self._conn = psycopg.connect(self._url, autocommit=True, row_factory=dict_row, connect_timeout=15,
                                     prepare_threshold=None)

    # --- ichki yordamchilar ---
    def _exec(self, sql: str, args: tuple = ()) -> list:
        with self._lock:
            if self.kind == "postgres":
                import psycopg

                sql = _pg_sql(sql)
                for attempt in (1, 2):  # Neon bo'sh turganda ulanishni uzadi — bir marta qayta ulanamiz
                    try:
                        cur = self._conn.execute(sql, args)
                        return cur.fetchall() if cur.description else []
                    except psycopg.OperationalError:
                        if attempt == 2:
                            raise
                        self._connect_pg()
            cur = self._conn.execute(sql, args)
            rows = cur.fetchall()
            self._conn.commit()
            return rows

    async def _run(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        return await asyncio.to_thread(self._exec, sql, args)

    # --- foydalanuvchilar ---
    async def touch_user(self, uid: int, username: str | None, full_name: str) -> sqlite3.Row:
        now = datetime.now().isoformat(timespec="seconds")
        await self._run(
            """INSERT INTO users (id, username, full_name, created_at, last_seen) VALUES (?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET username=excluded.username, full_name=excluded.full_name,
               last_seen=excluded.last_seen, is_blocked=0""",
            (uid, username, full_name, now, now),
        )
        return (await self._run("SELECT * FROM users WHERE id=?", (uid,)))[0]

    async def get_user(self, uid: int) -> sqlite3.Row | None:
        rows = await self._run("SELECT * FROM users WHERE id=?", (uid,))
        return rows[0] if rows else None

    async def set_setting(self, uid: int, key: str, value: str) -> None:
        if key not in SETTINGS:
            raise ValueError(key)
        await self._run(f"UPDATE users SET {key}=? WHERE id=?", (value, uid))

    async def set_flag(self, uid: int, flag: str, value: bool) -> bool:
        if flag not in ("is_banned", "is_blocked", "is_vip"):
            raise ValueError(flag)
        await self._run(f"UPDATE users SET {flag}=? WHERE id=?", (int(value), uid))
        return bool(await self.get_user(uid))

    async def all_user_ids(self) -> list[int]:
        rows = await self._run("SELECT id FROM users WHERE is_banned=0 AND is_blocked=0")
        return [r["id"] for r in rows]

    async def recent_users(self, limit: int = 15) -> list[sqlite3.Row]:
        return await self._run("SELECT * FROM users ORDER BY last_seen DESC LIMIT ?", (limit,))

    async def export_users(self) -> list[sqlite3.Row]:
        return await self._run(
            """SELECT u.*, COALESCE(SUM(CASE WHEN g.kind='tts' THEN g.count END),0) AS tts,
                      COALESCE(SUM(CASE WHEN g.kind='stt' THEN g.count END),0) AS stt
               FROM users u LEFT JOIN usage g ON g.user_id=u.id GROUP BY u.id ORDER BY u.created_at"""
        )

    # --- statistika ---
    async def add_usage(self, uid: int, kind: str, chars: int = 0, seconds: float = 0) -> None:
        await self._run(
            """INSERT INTO usage (user_id, day, kind, count, chars, seconds) VALUES (?,?,?,1,?,?)
               ON CONFLICT(user_id, day, kind) DO UPDATE SET count=usage.count+1,
               chars=usage.chars+excluded.chars, seconds=usage.seconds+excluded.seconds""",
            (uid, date.today().isoformat(), kind, chars, seconds),
        )

    async def today_count(self, uid: int) -> int:
        rows = await self._run(
            "SELECT COALESCE(SUM(count),0) AS n FROM usage WHERE user_id=? AND day=?", (uid, date.today().isoformat())
        )
        return rows[0]["n"]

    async def today_usage(self, uid: int) -> dict:
        """Bugungi sarf: {'tts': (soni, belgi, soniya), 'stt': (...)}"""
        rows = await self._run(
            "SELECT kind, count, chars, seconds FROM usage WHERE user_id=? AND day=?", (uid, date.today().isoformat())
        )
        out = {"tts": (0, 0, 0.0), "stt": (0, 0, 0.0)}
        for r in rows:
            out[r["kind"]] = (r["count"], r["chars"], r["seconds"])
        return out

    async def user_stats(self, uid: int) -> dict:
        rows = await self._run(
            "SELECT kind, SUM(count) AS n, SUM(chars) AS c, SUM(seconds) AS s FROM usage WHERE user_id=? GROUP BY kind",
            (uid,),
        )
        out = {"tts": (0, 0, 0.0), "stt": (0, 0, 0.0)}
        for r in rows:
            out[r["kind"]] = (r["n"] or 0, r["c"] or 0, r["s"] or 0.0)
        return out

    async def global_stats(self) -> dict:
        today = date.today().isoformat()
        q = lambda sql, a=(): self._run(sql, a)  # noqa: E731
        total = (await q("SELECT COUNT(*) n FROM users"))[0]["n"]
        new_today = (await q("SELECT COUNT(*) n FROM users WHERE created_at LIKE ?", (today + "%",)))[0]["n"]
        active_today = (await q("SELECT COUNT(*) n FROM users WHERE last_seen LIKE ?", (today + "%",)))[0]["n"]
        banned = (await q("SELECT COUNT(*) n FROM users WHERE is_banned=1"))[0]["n"]
        blocked = (await q("SELECT COUNT(*) n FROM users WHERE is_blocked=1"))[0]["n"]
        usage = {
            r["kind"]: (r["n"] or 0, r["c"] or 0, r["s"] or 0.0)
            for r in await q("SELECT kind, SUM(count) n, SUM(chars) c, SUM(seconds) s FROM usage GROUP BY kind")
        }
        usage_today = {
            r["kind"]: r["n"] or 0
            for r in await q("SELECT kind, SUM(count) n FROM usage WHERE day=? GROUP BY kind", (today,))
        }
        return dict(total=total, new_today=new_today, active_today=active_today, banned=banned,
                    blocked=blocked, usage=usage, usage_today=usage_today)
