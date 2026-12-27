import csv
import io

from utils.safety import safe_csv_cell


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
        writer.writerow({key: safe_csv_cell(creative.get(key, "")) for key in fieldnames})
    return buffer.getvalue()
