from __future__ import annotations

import json
import asyncio
from datetime import datetime, time, timedelta, timezone
from typing import Awaitable, Callable, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from config import Settings
from db import (
    create_plan_post_once,
    resolve_unknown_publication,
    create_plan,
    create_post,
    get_plan_item,
    get_post,
    get_setting,
    list_plan_items,
    list_posts,
    schedule_post,
    set_setting,
    set_status,
    update_post_content,
)
from services.ai_client import AIClient, AIClientError
from services.publisher import publish_once
from services.content_generator import (
    IMPROVE_MODES,
    STYLE_PRESETS,
    generate_content_plan,
    generate_ideas,
    generate_post,
    generate_titles,
    adapt_content,
    generate_ad_creatives,
    improve_mode_label,
    improve_post,
    style_label,
)
from utils.safety import split_telegram_text
from utils.content_export import _format_adapted_content, _format_creative_package, _creative_package_to_csv
from utils.formatting import plan_item_preview, post_preview, queue_item

from handlers.keyboards import (
    main_menu_keyboard,
    cancel_keyboard,
    help_inline_keyboard,
    post_keyboard,
    schedule_quick_keyboard,
    style_keyboard,
    plan_keyboard,
)

from utils.command_parsing import (
    parse_callback_id,
    _command_args,
    _parse_id_arg,
    _parse_improve_args,
    _parse_schedule_args,
    _quick_schedule_to_text,
    _parse_local_datetime,
    _parse_time,
    _tz,
)

router = Router()
_ai_slots = asyncio.Semaphore(2)
_active_plan_items: set[tuple[str, int]] = set()


async def _safe_edit(message: Message, text: str, **kwargs) -> None:
    chunks = split_telegram_text(text) or ["—"]
    edit_kwargs = dict(kwargs)
    if isinstance(edit_kwargs.get("reply_markup"), ReplyKeyboardMarkup):
        edit_kwargs.pop("reply_markup")
    try:
        await message.edit_text(chunks[0], **edit_kwargs)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            await message.answer(chunks[0], **kwargs)
    for chunk in chunks[1:]:
        await message.answer(chunk, **kwargs)


async def _run_ai_with_status(wait_msg: Message, ai_client: AIClient, work: Callable[[], Awaitable[object]]) -> object:
    async def notify(text: str) -> None:
        await _safe_edit(wait_msg, text, reply_markup=main_menu_keyboard())

    if _ai_slots.locked():
        raise AIClientError("AI is busy; retry later")
    async with _ai_slots:
        async with ai_client.status_notifications(notify):
            return await work()


class ContentStates(StatesGroup):
    waiting_for_idea_topic = State()
    waiting_for_post_topic = State()
    waiting_for_titles_topic = State()
    waiting_for_plan_topic = State()
    waiting_for_adapt_source = State()
    waiting_for_creative_brief = State()
    waiting_for_schedule_datetime = State()


HELP_TEXT = (
    "AI Content Bot — панель керування контентом.\n\n"
    "Команди:\n"
    "/idea тема — згенерувати 10 ідей для постів\n"
    "/post тема — згенерувати Telegram-пост і додати його в чергу\n"
    "/titles тема — згенерувати 10 заголовків окремо\n"
    "/improve id режим — покращити існуючий пост\n"
    "/adapt id або текст — адаптувати контент під 6 платформ\n"
    "/plan тема — згенерувати контент-план на 7 днів\n"
    "/style — вибрати стиль генерації\n"
    "/queue — показати чергу draft/approved/scheduled\n"
    "/schedule id YYYY-MM-DD HH:MM — запланувати пост\n"
    "/scheduled — показати тільки заплановані пости\n"
    "/publish id — опублікувати пост у TARGET_CHANNEL_ID\n"
    "/reject id — відхилити пост\n"
    "/publication_issues — проблемні публікації\n"
    "/resolve_publication — ручне підтвердження результату\n"
    "/chatid — показати id поточного чату\n"
    "/examples — готові приклади\n"
    "/menu — повернути панель кнопок\n"
    "/cancel — скасувати поточну дію\n\n"
    "Найзручніше: користуйся кнопками знизу."
)

EXAMPLES_TEXT = (
    "Приклади запитів:\n\n"
    "/idea AI автоматизація для малого бізнесу\n"
    "/post 5 способів використати AI в інтернет-магазині\n"
    "/titles AI автоматизація для малого бізнесу\n"
    "/improve 1 stronger\n"
    "/adapt 1\n"
    "/adapt AI автоматизація для малого бізнесу: 3 задачі, які можна делегувати вже сьогодні\n"
    "/plan Telegram-канал про AI інструменти для підприємців\n"
    "/schedule 1 2026-06-23 18:00\n"
    "/schedule 1 18:00\n\n"
    "Після генерації поста кнопки:\n"
    "✅ Approve — затвердити\n"
    "🔁 Improve — покращити\n"
    "✂️ Shorten — скоротити\n"
    "🔥 Stronger — зробити сильніше\n"
    "🎯 CTA — покращити заклик до дії\n"
    "🕒 Schedule — запланувати час\n"
    "🚀 Publish — одразу опублікувати\n"
    "🗑 Reject — відхилити\n\n"
    "Стилі:\n"
    "🎓 Експертний, 😄 Дружній, 🧲 Продаючий, 📰 Новинний, 🧠 Аналітичний\n\n"
    "Адаптація:\n"
    "/adapt 1 — взяти Post #1 і зробити версії для Telegram, Instagram, LinkedIn, TikTok/Reels, YouTube Shorts і X."
)

HINTS = {
    "idea": "🧠 /idea\n\nФормат:\n/idea тема або ніша\n\nПриклад:\n/idea AI автоматизація для малого бізнесу",
    "post": "✍️ /post\n\nФормат:\n/post тема поста\n\nПриклад:\n/post 5 способів використати AI в інтернет-магазині",
    "titles": "🧲 /titles\n\nФормат:\n/titles тема\n\nПриклад:\n/titles AI автоматизація для малого бізнесу",
    "improve": "🔁 /improve\n\nФормат:\n/improve id режим\n\nРежими: better, shorter, stronger, cta, expert\n\nПриклад:\n/improve 1 stronger",
    "adapt": "🌐 /adapt\n\nФормат:\n/adapt id поста\nабо\n/adapt текст\n\nПриклад:\n/adapt 1\n\nПовертає версії під Telegram, Instagram, LinkedIn, TikTok/Reels, YouTube Shorts і X/Twitter.",
    "plan": "🗓 /plan\n\nФормат:\n/plan тема каналу або ніша\n\nПриклад:\n/plan Telegram-канал про AI інструменти для підприємців",
    "style": "🎭 /style\n\nВибирає стиль, який буде використовуватись для /post і /plan.",
    "queue": "📋 /queue\n\nПоказує draft, approved і scheduled пости. Якщо пост запланований, показує час.",
    "schedule": "🕒 /schedule id YYYY-MM-DD HH:MM\n\nПриклад:\n/schedule 1 2026-06-23 18:00\n\nМожна також натиснути 🕒 Schedule під постом.",
    "publish": "🚀 /publish id\n\nПублікує пост у TARGET_CHANNEL_ID з .env.\n\nПриклад:\n/publish 1",
    "chatid": "🆔 /chatid\n\nПоказує id поточного чату, групи або каналу. Корисно для TARGET_CHANNEL_ID.",
}


def is_admin(user_id: int | None, settings: Settings) -> bool:
    if user_id is None:
        return False
    if not settings.admin_ids:
        return False
    return user_id in settings.admin_ids
















@router.message(Command("start"))
async def start(message: Message) -> None:
    await message.answer(
        "Привіт. Я AI Content Bot.\n\n"
        "Тепер я вмію генерувати пости, заголовки, 7-денний контент-план, адаптувати контент під 6 платформ, генерувати рекламні креативи, покращувати пости, працювати зі стилями і планувати публікації по часу.\n\n"
        "Панель кнопок увімкнена знизу.",
        reply_markup=main_menu_keyboard(),
    )
    await message.answer(HELP_TEXT, reply_markup=help_inline_keyboard())


@router.message(Command("help"))
@router.message(F.text == "📖 Допомога")
async def help_command(message: Message) -> None:
    await message.answer(HELP_TEXT, reply_markup=help_inline_keyboard())


@router.message(Command("menu"))
async def menu_command(message: Message) -> None:
    await message.answer("Панель керування увімкнена.", reply_markup=main_menu_keyboard())


@router.message(Command("examples"))
@router.message(F.text == "🧪 Приклади")
async def examples_command(message: Message) -> None:
    await message.answer(EXAMPLES_TEXT, reply_markup=main_menu_keyboard())


@router.message(Command("cancel"))
@router.message(F.text == "❌ Скасувати")
async def cancel_command(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Скасовано.", reply_markup=main_menu_keyboard())


@router.message(Command("chatid"))
@router.message(F.text == "🆔 Chat ID")
async def chat_id(message: Message) -> None:
    await message.answer(
        f"chat_id: {message.chat.id}\n"
        f"chat_type: {message.chat.type}\n"
        f"chat_title: {message.chat.title or '-'}",
        reply_markup=main_menu_keyboard(),
    )


@router.message(Command("style"))
@router.message(F.text == "🎭 Стиль")
async def style_command(message: Message, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return
    current = await _selected_style(settings)
    await message.answer(
        f"Поточний стиль: {style_label(current)}\n\nОбери стиль для наступних /post і /plan:",
        reply_markup=style_keyboard(current),
    )


@router.message(F.text == "🧠 Ідеї")
async def ask_idea_topic(message: Message, state: FSMContext, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    await state.set_state(ContentStates.waiting_for_idea_topic)
    await message.answer(
        "Напиши тему або нішу для генерації ідей.\n\nНаприклад: AI автоматизація для малого бізнесу",
        reply_markup=cancel_keyboard(),
    )


@router.message(F.text == "✍️ Пост")
async def ask_post_topic(message: Message, state: FSMContext, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    style = await _selected_style(settings)
    await state.set_state(ContentStates.waiting_for_post_topic)
    await message.answer(
        f"Поточний стиль: {style_label(style)}\n\n"
        "Напиши тему для Telegram-поста.\n\nНаприклад: 5 способів використати AI в інтернет-магазині",
        reply_markup=cancel_keyboard(),
    )


@router.message(F.text == "🧲 Заголовки")
async def ask_titles_topic(message: Message, state: FSMContext, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    style = await _selected_style(settings)
    await state.set_state(ContentStates.waiting_for_titles_topic)
    await message.answer(
        f"Поточний стиль: {style_label(style)}\n\n"
        "Напиши тему для генерації заголовків.\n\nНаприклад: AI автоматизація для малого бізнесу",
        reply_markup=cancel_keyboard(),
    )


@router.message(F.text == "🗓 План")
async def ask_plan_topic(message: Message, state: FSMContext, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    style = await _selected_style(settings)
    await state.set_state(ContentStates.waiting_for_plan_topic)
    await message.answer(
        f"Поточний стиль: {style_label(style)}\n\n"
        "Напиши тему/нішу для контент-плану на 7 днів.\n\n"
        "Наприклад: Telegram-канал про AI інструменти для підприємців",
        reply_markup=cancel_keyboard(),
    )


@router.message(F.text == "🌐 Адаптація")
async def ask_adapt_source(message: Message, state: FSMContext, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    style = await _selected_style(settings)
    await state.set_state(ContentStates.waiting_for_adapt_source)
    await message.answer(
        f"Поточний стиль: {style_label(style)}\n\n"
        "Надішли post id або текст для адаптації під 6 платформ.\n\n"
        "Приклади:\n"
        "1\n"
        "#1\n"
        "AI автоматизація для малого бізнесу: 3 задачі, які можна делегувати вже сьогодні",
        reply_markup=cancel_keyboard(),
    )


@router.message(F.text == "🎯 Креативи")
async def ask_creative_brief(message: Message, state: FSMContext, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    style = await _selected_style(settings)
    await state.set_state(ContentStates.waiting_for_creative_brief)
    await message.answer(
        f"Поточний стиль: {style_label(style)}\n\n"
        "Напиши продукт/оффер для генерації рекламних креативів.\n\n"
        "Приклад: Онлайн-курс англійської для junior Python developers",
        reply_markup=cancel_keyboard(),
    )


@router.message(Command("idea"))
async def idea(message: Message, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    niche = _command_args(message.text)
    if not niche:
        await message.answer("Напиши так:\n/idea AI автоматизація для малого бізнесу", reply_markup=main_menu_keyboard())
        return

    await _generate_ideas_response(message, ai_client, niche)


@router.message(ContentStates.waiting_for_idea_topic)
async def idea_from_state(message: Message, state: FSMContext, ai_client: AIClient) -> None:
    niche = (message.text or "").strip()
    if not niche:
        await message.answer("Тема порожня. Напиши тему або натисни ❌ Скасувати.")
        return

    await state.clear()
    await _generate_ideas_response(message, ai_client, niche)


@router.message(Command("post"))
async def post(message: Message, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    topic = _command_args(message.text)
    if not topic:
        await message.answer("Напиши так:\n/post 5 способів використати AI в інтернет-магазині", reply_markup=main_menu_keyboard())
        return

    await _generate_post_response(message, settings, ai_client, topic)


@router.message(ContentStates.waiting_for_post_topic)
async def post_from_state(message: Message, state: FSMContext, settings: Settings, ai_client: AIClient) -> None:
    topic = (message.text or "").strip()
    if not topic:
        await message.answer("Тема порожня. Напиши тему або натисни ❌ Скасувати.")
        return

    await state.clear()
    await _generate_post_response(message, settings, ai_client, topic)


@router.message(Command("titles"))
async def titles_command(message: Message, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    topic = _command_args(message.text)
    if not topic:
        await message.answer("Напиши так:\n/titles AI автоматизація для малого бізнесу", reply_markup=main_menu_keyboard())
        return

    await _generate_titles_response(message, settings, ai_client, topic)


@router.message(ContentStates.waiting_for_titles_topic)
async def titles_from_state(message: Message, state: FSMContext, settings: Settings, ai_client: AIClient) -> None:
    topic = (message.text or "").strip()
    if not topic:
        await message.answer("Тема порожня. Напиши тему або натисни ❌ Скасувати.")
        return

    await state.clear()
    await _generate_titles_response(message, settings, ai_client, topic)


@router.message(Command("improve"))
async def improve_command(message: Message, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    post_id, mode = _parse_improve_args(message.text)
    if post_id is None:
        await message.answer(
            "Формат:\n/improve id режим\n\n"
            "Режими: better, shorter, stronger, cta, expert\n\n"
            "Приклад:\n/improve 1 stronger",
            reply_markup=main_menu_keyboard(),
        )
        return

    await _improve_post_response(message, settings, ai_client, post_id, mode)


@router.message(Command("plan"))
async def plan_command(message: Message, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    topic = _command_args(message.text)
    if not topic:
        await message.answer("Напиши так:\n/plan Telegram-канал про AI інструменти для підприємців", reply_markup=main_menu_keyboard())
        return

    await _generate_plan_response(message, settings, ai_client, topic)


@router.message(ContentStates.waiting_for_plan_topic)
async def plan_from_state(message: Message, state: FSMContext, settings: Settings, ai_client: AIClient) -> None:
    topic = (message.text or "").strip()
    if not topic:
        await message.answer("Тема порожня. Напиши тему або натисни ❌ Скасувати.")
        return

    await state.clear()
    await _generate_plan_response(message, settings, ai_client, topic)


@router.message(Command("adapt"))
async def adapt_command(message: Message, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    source = _command_args(message.text)
    if not source:
        await message.answer(
            "Формат:\n/adapt id поста\nабо\n/adapt текст\n\n"
            "Приклади:\n/adapt 1\n/adapt AI автоматизація для малого бізнесу",
            reply_markup=main_menu_keyboard(),
        )
        return

    await _adapt_content_response(message, settings, ai_client, source)


@router.message(ContentStates.waiting_for_adapt_source)
async def adapt_from_state(message: Message, state: FSMContext, settings: Settings, ai_client: AIClient) -> None:
    source = (message.text or "").strip()
    if not source:
        await message.answer("Текст порожній. Надішли post id або текст, або натисни ❌ Скасувати.")
        return

    await state.clear()
    await _adapt_content_response(message, settings, ai_client, source)


@router.message(Command("creative"))
async def creative_command(message: Message, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    brief = _command_args(message.text)
    if not brief:
        await message.answer(
            "Формат:\n/creative продукт або оффер\n\n"
            "Приклад:\n/creative Онлайн-курс англійської для junior Python developers",
            reply_markup=main_menu_keyboard(),
        )
        return

    await _generate_creatives_response(message, settings, ai_client, brief)


@router.message(ContentStates.waiting_for_creative_brief)
async def creative_from_state(message: Message, state: FSMContext, settings: Settings, ai_client: AIClient) -> None:
    brief = (message.text or "").strip()
    if not brief:
        await message.answer("Опис порожній. Надішли продукт/оффер або натисни ❌ Скасувати.")
        return

    await state.clear()
    await _generate_creatives_response(message, settings, ai_client, brief)


@router.message(Command("queue"))
@router.message(F.text == "📋 Черга")
async def queue(message: Message, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return
    await _send_queue(message, settings)


@router.message(Command("scheduled"))
async def scheduled_command(message: Message, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    posts = await list_posts(settings.db_path, statuses=("scheduled",), limit=20)
    if not posts:
        await message.answer("Запланованих постів немає.", reply_markup=main_menu_keyboard())
        return
    await message.answer(
        "Заплановані пости:\n\n" + "\n".join(queue_item(item, timezone_name=settings.timezone) for item in posts),
        reply_markup=main_menu_keyboard(),
    )


@router.message(Command("schedule"))
async def schedule_command(message: Message, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    args = _command_args(message.text)
    post_id, raw_dt = _parse_schedule_args(args)
    if post_id is None or not raw_dt:
        await message.answer(
            "Формат:\n/schedule id YYYY-MM-DD HH:MM\n\n"
            "Приклад:\n/schedule 1 2026-06-23 18:00\n"
            "Або коротко:\n/schedule 1 18:00",
            reply_markup=main_menu_keyboard(),
        )
        return

    await _schedule_post_by_text(message, settings, post_id, raw_dt)


@router.message(ContentStates.waiting_for_schedule_datetime)
async def schedule_from_state(message: Message, state: FSMContext, settings: Settings) -> None:
    data = await state.get_data()
    post_id = int(data.get("schedule_post_id", 0) or 0)
    raw_dt = (message.text or "").strip()

    if post_id <= 0:
        await state.clear()
        await message.answer("Не знайшов post id. Спробуй ще раз через кнопку 🕒 Schedule.", reply_markup=main_menu_keyboard())
        return

    if not raw_dt:
        await message.answer("Час порожній. Напиши дату/час або натисни ❌ Скасувати.")
        return

    await state.clear()
    await _schedule_post_by_text(message, settings, post_id, raw_dt)


@router.message(Command("publication_issues"))
async def publication_issues(message: Message, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        return
    posts = await list_posts(settings.db_path, statuses=("publishing", "publish_unknown"), limit=50)
    lines = [f"#{post.id}: {post.status}" for post in posts]
    await message.answer("\n".join(lines) if lines else "Проблемних публікацій немає.")


@router.message(Command("resolve_publication"))
async def resolve_publication(message: Message, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        return
    parts = (message.text or "").split()
    if len(parts) != 4 or not parts[1].isascii() or not parts[1].isdigit() or len(parts[1]) > 18 or parts[2] not in ("delivered", "not_delivered") or parts[3] != "confirm":
        await message.answer("Перевір канал вручну. Потім: /resolve_publication ID delivered confirm або /resolve_publication ID not_delivered confirm. Другий варіант повертає пост до approved без надсилання.")
        return
    ok = await resolve_unknown_publication(settings.db_path, int(parts[1]), delivered=parts[2] == "delivered")
    await message.answer("Статус оновлено. Повідомлення не надсилалося." if ok else "Пост не знайдено або його статус не publish_unknown.")


@router.message(Command("publish"))
async def publish_command(message: Message, bot: Bot, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    post_id = _parse_id_arg(message.text)
    if post_id is None:
        await message.answer("Напиши так:\n/publish 1", reply_markup=main_menu_keyboard())
        return

    result = await _publish_post(bot, settings, post_id)
    await message.answer(result, reply_markup=main_menu_keyboard())


@router.message(Command("reject"))
async def reject_command(message: Message, settings: Settings) -> None:
    if not is_admin(message.from_user.id if message.from_user else None, settings):
        await message.answer("Немає доступу.")
        return

    post_id = _parse_id_arg(message.text)
    if post_id is None:
        await message.answer("Напиши так:\n/reject 1", reply_markup=main_menu_keyboard())
        return

    ok = await set_status(settings.db_path, post_id, "rejected")
    await message.answer("Пост відхилено." if ok else "Пост не знайдено.", reply_markup=main_menu_keyboard())


@router.callback_query(F.data.startswith("hint:"))
async def hint_callback(callback: CallbackQuery) -> None:
    key = (callback.data or "").partition(":")[2]
    text = HINTS.get(key, "Підказку не знайдено.")
    if isinstance(callback.message, Message):
        await callback.message.answer(text, reply_markup=main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("style:"))
async def style_callback(callback: CallbackQuery, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    style = (callback.data or "").partition(":")[2]
    if style not in STYLE_PRESETS:
        await callback.answer("Невідомий стиль.", show_alert=True)
        return

    await set_setting(settings.db_path, "selected_style", style)
    if isinstance(callback.message, Message):
        await callback.message.answer(f"Стиль змінено на: {style_label(style)}", reply_markup=main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data == "show_queue")
async def show_queue_callback(callback: CallbackQuery, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return
    if isinstance(callback.message, Message):
        await _send_queue(callback.message, settings)
    await callback.answer()


@router.callback_query(F.data.startswith("approve:"))
async def approve_callback(callback: CallbackQuery, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    post_id = parse_callback_id(callback.data)
    if post_id is None:
        await callback.answer("Невірний формат callback.", show_alert=True)
        return
    ok = await set_status(settings.db_path, post_id, "approved")
    if isinstance(callback.message, Message):
        await callback.message.answer("Пост затверджено." if ok else "Пост не знайдено.", reply_markup=main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("reject:"))
async def reject_callback(callback: CallbackQuery, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    post_id = parse_callback_id(callback.data)
    if post_id is None:
        await callback.answer("Невірний формат callback.", show_alert=True)
        return
    ok = await set_status(settings.db_path, post_id, "rejected")
    if isinstance(callback.message, Message):
        await callback.message.answer("Пост відхилено." if ok else "Пост не знайдено.", reply_markup=main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("publish:"))
async def publish_callback(callback: CallbackQuery, bot: Bot, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    post_id = parse_callback_id(callback.data)
    if post_id is None:
        await callback.answer("Невірний формат callback.", show_alert=True)
        return
    if not isinstance(callback.message, Message):
        await callback.answer("Повідомлення недоступне.", show_alert=True)
        return
    await callback.answer()
    result = await _publish_post(bot, settings, post_id)
    await callback.message.answer(result, reply_markup=main_menu_keyboard())


@router.callback_query(F.data.startswith("improve:"))
async def improve_callback(callback: CallbackQuery, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    parts = (callback.data or "").split(":")
    if len(parts) != 3:
        await callback.answer("Невірний формат callback.", show_alert=True)
        return

    post_id = parse_callback_id(callback.data, fields=3)
    if post_id is None:
        await callback.answer("Невірний формат callback.", show_alert=True)
        return
    if parts[2] not in IMPROVE_MODES:
        await callback.answer("Невідомий режим.", show_alert=True)
        return
    mode = parts[2]

    await callback.answer()
    if isinstance(callback.message, Message):
        await _improve_post_response(callback.message, settings, ai_client, post_id, mode)


@router.callback_query(F.data.startswith("adaptpost:"))
async def adapt_post_callback(callback: CallbackQuery, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    post_id = parse_callback_id(callback.data)
    if post_id is None:
        await callback.answer("Невірний формат callback.", show_alert=True)
        return
    await callback.answer()
    if isinstance(callback.message, Message):
        await _adapt_content_response(callback.message, settings, ai_client, str(post_id))


@router.callback_query(F.data.startswith("schedule:"))
async def schedule_callback(callback: CallbackQuery, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    post_id = parse_callback_id(callback.data)
    if post_id is None:
        await callback.answer("Невірний формат callback.", show_alert=True)
        return
    post = await get_post(settings.db_path, post_id)
    if post is None:
        await callback.answer("Пост не знайдено.", show_alert=True)
        return

    if isinstance(callback.message, Message):
        await callback.message.answer(
            f"Обери швидкий час або введи вручну для Post #{post_id}.\n\n"
            f"Ручний формат: 2026-06-23 18:00\n"
            f"Часова зона: {settings.timezone}",
            reply_markup=schedule_quick_keyboard(post_id),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("manual_schedule:"))
async def manual_schedule_callback(callback: CallbackQuery, state: FSMContext, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    post_id = parse_callback_id(callback.data)
    if post_id is None:
        await callback.answer("Невірний формат callback.", show_alert=True)
        return
    await state.update_data(schedule_post_id=post_id)
    await state.set_state(ContentStates.waiting_for_schedule_datetime)
    if isinstance(callback.message, Message):
        await callback.message.answer(
            f"Введи дату/час для Post #{post_id}.\n\n"
            f"Приклади:\n"
            f"2026-06-23 18:00\n"
            f"23.06 18:00\n"
            f"18:00\n"
            f"завтра 09:00\n\n"
            f"Часова зона: {settings.timezone}",
            reply_markup=cancel_keyboard(),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("quick_schedule:"))
async def quick_schedule_callback(callback: CallbackQuery, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    parts = (callback.data or "").split(":")
    post_id = parse_callback_id(callback.data, fields=3)
    if post_id is None:
        await callback.answer("Невірний формат callback.", show_alert=True)
        return
    preset = parts[2]
    if preset not in ("today18", "tomorrow09", "tomorrow18"):
        await callback.answer("Невідомий час.", show_alert=True)
        return
    raw_dt = _quick_schedule_to_text(preset)

    if isinstance(callback.message, Message):
        await _schedule_post_by_text(callback.message, settings, post_id, raw_dt)
    await callback.answer()


@router.callback_query(F.data.startswith("planpost:"))
async def planpost_callback(callback: CallbackQuery, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    item_id = parse_callback_id(callback.data)
    if item_id is None:
        await callback.answer("Невірний формат callback.", show_alert=True)
        return
    item = await get_plan_item(settings.db_path, item_id)
    if item is None:
        await callback.answer("Пункт плану не знайдено.", show_alert=True)
        return

    await callback.answer()
    if isinstance(callback.message, Message):
        await _generate_post_from_plan_item(callback.message, settings, ai_client, item_id)


@router.message()
async def unknown_message(message: Message) -> None:
    if message.chat.type == "private":
        await message.answer(
            "Я не зрозумів команду. Натисни кнопку знизу або відкрий /help.",
            reply_markup=main_menu_keyboard(),
        )


async def _generate_ideas_response(message: Message, ai_client: AIClient, niche: str) -> None:
    wait_msg = await message.answer("Генерую ідеї...", reply_markup=main_menu_keyboard())
    try:
        ideas = await _run_ai_with_status(wait_msg, ai_client, lambda: generate_ideas(ai_client, niche, count=10))
    except AIClientError as exc:
        await _safe_edit(wait_msg, _ai_error_text(exc), disable_web_page_preview=True)
        return

    if not ideas:
        await _safe_edit(wait_msg, "AI не повернув ідеї. Спробуй іншу тему.")
        return

    text = "Ідеї для постів:\n\n" + "\n".join(f"{idx}. {idea}" for idx, idea in enumerate(ideas, start=1))
    await _safe_edit(wait_msg, text)


async def _generate_titles_response(message: Message, settings: Settings, ai_client: AIClient, topic: str) -> None:
    style = await _selected_style(settings)
    wait_msg = await message.answer(f"Генерую заголовки у стилі {style_label(style)}...", reply_markup=main_menu_keyboard())
    try:
        titles = await _run_ai_with_status(wait_msg, ai_client, lambda: generate_titles(ai_client, topic, style=style, count=10))
    except AIClientError as exc:
        await _safe_edit(wait_msg, _ai_error_text(exc), disable_web_page_preview=True)
        return

    if not titles:
        await _safe_edit(wait_msg, "AI не повернув заголовки. Спробуй іншу тему.")
        return

    text = (
        f"Заголовки для теми:\n{topic}\n\n"
        + "\n".join(f"{idx}. {title}" for idx, title in enumerate(titles, start=1))
        + "\n\nПорада: скопіюй найкращий заголовок і використай його як тему для /post."
    )
    await _safe_edit(wait_msg, text)


async def _generate_post_response(message: Message, settings: Settings, ai_client: AIClient, topic: str) -> None:
    style = await _selected_style(settings)
    wait_msg = await message.answer(f"Генерую пост у стилі {style_label(style)}...", reply_markup=main_menu_keyboard())
    try:
        draft = await _run_ai_with_status(wait_msg, ai_client, lambda: generate_post(ai_client, topic, style=style))
    except AIClientError as exc:
        await _safe_edit(wait_msg, _ai_error_text(exc), disable_web_page_preview=True)
        return

    if not draft["title"] or not draft["body"]:
        await _safe_edit(wait_msg, "AI повернув неповний пост. Спробуй переформулювати тему.")
        return

    post_id = await create_post(
        settings.db_path,
        title=draft["title"],
        body=draft["body"],
        cta=draft["cta"],
        hashtags=draft["hashtags"],
        style=style,
    )
    saved = await get_post(settings.db_path, post_id)
    if saved is None:
        await _safe_edit(wait_msg, "Пост згенеровано, але не вдалося прочитати його з бази.")
        return

    await _safe_edit(wait_msg, post_preview(saved, timezone_name=settings.timezone), reply_markup=post_keyboard(saved.id))


async def _improve_post_response(message: Message, settings: Settings, ai_client: AIClient, post_id: int, mode: str = "better") -> None:
    mode = mode if mode in IMPROVE_MODES else "better"
    post = await get_post(settings.db_path, post_id)
    if post is None:
        await message.answer("Пост не знайдено.", reply_markup=main_menu_keyboard())
        return

    if post.status not in ("draft", "approved", "scheduled"):
        await message.answer("Пост уже опублікований. Краще створи нову версію через /post або скопіюй текст вручну.", reply_markup=main_menu_keyboard())
        return

    style = await _selected_style(settings)
    wait_msg = await message.answer(
        f"Покращую Post #{post_id}: {improve_mode_label(mode)}...",
        reply_markup=main_menu_keyboard(),
    )
    try:
        improved = await _run_ai_with_status(wait_msg, ai_client, lambda: improve_post(
            ai_client,
            title=post.title,
            body=post.body,
            cta=post.cta,
            hashtags=post.hashtags,
            mode=mode,
            style=style,
        ))
    except AIClientError as exc:
        await _safe_edit(wait_msg, _ai_error_text(exc), disable_web_page_preview=True)
        return

    if not improved["title"] or not improved["body"]:
        await _safe_edit(wait_msg, "AI повернув неповну покращену версію. Спробуй інший режим.")
        return

    ok = await update_post_content(
        settings.db_path,
        post_id,
        title=improved["title"],
        body=improved["body"],
        cta=improved["cta"],
        hashtags=improved["hashtags"],
        style=style,
        expected=post,
    )
    if not ok:
        await _safe_edit(wait_msg, "Пост змінився або недоступний для редагування. Повтори запит.")
        return

    saved = await get_post(settings.db_path, post_id)
    if saved is None:
        await _safe_edit(wait_msg, "Пост оновлено, але не вдалося прочитати його з бази.")
        return

    await _safe_edit(wait_msg,
        f"Оновлено через режим: {improve_mode_label(mode)}\n\n" + post_preview(saved, timezone_name=settings.timezone),
        reply_markup=post_keyboard(saved.id),
    )


async def _generate_plan_response(message: Message, settings: Settings, ai_client: AIClient, topic: str) -> None:
    style = await _selected_style(settings)
    wait_msg = await message.answer(f"Генерую контент-план на 7 днів у стилі {style_label(style)}...", reply_markup=main_menu_keyboard())
    try:
        items = await _run_ai_with_status(wait_msg, ai_client, lambda: generate_content_plan(ai_client, topic, style=style, days=7))
    except AIClientError as exc:
        await _safe_edit(wait_msg, _ai_error_text(exc), disable_web_page_preview=True)
        return

    if not items:
        await _safe_edit(wait_msg, "AI не повернув план. Спробуй іншу тему.")
        return

    plan_id = await create_plan(settings.db_path, topic=topic, style=style, items=items)
    saved_items = await list_plan_items(settings.db_path, plan_id)

    lines = [f"Контент-план #{plan_id}: {topic}", f"Стиль: {style_label(style)}", ""]
    for item in saved_items:
        lines.append(
            f"День {item.day_number}. {item.title}\n"
            f"Формат: {item.content_format or '-'}\n"
            f"Angle: {item.angle or '-'}\n"
            f"CTA: {item.cta or '-'}\n"
        )
    lines.append("Натисни кнопку нижче, щоб згенерувати пост із конкретного дня плану.")

    await _safe_edit(wait_msg,
        "\n".join(lines),
        reply_markup=plan_keyboard(plan_id, [item.id for item in saved_items]),
    )


async def _generate_post_from_plan_item(message: Message, settings: Settings, ai_client: AIClient, item_id: int) -> None:
    key = (settings.db_path, item_id)
    if key in _active_plan_items:
        await message.answer("Цей пункт плану вже генерується.")
        return
    _active_plan_items.add(key)
    try:
        await _generate_plan_item_impl(message, settings, ai_client, item_id)
    finally:
        _active_plan_items.discard(key)


async def _generate_plan_item_impl(message: Message, settings: Settings, ai_client: AIClient, item_id: int) -> None:
    item = await get_plan_item(settings.db_path, item_id)
    if item is None:
        await message.answer("Пункт плану не знайдено.", reply_markup=main_menu_keyboard())
        return

    if item.post_id is not None:
        existing = await get_post(settings.db_path, item.post_id)
        if existing is not None:
            await message.answer(post_preview(existing, timezone_name=settings.timezone), reply_markup=post_keyboard(existing.id))
            return
        await message.answer("Пов’язаний пост не знайдено.")
        return

    style = await _selected_style(settings)
    wait_msg = await message.answer(f"Генерую пост з плану: день {item.day_number}...", reply_markup=main_menu_keyboard())
    try:
        draft = await _run_ai_with_status(wait_msg, ai_client, lambda: generate_post(ai_client, item.topic_for_post, style=style))
    except AIClientError as exc:
        await _safe_edit(wait_msg, _ai_error_text(exc), disable_web_page_preview=True)
        return

    if not draft["title"] or not draft["body"]:
        await _safe_edit(wait_msg, "AI повернув неповний пост. Спробуй інший пункт плану.")
        return

    post_id = await create_plan_post_once(
        settings.db_path, item_id,
        title=draft["title"],
        body=draft["body"],
        cta=draft["cta"],
        hashtags=draft["hashtags"],
        style=style,
    )
    if post_id is None:
        await _safe_edit(wait_msg, "Пункт плану більше недоступний.")
        return
    saved = await get_post(settings.db_path, post_id)
    if saved is None:
        await _safe_edit(wait_msg, "Пост згенеровано, але не вдалося прочитати його з бази.")
        return

    await _safe_edit(wait_msg,
        f"Пост створено з пункту плану:\n\n{plan_item_preview(item)}\n\n" + post_preview(saved, timezone_name=settings.timezone),
        reply_markup=post_keyboard(saved.id),
    )


async def _adapt_content_response(message: Message, settings: Settings, ai_client: AIClient, source: str) -> None:
    style = await _selected_style(settings)
    source_text = source.strip()

    if source_text.lstrip("#").isdigit():
        post = await get_post(settings.db_path, int(source_text.lstrip("#")))
        if post is None:
            await message.answer("Пост не знайдено для адаптації.", reply_markup=main_menu_keyboard())
            return
        source_text = post.telegram_text

    wait_msg = await message.answer(f"Адаптую контент під 6 платформ у стилі {style_label(style)}...", reply_markup=main_menu_keyboard())
    try:
        adapted = await _run_ai_with_status(wait_msg, ai_client, lambda: adapt_content(ai_client, source_text, style=style))
    except AIClientError as exc:
        await _safe_edit(wait_msg, _ai_error_text(exc), disable_web_page_preview=True)
        return

    text = _format_adapted_content(adapted)
    await _safe_edit(wait_msg, text[:3900])


async def _generate_creatives_response(message: Message, settings: Settings, ai_client: AIClient, brief: str) -> None:
    style = await _selected_style(settings)
    wait_msg = await message.answer(f"Генерую рекламні креативи у стилі {style_label(style)}...", reply_markup=main_menu_keyboard())
    try:
        package = await _run_ai_with_status(wait_msg, ai_client, lambda: generate_ad_creatives(ai_client, brief, style=style, audience_count=2, creatives_per_audience=1))
    except AIClientError as exc:
        await _safe_edit(wait_msg, _ai_error_text(exc), disable_web_page_preview=True)
        return

    if not package.get("creatives"):
        await _safe_edit(wait_msg, "AI не повернув креативи. Спробуй описати продукт/оффер конкретніше.")
        return

    await _safe_edit(wait_msg, _format_creative_package(package))

    json_bytes = json.dumps(package, ensure_ascii=False, indent=2).encode("utf-8")
    csv_bytes = _creative_package_to_csv(package).encode("utf-8-sig")

    await message.answer_document(
        BufferedInputFile(json_bytes, filename="creative_campaign.json"),
        caption="JSON export для портфоліо/інтеграції.",
        reply_markup=main_menu_keyboard(),
    )
    await message.answer_document(
        BufferedInputFile(csv_bytes, filename="creative_campaign.csv"),
        caption="CSV export: можна відкривати в Excel/Google Sheets або передавати в ad workflow.",
        reply_markup=main_menu_keyboard(),
    )








async def _send_queue(message: Message, settings: Settings) -> None:
    posts = await list_posts(settings.db_path, statuses=("draft", "approved", "scheduled"), limit=20)
    if not posts:
        await message.answer("Черга порожня.", reply_markup=main_menu_keyboard())
        return

    for chunk in split_telegram_text("Черга:\n\n" + "\n".join(queue_item(item, timezone_name=settings.timezone) for item in posts)):
        await message.answer(chunk, reply_markup=main_menu_keyboard())


async def _publish_post(bot: Bot, settings: Settings, post_id: int) -> str:
    if not settings.target_channel_id:
        return "TARGET_CHANNEL_ID не заданий у .env. Додай id каналу/групи або @username."

    post = await get_post(settings.db_path, post_id)
    if post is None:
        return "Пост не знайдено."
    if post.status == "published":
        return "Пост уже був опублікований."
    if post.status == "rejected":
        return "Пост відхилений. Створи новий пост."

    result = await publish_once(bot, settings, post_id)
    if result == "published":
        return f"Опубліковано пост #{post_id}."
    if result == "too_long":
        return "Пост перевищує ліміт Telegram (4096). Скороти його перед публікацією."
    if result == "unknown":
        return "Результат публікації невідомий. Перевір канал вручну; автоматичного повтору не буде."
    return "Пост недоступний для публікації або вже обробляється."


async def _schedule_post_by_text(message: Message, settings: Settings, post_id: int, raw_dt: str) -> None:
    post = await get_post(settings.db_path, post_id)
    if post is None:
        await message.answer("Пост не знайдено.", reply_markup=main_menu_keyboard())
        return

    try:
        local_dt = _parse_local_datetime(raw_dt, settings.timezone)
    except ValueError as exc:
        await message.answer(str(exc), reply_markup=main_menu_keyboard())
        return

    now_local = datetime.now(_tz(settings.timezone))
    if local_dt <= now_local:
        await message.answer("Час уже минув. Вкажи майбутній час.", reply_markup=main_menu_keyboard())
        return

    utc_dt = local_dt.astimezone(timezone.utc)
    ok = await schedule_post(settings.db_path, post_id, utc_dt.isoformat())
    if not ok:
        await message.answer("Не вдалося запланувати пост.", reply_markup=main_menu_keyboard())
        return

    warn = ""
    if not settings.target_channel_id:
        warn = "\n\nУвага: TARGET_CHANNEL_ID порожній, тому автопублікація не спрацює, поки не додаси канал/групу в .env."

    await message.answer(
        f"Post #{post_id} заплановано на {local_dt.strftime('%Y-%m-%d %H:%M')} ({settings.timezone}).{warn}",
        reply_markup=main_menu_keyboard(),
    )


async def _selected_style(settings: Settings) -> str:
    style = await get_setting(settings.db_path, "selected_style", "expert")
    return style if style in STYLE_PRESETS else "expert"


















def _ai_error_text(exc: Exception) -> str:
    error_text = str(exc)
    lowered = error_text.lower()

    if "invalid json" in lowered or "json" in lowered:
        prefix = (
            "AI повернув некоректний або обрізаний JSON. "
            "Я вже зробив повторну спробу repair, але відповідь все ще не зібралась нормально. "
            "Спробуй коротший brief або повтори запит."
        )
    elif "429" in lowered or "quota" in lowered or "resource_exhausted" in lowered:
        prefix = "API вперся в quota/rate limit. Спробуй пізніше або перемкни модель/ключ."
    elif "503" in lowered or "unavailable" in lowered or "high demand" in lowered:
        prefix = "AI-модель зараз перевантажена або тимчасово недоступна. Спробуй ще раз через хвилину."
    else:
        prefix = "AI-запит не вдався."

    return prefix
