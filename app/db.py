from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

import aiosqlite


@dataclass(slots=True)
class ContentPost:
    id: int
    title: str
    body: str
    cta: str
    hashtags: str
    status: str
    created_at: str
    scheduled_at: str = ""
    style: str = "expert"

    @property
    def telegram_text(self) -> str:
        parts = [self.title.strip(), "", self.body.strip()]
        if self.cta.strip():
            parts.extend(["", self.cta.strip()])
        if self.hashtags.strip():
            parts.extend(["", self.hashtags.strip()])
        return "\n".join(parts).strip()


@dataclass(slots=True)
class PlanItem:
    id: int
    plan_id: int
    day_number: int
    title: str
    angle: str
    content_format: str
    cta: str
    created_at: str
    post_id: Optional[int] = None

    @property
    def topic_for_post(self) -> str:
        parts = [
            f"{self.title}",
            f"Angle: {self.angle}",
            f"Format: {self.content_format}",
        ]
        if self.cta:
            parts.append(f"CTA: {self.cta}")
        return "\n".join(parts)


CREATE_POSTS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    cta TEXT NOT NULL DEFAULT '',
    hashtags TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL,
    scheduled_at TEXT NOT NULL DEFAULT '',
    style TEXT NOT NULL DEFAULT 'expert'
);
"""

CREATE_PLANS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS content_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    style TEXT NOT NULL DEFAULT 'expert',
    created_at TEXT NOT NULL
);
"""

CREATE_PLAN_ITEMS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS content_plan_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL,
    day_number INTEGER NOT NULL,
    title TEXT NOT NULL,
    angle TEXT NOT NULL DEFAULT '',
    content_format TEXT NOT NULL DEFAULT '',
    cta TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    post_id INTEGER,
    FOREIGN KEY(plan_id) REFERENCES content_plans(id),
    FOREIGN KEY(post_id) REFERENCES posts(id)
);
"""

CREATE_SETTINGS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS bot_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

VALID_STATUSES = {"draft", "approved", "scheduled", "published", "rejected", "publishing", "publish_unknown"}


async def init_db(db_path: str) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute(CREATE_POSTS_TABLE_SQL)
        await db.execute(CREATE_PLANS_TABLE_SQL)
        await db.execute(CREATE_PLAN_ITEMS_TABLE_SQL)
        await db.execute(CREATE_SETTINGS_TABLE_SQL)
        await _ensure_column(db, "posts", "scheduled_at", "TEXT NOT NULL DEFAULT ''")
        await _ensure_column(db, "posts", "style", "TEXT NOT NULL DEFAULT 'expert'")
        await db.execute("INSERT OR IGNORE INTO bot_settings(key, value) VALUES ('selected_style', 'expert')")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_posts_schedule ON posts(status, scheduled_at)")
        await db.commit()


async def _ensure_column(db: aiosqlite.Connection, table: str, column: str, definition: str) -> None:
    cursor = await db.execute(f"PRAGMA table_info({table})")
    rows = await cursor.fetchall()
    existing = {row[1] for row in rows}
    if column not in existing:
        await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


async def create_post(
    db_path: str,
    title: str,
    body: str,
    cta: str = "",
    hashtags: Iterable[str] | str = "",
    *,
    style: str = "expert",
    scheduled_at: str = "",
) -> int:
    if isinstance(hashtags, str):
        hashtags_text = hashtags
    else:
        hashtags_text = " ".join(tag.strip() for tag in hashtags if tag.strip())

    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            """
            INSERT INTO posts(title, body, cta, hashtags, status, created_at, scheduled_at, style)
            VALUES (?, ?, ?, ?, 'draft', ?, ?, ?)
            """,
            (title.strip(), body.strip(), cta.strip(), hashtags_text.strip(), now, scheduled_at.strip(), style.strip()),
        )
        await db.commit()
        return int(cursor.lastrowid)


async def get_post(db_path: str, post_id: int) -> Optional[ContentPost]:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM posts WHERE id = ?", (post_id,))
        row = await cursor.fetchone()
        if row is None:
            return None
        data = dict(row)
        data.setdefault("scheduled_at", "")
        data.setdefault("style", "expert")
        return ContentPost(**data)


async def list_posts(
    db_path: str,
    statuses: Iterable[str] = ("draft", "approved", "scheduled"),
    limit: int = 10,
) -> List[ContentPost]:
    status_list = [s for s in statuses if s in VALID_STATUSES]
    if not status_list:
        status_list = ["draft", "approved", "scheduled"]

    placeholders = ",".join("?" for _ in status_list)
    query = f"SELECT * FROM posts WHERE status IN ({placeholders}) ORDER BY id DESC LIMIT ?"

    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(query, (*status_list, limit))
        rows = await cursor.fetchall()
        posts: List[ContentPost] = []
        for row in rows:
            data = dict(row)
            data.setdefault("scheduled_at", "")
            data.setdefault("style", "expert")
            posts.append(ContentPost(**data))
        return posts


async def set_status(db_path: str, post_id: int, status: str) -> bool:
    if status not in {"draft", "approved", "rejected"}:
        raise ValueError(f"Invalid status: {status}")

    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute("UPDATE posts SET status = ?, scheduled_at = '' WHERE id = ? AND status IN ('draft', 'approved', 'scheduled')", (status, post_id))
        await db.commit()
        return cursor.rowcount > 0


async def schedule_post(db_path: str, post_id: int, scheduled_at_utc: str) -> bool:
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            "UPDATE posts SET status = 'scheduled', scheduled_at = ? WHERE id = ? AND status IN ('draft', 'approved', 'scheduled')",
            (scheduled_at_utc, post_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def list_due_scheduled_posts(db_path: str, now_utc_iso: str, limit: int = 10) -> List[ContentPost]:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            """
            SELECT * FROM posts
            WHERE status = 'scheduled'
              AND scheduled_at != ''
              AND scheduled_at <= ?
            ORDER BY scheduled_at ASC
            LIMIT ?
            """,
            (now_utc_iso, limit),
        )
        rows = await cursor.fetchall()
        return [ContentPost(**dict(row)) for row in rows]


async def get_setting(db_path: str, key: str, default: str = "") -> str:
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute("SELECT value FROM bot_settings WHERE key = ?", (key,))
        row = await cursor.fetchone()
        if row is None:
            return default
        return str(row[0])


async def set_setting(db_path: str, key: str, value: str) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "INSERT INTO bot_settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await db.commit()


async def create_plan(db_path: str, topic: str, style: str, items: List[Dict[str, Any]]) -> int:
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            "INSERT INTO content_plans(topic, style, created_at) VALUES (?, ?, ?)",
            (topic.strip(), style.strip(), now),
        )
        plan_id = int(cursor.lastrowid)
        for index, item in enumerate(items, start=1):
            await db.execute(
                """
                INSERT INTO content_plan_items(plan_id, day_number, title, angle, content_format, cta, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan_id,
                    int(item.get("day", index) or index),
                    str(item.get("title", "")).strip(),
                    str(item.get("angle", "")).strip(),
                    str(item.get("format", item.get("content_format", ""))).strip(),
                    str(item.get("cta", "")).strip(),
                    now,
                ),
            )
        await db.commit()
        return plan_id


async def list_plan_items(db_path: str, plan_id: int) -> List[PlanItem]:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM content_plan_items WHERE plan_id = ? ORDER BY day_number ASC, id ASC",
            (plan_id,),
        )
        rows = await cursor.fetchall()
        return [PlanItem(**dict(row)) for row in rows]


async def get_plan_item(db_path: str, item_id: int) -> Optional[PlanItem]:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM content_plan_items WHERE id = ?", (item_id,))
        row = await cursor.fetchone()
        if row is None:
            return None
        return PlanItem(**dict(row))


async def bind_plan_item_to_post(db_path: str, item_id: int, post_id: int) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute("UPDATE content_plan_items SET post_id = ? WHERE id = ?", (post_id, item_id))
        await db.commit()


async def update_post_content(
    db_path: str,
    post_id: int,
    *,
    title: str,
    body: str,
    cta: str = "",
    hashtags: Iterable[str] | str = "",
    style: Optional[str] = None,
    expected: Optional[ContentPost] = None,
) -> bool:
    if isinstance(hashtags, str):
        hashtags_text = hashtags
    else:
        hashtags_text = " ".join(tag.strip() for tag in hashtags if tag.strip())

    if expected is not None and expected.id != post_id:
        return False
    guard = ""
    params = ()
    if expected is not None:
        guard = " AND title = ? AND body = ? AND cta = ? AND hashtags = ? AND style = ? AND status = ? AND scheduled_at = ?"
        params = (expected.title, expected.body, expected.cta, expected.hashtags, expected.style, expected.status, expected.scheduled_at)
    async with aiosqlite.connect(db_path) as db:
        if style is None:
            cursor = await db.execute(
                """
                UPDATE posts
                SET title = ?, body = ?, cta = ?, hashtags = ?
                WHERE id = ? AND status IN ('draft', 'approved', 'scheduled')
                """ + guard,
                (title.strip(), body.strip(), cta.strip(), hashtags_text.strip(), post_id) + params,
            )
        else:
            cursor = await db.execute(
                """
                UPDATE posts
                SET title = ?, body = ?, cta = ?, hashtags = ?, style = ?
                WHERE id = ? AND status IN ('draft', 'approved', 'scheduled')
                """ + guard,
                (title.strip(), body.strip(), cta.strip(), hashtags_text.strip(), style.strip(), post_id) + params,
            )
        await db.commit()
        return cursor.rowcount > 0

async def claim_publication(db_path: str, post_id: int, *, scheduled_only: bool = False, now: str = "") -> Optional[ContentPost]:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        if scheduled_only:
            cursor = await db.execute("UPDATE posts SET status = 'publishing' WHERE id = ? AND status = 'scheduled' AND scheduled_at != '' AND scheduled_at <= ?", (post_id, now))
        else:
            cursor = await db.execute("UPDATE posts SET status = 'publishing' WHERE id = ? AND status IN ('draft', 'approved', 'scheduled')", (post_id,))
        if cursor.rowcount != 1:
            return None
        cursor = await db.execute("SELECT * FROM posts WHERE id = ?", (post_id,))
        row = await cursor.fetchone()
        await db.commit()
        return ContentPost(**dict(row))


async def finish_publication(db_path: str, post_id: int, *, success: bool) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute("UPDATE posts SET status = ? WHERE id = ? AND status = 'publishing'", ("published" if success else "publish_unknown", post_id))
        await db.commit()

async def resolve_unknown_publication(db_path: str, post_id: int, *, delivered: bool) -> bool:
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            "UPDATE posts SET status = ?, scheduled_at = '' WHERE id = ? AND status = 'publish_unknown'",
            ("published" if delivered else "approved", post_id),
        )
        await db.commit()
        return cursor.rowcount == 1

async def release_oversized_publication(db_path: str, post_id: int) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute("UPDATE posts SET status = 'approved', scheduled_at = '' WHERE id = ? AND status = 'publishing'", (post_id,))
        await db.commit()


async def create_plan_post_once(db_path: str, item_id: int, *, title: str, body: str, cta: str = "", hashtags: Iterable[str] | str = "", style: str = "expert") -> Optional[int]:
    hashtags_text = hashtags if isinstance(hashtags, str) else " ".join(tag.strip() for tag in hashtags if tag.strip())
    async with aiosqlite.connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        cursor = await db.execute("SELECT post_id FROM content_plan_items WHERE id = ?", (item_id,))
        row = await cursor.fetchone()
        if row is None:
            return None
        if row[0] is not None:
            return int(row[0])
        cursor = await db.execute(
            "INSERT INTO posts(title, body, cta, hashtags, status, created_at, style) VALUES (?, ?, ?, ?, 'draft', ?, ?)",
            (title.strip(), body.strip(), cta.strip(), hashtags_text.strip(), datetime.now(timezone.utc).isoformat(), style.strip()),
        )
        post_id = int(cursor.lastrowid)
        await db.execute("UPDATE content_plan_items SET post_id = ? WHERE id = ?", (post_id, item_id))
        await db.commit()
        return post_id
