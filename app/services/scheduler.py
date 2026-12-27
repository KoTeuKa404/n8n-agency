from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from aiogram import Bot

from config import Settings
from db import list_due_scheduled_posts, set_status

logger = logging.getLogger(__name__)


async def scheduled_publisher_loop(bot: Bot, settings: Settings) -> None:
    if not settings.target_channel_id:
        logger.info("Scheduled publisher disabled: TARGET_CHANNEL_ID is empty")
        return

    interval = max(10, int(settings.scheduler_check_seconds))
    logger.info("Scheduled publisher started, check interval=%ss", interval)

    while True:
        try:
            now = datetime.now(timezone.utc).isoformat()
            due_posts = await list_due_scheduled_posts(settings.db_path, now_utc_iso=now, limit=10)
            for post in due_posts:
                try:
                    await bot.send_message(settings.target_channel_id, post.telegram_text, disable_web_page_preview=True)
                    await set_status(settings.db_path, post.id, "published")
                    logger.info("Scheduled post #%s published", post.id)
                except Exception:
                    logger.exception("Failed to publish scheduled post #%s", post.id)
        except Exception:
            logger.exception("Scheduled publisher loop error")

        await asyncio.sleep(interval)
