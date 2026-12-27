from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

from aiogram import Bot, Dispatcher, BaseMiddleware
from aiogram.types import BotCommand, Message, CallbackQuery

from config import get_settings
from db import init_db
from handlers.content import router as content_router
from services.ai_client import AIClient
from services.scheduler import scheduled_publisher_loop


BOT_COMMANDS = [
    BotCommand(command="start", description="Запустити бота"),
    BotCommand(command="menu", description="Показати панель кнопок"),
    BotCommand(command="help", description="Показати всі команди"),
    BotCommand(command="examples", description="Приклади запитів"),
    BotCommand(command="idea", description="Згенерувати ідеї"),
    BotCommand(command="post", description="Згенерувати пост"),
    BotCommand(command="titles", description="Згенерувати заголовки"),
    BotCommand(command="improve", description="Покращити пост"),
    BotCommand(command="adapt", description="Адаптувати контент під 6 платформ"),
    BotCommand(command="creative", description="AI-агент рекламних креативів"),
    BotCommand(command="plan", description="Контент-план на 7 днів"),
    BotCommand(command="style", description="Вибрати стиль"),
    BotCommand(command="queue", description="Показати чергу"),
    BotCommand(command="schedule", description="Запланувати пост"),
    BotCommand(command="scheduled", description="Заплановані пости"),
    BotCommand(command="publish", description="Опублікувати пост"),
    BotCommand(command="publication_issues", description="Проблемні публікації"),
    BotCommand(command="resolve_publication", description="Підтвердити результат публікації"),
    BotCommand(command="reject", description="Відхилити пост"),
    BotCommand(command="chatid", description="Показати chat_id"),
    BotCommand(command="cancel", description="Скасувати дію"),
]


class AdminOnlyMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        settings = data["settings"]
        if user is None or user.id not in settings.admin_ids:
            if isinstance(event, CallbackQuery):
                await event.answer("Access denied", show_alert=True)
            return None
        return await handler(event, data)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)

    settings = get_settings()
    await init_db(settings.db_path)

    bot = Bot(token=settings.bot_token)
    ai_client = None
    scheduler_task = None
    try:
        ai_client = AIClient(settings)
        await bot.set_my_commands(BOT_COMMANDS)
        dp = Dispatcher(settings=settings, ai_client=ai_client)
        dp.message.outer_middleware(AdminOnlyMiddleware())
        dp.callback_query.outer_middleware(AdminOnlyMiddleware())
        dp.include_router(content_router)
        await bot.delete_webhook(drop_pending_updates=True)
        scheduler_task = asyncio.create_task(scheduled_publisher_loop(bot, settings))
        await dp.start_polling(bot, close_bot_session=False)
    finally:
        try:
            if scheduler_task is not None:
                scheduler_task.cancel()
                with suppress(asyncio.CancelledError):
                    await scheduler_task
        finally:
            try:
                if ai_client is not None:
                    await ai_client.aclose()
            finally:
                await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
