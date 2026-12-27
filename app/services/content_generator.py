from __future__ import annotations

from typing import Any, Dict, List

from services.ai_client import AIClient, AIClientError


STYLE_PRESETS: Dict[str, Dict[str, str]] = {
    "expert": {
        "label": "🎓 Експертний",
        "prompt": "Expert, structured, useful, calm. Give practical insights without hype.",
    },
    "friendly": {
        "label": "😄 Дружній",
        "prompt": "Simple, friendly, warm, easy to read. Explain like to a smart beginner.",
    },
    "sales": {
        "label": "🧲 Продаючий",
        "prompt": "Marketing-focused, benefit-driven, with a strong hook and clear soft CTA. Do not be manipulative.",
    },
    "news": {
        "label": "📰 Новинний",
        "prompt": "News-like, concise, neutral, with context and implications. Avoid fake facts and exact claims.",
    },
    "analytical": {
        "label": "🧠 Аналітичний",
        "prompt": "Analytical, with causes, consequences, trade-offs and practical conclusions.",
    },
}

IMPROVE_MODES: Dict[str, Dict[str, str]] = {
    "better": {
        "label": "🔁 Покращити",
        "prompt": "Improve clarity, structure, hook, flow, and usefulness. Keep the core meaning.",
    },
    "shorter": {
        "label": "✂️ Скоротити",
        "prompt": "Make the post shorter, denser, and easier to read. Remove filler.",
    },
    "stronger": {
        "label": "🔥 Сильніше",
        "prompt": "Make the hook stronger and the message more engaging. Do not add fake claims or hype.",
    },
    "cta": {
        "label": "🎯 CTA",
        "prompt": "Improve the call to action and make the ending more natural and conversion-oriented.",
    },
    "expert": {
        "label": "🧠 Експертніше",
        "prompt": "Make the post more expert, practical, and credible. Add nuance without making it too long.",
    },
}

IDEA_SYSTEM_PROMPT = """
You are a content strategist for Telegram channels.
Return only valid JSON. No markdown. No comments.
Write in Ukrainian unless the topic is clearly in another language.
""".strip()

POST_SYSTEM_PROMPT = """
You are a Telegram copywriter.
Return only valid JSON. No markdown. No comments.
Write in Ukrainian unless the topic is clearly in another language.
Do not invent exact statistics, quotes, or facts.
Keep the post concise and structured for Telegram.
""".strip()

PLAN_SYSTEM_PROMPT = """
You are a Telegram content strategist.
Return only valid JSON. No markdown. No comments.
Write in Ukrainian unless the topic is clearly in another language.
Create practical, varied content plans that can be turned into Telegram posts.
Do not invent exact statistics, quotes, or facts.
""".strip()

TITLE_SYSTEM_PROMPT = """
You are a headline strategist for Telegram content.
Return only valid JSON. No markdown. No comments.
Write in Ukrainian unless the topic is clearly in another language.
Do not invent exact statistics, quotes, or facts.
""".strip()

IMPROVE_SYSTEM_PROMPT = """
You are a senior Telegram editor.
Return only valid JSON. No markdown. No comments.
Write in Ukrainian unless the post is clearly in another language.
Do not invent exact statistics, quotes, or facts.
Preserve the original meaning unless the requested improvement requires changing structure.
""".strip()


ADAPT_SYSTEM_PROMPT = """
You are a multi-platform content strategist.
Return only valid JSON. No markdown. No comments.
Write in Ukrainian unless the source content is clearly in another language.
Do not invent exact statistics, quotes, or fake facts.
Adapt the same idea for each platform instead of copying one text everywhere.
""".strip()


CREATIVE_SYSTEM_PROMPT = """
You are a performance marketing creative strategist.
Return only valid JSON. No markdown. No comments.
Write in Ukrainian unless the product brief is clearly in another language.
Do not invent exact statistics, fake testimonials, fake guarantees, or unverifiable claims.
Focus on practical ad hypotheses, audience segmentation, creative angles, hooks, visual prompts, scripts, and CTAs.
""".strip()


def style_label(style: str) -> str:
    return STYLE_PRESETS.get(style, STYLE_PRESETS["expert"])["label"]


def style_prompt(style: str) -> str:
    return STYLE_PRESETS.get(style, STYLE_PRESETS["expert"])["prompt"]


def improve_mode_label(mode: str) -> str:
    return IMPROVE_MODES.get(mode, IMPROVE_MODES["better"])["label"]


def improve_mode_prompt(mode: str) -> str:
    return IMPROVE_MODES.get(mode, IMPROVE_MODES["better"])["prompt"]


async def generate_ideas(ai: AIClient, niche: str, count: int = 10) -> List[str]:
    count = max(3, min(count, 20))
    prompt = f"""
Generate {count} Telegram post ideas for this topic: {niche}

Return this JSON shape exactly:
{{"ideas":["idea 1","idea 2"]}}
""".strip()

    data = await ai.chat_json(IDEA_SYSTEM_PROMPT, prompt, max_tokens=700)
    ideas = data.get("ideas", [])
    if not isinstance(ideas, list):
        return []
    return _normalize_string_list(ideas, limit=count)


async def generate_titles(ai: AIClient, topic: str, *, style: str = "expert", count: int = 10) -> List[str]:
    count = max(3, min(count, 20))
    prompt = f"""
Generate {count} strong Telegram post titles/headlines for this topic: {topic}

Style preset: {style_label(style)}
Style rules: {style_prompt(style)}

Rules:
- Make titles specific and useful.
- Avoid clickbait and fake claims.
- Keep each title under 90 characters if possible.
- Use varied angles: practical, analytical, curiosity, list, mistake, comparison.

Return this JSON shape exactly:
{{"titles":["title 1","title 2"]}}
""".strip()

    data = await ai.chat_json(TITLE_SYSTEM_PROMPT, prompt, max_tokens=700)
    titles = data.get("titles", [])
    if not isinstance(titles, list):
        return []
    return _normalize_string_list(titles, limit=count)


async def generate_post(ai: AIClient, topic: str, *, style: str = "expert") -> Dict[str, Any]:
    """Generate a Telegram post without JSON parsing.

    Normal posts are user-facing text, so JSON only makes the bot fragile when
    Gemini/local models hit quota, truncate responses, or continue from repair.
    This format is easier to parse safely and works better with local fallback.
    """
    prompt = f"""
Create one ready-to-publish Telegram post about this topic: {topic}

Style preset: {style_label(style)}
Style rules: {style_prompt(style)}

Return exactly this plain-text format, not JSON:

TITLE:
short title

POST:
main post text, 700-1200 characters, 2-4 short paragraphs

CTA:
short soft call to action

HASHTAGS:
3-6 relevant hashtags separated by spaces

Rules:
- Do NOT return JSON.
- Do NOT use markdown code fences.
- Do NOT invent exact statistics, fake quotes, or unverifiable claims.
- Keep it suitable for a Telegram channel.
""".strip()

    text = await ai.chat_text(
        "You write Telegram posts. Return plain text in the requested section format. No JSON.",
        prompt,
        max_tokens=950,
    )

    if not isinstance(text, str) or not text.strip():
        raise AIClientError("AI returned empty post")
    title = _extract_section(text, "TITLE") or topic[:90]
    body = _extract_section(text, "POST") or text
    cta = _extract_section(text, "CTA") or ""
    hashtags_raw = _extract_section(text, "HASHTAGS") or ""

    hashtags: List[str] = []
    for item in hashtags_raw.replace(",", " ").split():
        item = item.strip()
        if not item:
            continue
        if not item.startswith("#"):
            item = "#" + item
        hashtags.append(item)

    return {
        "title": title.strip()[:180],
        "body": body.strip()[:2500],
        "cta": cta.strip()[:500],
        "hashtags": hashtags[:8],
    }


async def improve_post(
    ai: AIClient,
    *,
    title: str,
    body: str,
    cta: str = "",
    hashtags: str = "",
    mode: str = "better",
    style: str = "expert",
) -> Dict[str, Any]:
    prompt = f"""
Improve this Telegram post.

Selected improvement mode: {improve_mode_label(mode)}
Improvement rules: {improve_mode_prompt(mode)}

Target style preset: {style_label(style)}
Target style rules: {style_prompt(style)}

Current post:
TITLE: {title}
BODY: {body}
CTA: {cta}
HASHTAGS: {hashtags}

Rules:
- Keep it suitable for Telegram.
- No fake numbers, fake quotes, or fake claims.
- Keep the improved post concise.
- If hashtags are already good, keep or slightly improve them.

Return this JSON shape exactly:
{{"title":"improved title","body":"improved body","cta":"improved cta","hashtags":["#tag1","#tag2"]}}
""".strip()

    data = await ai.chat_json(IMPROVE_SYSTEM_PROMPT, prompt, max_tokens=950)
    result = _normalize_post_data(data)
    if not result["body"]:
        raise AIClientError("AI returned no valid post body")
    return result


async def generate_content_plan(ai: AIClient, topic: str, *, style: str = "expert", days: int = 7) -> List[Dict[str, Any]]:
    days = max(3, min(days, 30))
    prompt = f"""
Create a {days}-day Telegram content plan for this topic: {topic}

Style preset: {style_label(style)}
Style rules: {style_prompt(style)}

For each day, provide:
- day: number
- title: short post title/topic
- angle: what perspective the post should use
- format: one of [tips, checklist, mini-story, analysis, comparison, case, myth-busting, news-comment]
- cta: soft call to action

Make the plan varied. Do not repeat the same format too often.

Return this JSON shape exactly:
{{"items":[{{"day":1,"title":"...","angle":"...","format":"tips","cta":"..."}}]}}
""".strip()

    data = await ai.chat_json(PLAN_SYSTEM_PROMPT, prompt, max_tokens=1400)
    raw_items = data.get("items", [])
    if not isinstance(raw_items, list):
        return []

    items: List[Dict[str, Any]] = []
    for raw in raw_items[:days * 3]:
        if not isinstance(raw, dict):
            continue
        title = _text(raw.get("title", ""))
        if not title:
            continue
        items.append(
            {
                "day": len(items) + 1,
                "title": title,
                "angle": _text(raw.get("angle", "")),
                "format": _text(raw.get("format", raw.get("content_format", ""))),
                "cta": _text(raw.get("cta", "")),
            }
        )
    return items[:days]





async def generate_ad_creatives(
    ai: AIClient,
    brief: str,
    *,
    style: str = "sales",
    audience_count: int = 3,
    creatives_per_audience: int = 2,
) -> Dict[str, Any]:
    # Keep defaults compact to avoid truncated JSON from free/fast LLM APIs.
    audience_count = max(1, min(audience_count, 3))
    creatives_per_audience = max(1, min(creatives_per_audience, 2))
    prompt = f"""
Create an ad creative package for this product/offer/idea:
{brief}

Style preset: {style_label(style)}
Style rules: {style_prompt(style)}

Generate:
- short product summary
- likely campaign goal
- {audience_count} target audiences
- {creatives_per_audience} creative hypotheses per audience
- testing plan
- recommended next step

Rules:
- Return ONLY valid JSON. No markdown fences. No comments.
- Keep every field compact. Avoid long paragraphs.
- product_summary <= 220 characters. campaign_goal <= 160 characters.
- Each pain/motivation/objection item <= 90 characters.
- primary_text <= 280 characters. visual_prompt <= 220 characters. short_video_script <= 350 characters.
- Do not invent exact metrics, fake guarantees, fake testimonials, or fake facts.
- Make every hypothesis testable.
- Each creative must include audience, pain, hypothesis, angle, headline, primary_text, visual_prompt, short_video_script, cta, platform, risk_notes.
- Use practical performance-marketing language, not generic motivational text.

Return this JSON shape exactly:
{{
  "product_summary":"...",
  "campaign_goal":"...",
  "audiences":[{{"name":"...","segment":"...","pain_points":["..."],"motivations":["..."],"objections":["..."]}}],
  "creatives":[{{
    "audience":"...",
    "pain":"...",
    "hypothesis":"...",
    "angle":"...",
    "headline":"...",
    "primary_text":"...",
    "visual_prompt":"...",
    "short_video_script":"...",
    "cta":"...",
    "platform":"...",
    "risk_notes":"..."
  }}],
  "testing_plan":["..."],
  "recommended_next_step":"..."
}}
""".strip()

    data = await ai.chat_json(CREATIVE_SYSTEM_PROMPT, prompt, max_tokens=4200)
    return _normalize_creative_package(data)


def _normalize_creative_package(data: Dict[str, Any]) -> Dict[str, Any]:
    audiences_raw = data.get("audiences", [])
    creatives_raw = data.get("creatives", [])
    testing_raw = data.get("testing_plan", [])

    audiences: List[Dict[str, Any]] = []
    if isinstance(audiences_raw, list):
        for raw in audiences_raw[:6]:
            if not isinstance(raw, dict):
                continue
            audiences.append(
                {
                    "name": _text(raw.get("name", "")),
                    "segment": _text(raw.get("segment", "")),
                    "pain_points": _normalize_string_list(raw.get("pain_points", []), limit=6),
                    "motivations": _normalize_string_list(raw.get("motivations", []), limit=6),
                    "objections": _normalize_string_list(raw.get("objections", []), limit=6),
                }
            )

    creatives: List[Dict[str, str]] = []
    if isinstance(creatives_raw, list):
        for raw in creatives_raw[:20]:
            if not isinstance(raw, dict):
                continue
            creatives.append(
                {
                    "audience": _text(raw.get("audience", "")),
                    "pain": _text(raw.get("pain", "")),
                    "hypothesis": _text(raw.get("hypothesis", "")),
                    "angle": _text(raw.get("angle", "")),
                    "headline": _text(raw.get("headline", "")),
                    "primary_text": _text(raw.get("primary_text", raw.get("text", ""))),
                    "visual_prompt": _text(raw.get("visual_prompt", "")),
                    "short_video_script": _text(raw.get("short_video_script", raw.get("video_script", ""))),
                    "cta": _text(raw.get("cta", "")),
                    "platform": _text(raw.get("platform", "")),
                    "risk_notes": _text(raw.get("risk_notes", "")),
                }
            )

    return {
        "product_summary": _text(data.get("product_summary", "")),
        "campaign_goal": _text(data.get("campaign_goal", "")),
        "audiences": audiences,
        "creatives": creatives,
        "testing_plan": _normalize_string_list(testing_raw, limit=10),
        "recommended_next_step": _text(data.get("recommended_next_step", "")),
    }


def _normalize_string_list(value: Any, *, limit: int = 10) -> List[str]:
    if isinstance(value, str):
        items = [item.strip() for item in value.replace(";", "\n").split("\n")]
    elif isinstance(value, list):
        items = [_text(item) for item in value[:100]]
    else:
        items = []
    return [item[:1000] for item in items if item][:limit]


async def adapt_content(ai: AIClient, source_text: str, *, style: str = "expert") -> Dict[str, Any]:
    """Adapt content for 6 platforms without JSON parsing.

    JSON is fragile here because 6 platform adaptations are long and Gemini/local
    models may truncate a field. For user-facing adaptations we do not need
    machine JSON, so every platform is generated as compact plain text and then
    wrapped into the dict shape expected by the existing formatter.
    """
    source_text = _limit_text(source_text, 2500)

    telegram_text = await _adapt_one_platform_text(
        ai,
        platform_name="Telegram",
        source_text=source_text,
        style=style,
        platform_rules=(
            "Make a Telegram channel post. Format: title line, 2-4 short paragraphs, soft CTA, 3-5 hashtags. "
            "500-900 characters. No markdown tables."
        ),
        max_tokens=650,
    )
    instagram_text = await _adapt_one_platform_text(
        ai,
        platform_name="Instagram",
        source_text=source_text,
        style=style,
        platform_rules=(
            "Make an Instagram caption. Strong first line, readable body, soft CTA, 5-8 hashtags. "
            "450-800 characters."
        ),
        max_tokens=600,
    )
    linkedin_text = await _adapt_one_platform_text(
        ai,
        platform_name="LinkedIn",
        source_text=source_text,
        style=style,
        platform_rules=(
            "Make a professional LinkedIn post. Add business context, practical insight, and soft CTA. "
            "650-1000 characters. No fake stats."
        ),
        max_tokens=700,
    )
    tiktok_text = await _adapt_one_platform_text(
        ai,
        platform_name="TikTok/Reels",
        source_text=source_text,
        style=style,
        platform_rules=(
            "Make a short vertical video script. Format: Hook, Voiceover, On-screen text, Caption, Hashtags. "
            "20-35 seconds, punchy and concise."
        ),
        max_tokens=650,
    )
    youtube_text = await _adapt_one_platform_text(
        ai,
        platform_name="YouTube Shorts",
        source_text=source_text,
        style=style,
        platform_rules=(
            "Make a YouTube Shorts package. Format: Title, Hook, Script, Description, Hashtags. "
            "20-35 seconds, concise."
        ),
        max_tokens=650,
    )
    x_text = await _adapt_one_platform_text(
        ai,
        platform_name="X/Twitter thread",
        source_text=source_text,
        style=style,
        platform_rules=(
            "Make a thread of 3-5 numbered posts. Each post under 240 characters. Clear, useful, not clickbait."
        ),
        max_tokens=550,
    )

    return {
        "telegram": {
            "title": _first_nonempty_line(telegram_text) or "Telegram version",
            "post": telegram_text,
            "cta": "",
            "hashtags": [],
        },
        "instagram": {
            "caption": instagram_text,
            "hashtags": [],
        },
        "linkedin": {
            "post": linkedin_text,
        },
        "tiktok": {
            "hook": _first_nonempty_line(tiktok_text) or "Hook",
            "script": tiktok_text,
            "caption": "",
            "hashtags": [],
        },
        "youtube_shorts": {
            "title": _first_nonempty_line(youtube_text) or "YouTube Shorts title",
            "script": youtube_text,
            "description": "",
            "hashtags": [],
        },
        "x_thread": {
            "tweets": _split_thread_lines(x_text),
        },
    }


async def _adapt_one_platform_text(
    ai: AIClient,
    *,
    platform_name: str,
    source_text: str,
    style: str,
    platform_rules: str,
    max_tokens: int,
) -> str:
    prompt = f"""
Adapt the source content for {platform_name} only.

Source content:
{source_text}

Style preset: {style_label(style)}
Style rules: {style_prompt(style)}
Platform rules: {platform_rules}

Rules:
- Return plain text only. Do NOT return JSON.
- Do NOT use markdown code fences.
- Keep the same core idea.
- Do not invent exact numbers, quotes, guarantees, or unverifiable facts.
- Write in Ukrainian unless the source content is clearly in another language.
- Keep the output compact enough for Telegram message display.
""".strip()

    text = await ai.chat_text(
        "You adapt marketing content for one platform. Return plain text only, no JSON.",
        prompt,
        max_tokens=max_tokens,
    )
    result = _clean_plain_output(text)
    if not result:
        raise AIClientError("AI returned empty adaptation")
    return result


def _clean_plain_output(value: str) -> str:
    value = _text(value)
    if value.startswith("```"):
        lines = value.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        value = "\n".join(lines).strip()
    return value[:2200].strip()


def _first_nonempty_line(value: str) -> str:
    for line in str(value or "").splitlines():
        line = line.strip().strip("#*- ")
        if line:
            return line[:120]
    return ""


def _split_thread_lines(value: str) -> List[str]:
    lines: List[str] = []
    for raw in str(value or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        # remove common numbering prefixes
        for prefix in ("1.", "2.", "3.", "4.", "5.", "1)", "2)", "3)", "4)", "5)", "-", "•"):
            if line.startswith(prefix):
                line = line[len(prefix):].strip()
                break
        if line:
            lines.append(line[:260])
    if not lines and value.strip():
        lines = [value.strip()[:260]]
    return lines[:5]



def _extract_section(text: str, section: str) -> str:
    import re

    pattern = rf"{section}\s*:\s*(.*?)(?=\n[A-ZА-ЯІЇЄҐ_ /]+\s*:|\Z)"
    match = re.search(pattern, str(text or ""), flags=re.DOTALL | re.IGNORECASE)
    if not match:
        return ""
    return match.group(1).strip()


def _limit_text(value: str, max_chars: int) -> str:
    value = str(value or "").strip()
    if len(value) <= max_chars:
        return value
    return value[:max_chars].rsplit(" ", 1)[0].strip() + "..."


def _normalize_post_data(data: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "title": _text(data.get("title", "")),
        "body": _text(data.get("body", "")),
        "cta": _text(data.get("cta", "")),
        "hashtags": _normalize_hashtags(data.get("hashtags", [])),
    }


def _normalize_hashtags(value: Any) -> List[str]:
    if isinstance(value, str):
        raw = value.replace(",", " ").split()
    elif isinstance(value, list):
        raw = [_text(item) for item in value[:100]]
    else:
        raw = []

    tags: List[str] = []
    for tag in raw:
        tag = tag.strip().replace(" ", "_")
        if not tag:
            continue
        if not tag.startswith("#"):
            tag = f"#{tag}"
        tags.append(tag)
    return tags[:8]


def _text(value: Any) -> str:
    return value.strip()[:8000] if isinstance(value, str) else ""
