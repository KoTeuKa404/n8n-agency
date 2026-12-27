import asyncio
import logging

from db import claim_publication, finish_publication, release_oversized_publication
from utils.safety import telegram_length

logger = logging.getLogger(__name__)


async def publish_once(bot, settings, post_id, *, scheduled_only=False, now=""):
    post = await claim_publication(settings.db_path, post_id, scheduled_only=scheduled_only, now=now)
    if post is None:
        return "unavailable"
    if telegram_length(post.telegram_text) > 4096:
        await release_oversized_publication(settings.db_path, post_id)
        logger.warning("Post %s exceeds Telegram length limit; returned to approved", post_id)
        return "too_long"
    try:
        await bot.send_message(settings.target_channel_id, post.telegram_text, disable_web_page_preview=True)
    except asyncio.CancelledError:
        await finish_publication(settings.db_path, post_id, success=False)
        raise
    except Exception:
        await finish_publication(settings.db_path, post_id, success=False)
        logger.warning("Publication outcome uncertain for post %s; manual review required", post_id)
        return "unknown"
    await finish_publication(settings.db_path, post_id, success=True)
    return "published"
