def safe_csv_cell(value: object) -> str:
    text = "" if value is None else str(value)
    if text.startswith(("\t", "\r", "\n")) or text.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + text
    return text


def telegram_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def split_telegram_text(text: str, limit: int = 4000) -> list[str]:
    if limit < 2:
        raise ValueError("limit must be at least 2")
    chunks = []
    start = 0
    units = 0
    for index, char in enumerate(text):
        size = 2 if ord(char) > 0xFFFF else 1
        if units + size > limit:
            chunks.append(text[start:index])
            start = index
            units = 0
        units += size
    if start < len(text):
        chunks.append(text[start:])
    return chunks
