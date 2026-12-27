from datetime import datetime, time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from services.content_generator import IMPROVE_MODES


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
        return _positive_id(first)
    except ValueError:
        return None


def _parse_improve_args(text: Optional[str]) -> tuple[Optional[int], str]:
    args = _command_args(text)
    if not args:
        return None, "better"
    parts = args.split(maxsplit=1)
    try:
        post_id = _positive_id(parts[0])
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
        post_id = _positive_id(parts[0])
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


def _positive_id(value: str) -> int:
    if not value.isascii() or not value.isdigit() or len(value) > 19:
        raise ValueError("Invalid ID")
    result = int(value)
    if not 0 < result <= 9223372036854775807:
        raise ValueError("Invalid ID")
    return result


def parse_callback_id(data: str | None, *, fields: int = 2) -> int | None:
    parts = (data or "").split(":")
    if len(parts) != fields:
        return None
    try:
        return _positive_id(parts[1])
    except ValueError:
        return None
