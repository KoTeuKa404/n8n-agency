from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from db import ContentPost, PlanItem
from services.content_generator import style_label


def post_preview(post: ContentPost, *, timezone_name: str = "Europe/Kyiv") -> str:
    scheduled_line = ""
    if post.scheduled_at:
        scheduled_line = f"\nScheduled: {_format_dt(post.scheduled_at, timezone_name)}"
    return (
        f"Post #{post.id}\n"
        f"Status: {post.status}\n"
        f"Style: {style_label(post.style)}"
        f"{scheduled_line}\n\n"
        f"{post.telegram_text}"
    )


def queue_item(post: ContentPost, *, timezone_name: str = "Europe/Kyiv") -> str:
    title = post.title.replace("\n", " ").strip()
    if len(title) > 70:
        title = title[:67] + "..."
    suffix = ""
    if post.scheduled_at:
        suffix = f" → {_format_dt(post.scheduled_at, timezone_name)}"
    return f"#{post.id} [{post.status}] {title}{suffix}"


def plan_item_preview(item: PlanItem) -> str:
    return (
        f"День {item.day_number}. {item.title}\n"
        f"Формат: {item.content_format or '-'}\n"
        f"Angle: {item.angle or '-'}\n"
        f"CTA: {item.cta or '-'}"
    )


def _format_dt(value: str, timezone_name: str) -> str:
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(ZoneInfo(timezone_name)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return value
