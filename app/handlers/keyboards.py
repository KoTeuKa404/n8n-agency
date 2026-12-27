from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup
from services.content_generator import STYLE_PRESETS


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
