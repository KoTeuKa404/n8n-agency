from __future__ import annotations

import csv
import io
import json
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
    bind_plan_item_to_post,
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
from utils.formatting import plan_item_preview, post_preview, queue_item

router = Router()


async def _safe_edit(message: Message, text: str, **kwargs) -> None:
    try:
        await message.edit_text(text, **kwargs)
    except TelegramBadRequest:
        await message.answer(text, **kwargs)


async def _run_ai_with_status(wait_msg: Message, ai_client: AIClient, work: Callable[[], Awaitable[object]]) -> object:
    async def notify(text: str) -> None:
        await _safe_edit(wait_msg, text, reply_markup=main_menu_keyboard())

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


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🧠 Ідеї"), KeyboardButton(text="✍️ Пост")],
            [KeyboardButton(text="🧲 Заголовки"), KeyboardButton(text="🗓 План")],
            [KeyboardButton(text="🎭 Стиль"), KeyboardButton(text="🌐 Адаптація")],
            [KeyboardButton(text="🎯 Креативи")],
            [KeyboardButton(text="📋 Черга"), KeyboardButton(text="🆔 Chat ID")],
            [KeyboardButton(text="📖 Допомога"), KeyboardButton(text="🧪 Приклади")],
        ],
        resize_keyboard=True,
        input_field_placeholder="Обери дію або напиши команду",
    )


def cancel_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="❌ Скасувати")]],
        resize_keyboard=True,
        input_field_placeholder="Введи дані або скасуй дію",
    )


def help_inline_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🧠 /idea", callback_data="hint:idea"),
                InlineKeyboardButton(text="✍️ /post", callback_data="hint:post"),
            ],
            [
                InlineKeyboardButton(text="🧲 /titles", callback_data="hint:titles"),
                InlineKeyboardButton(text="🔁 /improve", callback_data="hint:improve"),
            ],
            [
                InlineKeyboardButton(text="🌐 /adapt", callback_data="hint:adapt"),
                InlineKeyboardButton(text="🎯 /creative", callback_data="hint:creative"),
            ],
            [
                InlineKeyboardButton(text="🗓 /plan", callback_data="hint:plan"),
            ],
            [
                InlineKeyboardButton(text="🎭 /style", callback_data="hint:style"),
                InlineKeyboardButton(text="📋 /queue", callback_data="hint:queue"),
            ],
            [
                InlineKeyboardButton(text="🕒 /schedule", callback_data="hint:schedule"),
                InlineKeyboardButton(text="🚀 /publish", callback_data="hint:publish"),
            ],
            [
                InlineKeyboardButton(text="🆔 /chatid", callback_data="hint:chatid"),
            ],
        ]
    )


def post_keyboard(post_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Approve", callback_data=f"approve:{post_id}"),
                InlineKeyboardButton(text="🚀 Publish", callback_data=f"publish:{post_id}"),
            ],
            [
                InlineKeyboardButton(text="🔁 Improve", callback_data=f"improve:{post_id}:better"),
                InlineKeyboardButton(text="✂️ Shorten", callback_data=f"improve:{post_id}:shorter"),
            ],
            [
                InlineKeyboardButton(text="🔥 Stronger", callback_data=f"improve:{post_id}:stronger"),
                InlineKeyboardButton(text="🎯 CTA", callback_data=f"improve:{post_id}:cta"),
            ],
            [
                InlineKeyboardButton(text="🌐 Adapt", callback_data=f"adaptpost:{post_id}"),
                InlineKeyboardButton(text="🕒 Schedule", callback_data=f"schedule:{post_id}"),
            ],
            [
                InlineKeyboardButton(text="🗑 Reject", callback_data=f"reject:{post_id}"),
            ],
        ]
    )


def schedule_quick_keyboard(post_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Сьогодні 18:00", callback_data=f"quick_schedule:{post_id}:today18"),
                InlineKeyboardButton(text="Завтра 09:00", callback_data=f"quick_schedule:{post_id}:tomorrow09"),
            ],
            [
                InlineKeyboardButton(text="Завтра 18:00", callback_data=f"quick_schedule:{post_id}:tomorrow18"),
                InlineKeyboardButton(text="Ввести вручну", callback_data=f"manual_schedule:{post_id}"),
            ],
        ]
    )


def style_keyboard(current_style: str) -> InlineKeyboardMarkup:
    rows = []
    for key, data in STYLE_PRESETS.items():
        prefix = "✅ " if key == current_style else ""
        rows.append([InlineKeyboardButton(text=f"{prefix}{data['label']}", callback_data=f"style:{key}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def plan_keyboard(plan_id: int, item_ids: list[int]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=f"✍️ Згенерувати пост: день {idx}", callback_data=f"planpost:{item_id}")]
            for idx, item_id in enumerate(item_ids, start=1)]
    rows.append([InlineKeyboardButton(text="📋 Відкрити чергу", callback_data="show_queue")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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
    key = (callback.data or "").split(":", 1)[1]
    text = HINTS.get(key, "Підказку не знайдено.")
    if callback.message:
        await callback.message.answer(text, reply_markup=main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("style:"))
async def style_callback(callback: CallbackQuery, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    style = (callback.data or "").split(":", 1)[1]
    if style not in STYLE_PRESETS:
        await callback.answer("Невідомий стиль.", show_alert=True)
        return

    await set_setting(settings.db_path, "selected_style", style)
    if callback.message:
        await callback.message.answer(f"Стиль змінено на: {style_label(style)}", reply_markup=main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data == "show_queue")
async def show_queue_callback(callback: CallbackQuery, settings: Settings) -> None:
    if callback.message:
        await _send_queue(callback.message, settings)
    await callback.answer()


@router.callback_query(F.data.startswith("approve:"))
async def approve_callback(callback: CallbackQuery, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    post_id = int((callback.data or "0").split(":", 1)[1])
    ok = await set_status(settings.db_path, post_id, "approved")
    if callback.message:
        await callback.message.answer("Пост затверджено." if ok else "Пост не знайдено.", reply_markup=main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("reject:"))
async def reject_callback(callback: CallbackQuery, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    post_id = int((callback.data or "0").split(":", 1)[1])
    ok = await set_status(settings.db_path, post_id, "rejected")
    if callback.message:
        await callback.message.answer("Пост відхилено." if ok else "Пост не знайдено.", reply_markup=main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("publish:"))
async def publish_callback(callback: CallbackQuery, bot: Bot, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    post_id = int((callback.data or "0").split(":", 1)[1])
    result = await _publish_post(bot, settings, post_id)
    if callback.message:
        await callback.message.answer(result, reply_markup=main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data.startswith("improve:"))
async def improve_callback(callback: CallbackQuery, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    parts = (callback.data or "").split(":")
    if len(parts) < 3:
        await callback.answer("Невірний формат callback.", show_alert=True)
        return

    post_id = int(parts[1])
    mode = parts[2] if parts[2] in IMPROVE_MODES else "better"

    if callback.message:
        await _improve_post_response(callback.message, settings, ai_client, post_id, mode)
    await callback.answer()


@router.callback_query(F.data.startswith("adaptpost:"))
async def adapt_post_callback(callback: CallbackQuery, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    post_id = int((callback.data or "0").split(":", 1)[1])
    if callback.message:
        await _adapt_content_response(callback.message, settings, ai_client, str(post_id))
    await callback.answer()


@router.callback_query(F.data.startswith("schedule:"))
async def schedule_callback(callback: CallbackQuery, settings: Settings) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    post_id = int((callback.data or "0").split(":", 1)[1])
    post = await get_post(settings.db_path, post_id)
    if post is None:
        await callback.answer("Пост не знайдено.", show_alert=True)
        return

    if callback.message:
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

    post_id = int((callback.data or "0").split(":", 1)[1])
    await state.update_data(schedule_post_id=post_id)
    await state.set_state(ContentStates.waiting_for_schedule_datetime)
    if callback.message:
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
    post_id = int(parts[1])
    preset = parts[2]
    raw_dt = _quick_schedule_to_text(preset)

    if callback.message:
        await _schedule_post_by_text(callback.message, settings, post_id, raw_dt)
    await callback.answer()


@router.callback_query(F.data.startswith("planpost:"))
async def planpost_callback(callback: CallbackQuery, settings: Settings, ai_client: AIClient) -> None:
    if not is_admin(callback.from_user.id if callback.from_user else None, settings):
        await callback.answer("Немає доступу.", show_alert=True)
        return

    item_id = int((callback.data or "0").split(":", 1)[1])
    item = await get_plan_item(settings.db_path, item_id)
    if item is None:
        await callback.answer("Пункт плану не знайдено.", show_alert=True)
        return

    if callback.message:
        await _generate_post_from_plan_item(callback.message, settings, ai_client, item_id)
    await callback.answer()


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

    if post.status == "published":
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
    )
    if not ok:
        await _safe_edit(wait_msg, "Не вдалося оновити пост у базі.")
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
    item = await get_plan_item(settings.db_path, item_id)
    if item is None:
        await message.answer("Пункт плану не знайдено.", reply_markup=main_menu_keyboard())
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

    post_id = await create_post(
        settings.db_path,
        title=draft["title"],
        body=draft["body"],
        cta=draft["cta"],
        hashtags=draft["hashtags"],
        style=style,
    )
    await bind_plan_item_to_post(settings.db_path, item_id, post_id)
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

    await _safe_edit(wait_msg, _format_creative_package(package)[:3900])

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


def _format_adapted_content(data: dict) -> str:
    tg = data.get("telegram", {})
    ig = data.get("instagram", {})
    li = data.get("linkedin", {})
    tt = data.get("tiktok", {})
    yt = data.get("youtube_shorts", {})
    x = data.get("x_thread", {})

    lines = ["Адаптація під 6 платформ", ""]
    lines += ["Telegram", f"Заголовок: {tg.get('title') or '-'}", tg.get("post") or "-", tg.get("cta") or "", " ".join(tg.get("hashtags", [])), ""]
    lines += ["Instagram", ig.get("caption") or "-", " ".join(ig.get("hashtags", [])), ""]
    lines += ["LinkedIn", li.get("post") or "-", ""]
    lines += ["TikTok / Reels", f"Hook: {tt.get('hook') or '-'}", tt.get("script") or "-", f"Caption: {tt.get('caption') or '-'}", " ".join(tt.get("hashtags", [])), ""]
    lines += ["YouTube Shorts", f"Title: {yt.get('title') or '-'}", yt.get("script") or "-", f"Description: {yt.get('description') or '-'}", " ".join(yt.get("hashtags", [])), ""]
    lines += ["X / Twitter thread"]
    for idx, tweet in enumerate(x.get("tweets", []), start=1):
        lines.append(f"{idx}. {tweet}")
    return "\n".join(line for line in lines if line is not None)


def _format_creative_package(package: dict) -> str:
    lines = ["AI Creative Agent — рекламні креативи", ""]
    lines.append(f"Продукт: {package.get('product_summary') or '-'}")
    lines.append(f"Ціль кампанії: {package.get('campaign_goal') or '-'}")
    lines.append("")

    lines.append("Аудиторії:")
    for idx, audience in enumerate(package.get("audiences", []), start=1):
        lines.append(f"{idx}. {audience.get('name') or '-'} — {audience.get('segment') or '-'}")
        pains = audience.get("pain_points", [])
        if pains:
            lines.append("   Болі: " + "; ".join(pains[:3]))
    lines.append("")

    lines.append("Креативні гіпотези:")
    for idx, creative in enumerate(package.get("creatives", [])[:8], start=1):
        lines.append(f"{idx}. {creative.get('headline') or 'Без заголовка'}")
        lines.append(f"   Аудиторія: {creative.get('audience') or '-'}")
        lines.append(f"   Гіпотеза: {creative.get('hypothesis') or '-'}")
        lines.append(f"   Angle: {creative.get('angle') or '-'}")
        lines.append(f"   CTA: {creative.get('cta') or '-'}")
        lines.append(f"   Visual: {creative.get('visual_prompt') or '-'}")
        lines.append("")

    testing_plan = package.get("testing_plan", [])
    if testing_plan:
        lines.append("План тесту:")
        for idx, step in enumerate(testing_plan[:5], start=1):
            lines.append(f"{idx}. {step}")
        lines.append("")

    if package.get("recommended_next_step"):
        lines.append("Наступний крок:")
        lines.append(package["recommended_next_step"])

    lines.append("\nПовна версія нижче у JSON/CSV файлах.")
    return "\n".join(lines)


def _creative_package_to_csv(package: dict) -> str:
    buffer = io.StringIO()
    fieldnames = [
        "audience",
        "pain",
        "hypothesis",
        "angle",
        "headline",
        "primary_text",
        "visual_prompt",
        "short_video_script",
        "cta",
        "platform",
        "risk_notes",
    ]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for creative in package.get("creatives", []):
        writer.writerow({key: creative.get(key, "") for key in fieldnames})
    return buffer.getvalue()


async def _send_queue(message: Message, settings: Settings) -> None:
    posts = await list_posts(settings.db_path, statuses=("draft", "approved", "scheduled"), limit=20)
    if not posts:
        await message.answer("Черга порожня.", reply_markup=main_menu_keyboard())
        return

    await message.answer(
        "Черга:\n\n" + "\n".join(queue_item(item, timezone_name=settings.timezone) for item in posts),
        reply_markup=main_menu_keyboard(),
    )


async def _publish_post(bot: Bot, settings: Settings, post_id: int) -> str:
    if not settings.target_channel_id:
        return "TARGET_CHANNEL_ID не заданий у .env. Додай id каналу/групи або @username."

    post = await get_post(settings.db_path, post_id)
    if post is None:
        return "Пост не знайдено."
    if post.status == "published":
        return "Пост уже був опублікований."
    if post.status == "rejected":
        return "Пост відхилений. Спочатку зміни статус або створи новий."

    await bot.send_message(settings.target_channel_id, post.telegram_text, disable_web_page_preview=True)
    await set_status(settings.db_path, post_id, "published")
    return f"Опубліковано пост #{post_id}."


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


def _command_args(text: Optional[str]) -> str:
    if not text:
        return ""
    parts = text.split(maxsplit=1)
    return parts[1].strip() if len(parts) > 1 else ""


def _parse_id_arg(text: Optional[str]) -> Optional[int]:
    args = _command_args(text)
    if not args:
        return None
    first = args.split(maxsplit=1)[0]
    try:
        return int(first)
    except ValueError:
        return None


def _parse_improve_args(text: Optional[str]) -> tuple[Optional[int], str]:
    args = _command_args(text)
    if not args:
        return None, "better"
    parts = args.split(maxsplit=1)
    try:
        post_id = int(parts[0])
    except ValueError:
        return None, "better"
    mode = parts[1].strip().lower() if len(parts) > 1 else "better"
    if mode not in IMPROVE_MODES:
        mode = "better"
    return post_id, mode


def _parse_schedule_args(args: str) -> tuple[Optional[int], str]:
    if not args:
        return None, ""
    parts = args.split(maxsplit=1)
    try:
        post_id = int(parts[0])
    except ValueError:
        return None, ""
    return post_id, parts[1].strip() if len(parts) > 1 else ""


def _quick_schedule_to_text(preset: str) -> str:
    if preset == "today18":
        return "18:00"
    if preset == "tomorrow09":
        return "завтра 09:00"
    if preset == "tomorrow18":
        return "завтра 18:00"
    return "18:00"


def _parse_local_datetime(raw: str, timezone_name: str) -> datetime:
    text = raw.strip().lower().replace(",", " ")
    tz = _tz(timezone_name)
    now = datetime.now(tz)

    if text.startswith("завтра"):
        time_part = text.replace("завтра", "", 1).strip()
        parsed_time = _parse_time(time_part or "09:00")
        return datetime.combine(now.date() + timedelta(days=1), parsed_time, tzinfo=tz)

    # HH:MM -> today, or tomorrow if this time already passed.
    try:
        parsed_time = _parse_time(text)
        candidate = datetime.combine(now.date(), parsed_time, tzinfo=tz)
        if candidate <= now:
            candidate += timedelta(days=1)
        return candidate
    except ValueError:
        pass

    formats = [
        "%Y-%m-%d %H:%M",
        "%Y.%m.%d %H:%M",
        "%d.%m.%Y %H:%M",
        "%d.%m %H:%M",
    ]
    for fmt in formats:
        try:
            parsed = datetime.strptime(text, fmt)
            if fmt == "%d.%m %H:%M":
                parsed = parsed.replace(year=now.year)
                candidate = parsed.replace(tzinfo=tz)
                if candidate <= now:
                    candidate = candidate.replace(year=now.year + 1)
                return candidate
            return parsed.replace(tzinfo=tz)
        except ValueError:
            continue

    raise ValueError(
        "Не зміг розпізнати дату/час.\n\n"
        "Формати:\n"
        "2026-06-23 18:00\n"
        "23.06 18:00\n"
        "18:00\n"
        "завтра 09:00"
    )


def _parse_time(raw: str) -> time:
    text = raw.strip().replace(".", ":")
    for fmt in ("%H:%M", "%H"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    raise ValueError("Invalid time")


def _tz(timezone_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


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

    return f"{prefix}\n\nТехнічна помилка: {error_text[:1200]}"
