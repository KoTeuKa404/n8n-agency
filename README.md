# AI Content Bot

A Python Telegram bot for AI-assisted content creation, editorial workflows and advertising creative generation.

## Features

- Generate post ideas, titles, drafts and improved copy.
- Build seven-day content plans and choose writing styles.
- Adapt content for six platforms.
- Generate advertising hypotheses, audience segments, headlines, ad copy, visual prompts and short video scripts.
- Export advertising creatives as CSV and JSON.
- Review, reject, schedule and publish posts to a configured Telegram channel.
- Connect to OpenAI-compatible LLM APIs, with optional local model fallback.

## Stack

Python 3.11+, aiogram 3, SQLite (aiosqlite), HTTPX, Pydantic Settings.

## Setup

Create a virtual environment and install dependencies:

```sh
python -m venv .venv
```

Activate it (Windows PowerShell: `.venv\Scripts\Activate.ps1`; Linux/macOS: `source .venv/bin/activate`).

```sh
python -m pip install -r requirements.txt
```

Copy .env.example to .env. Set BOT_TOKEN, ADMIN_IDS (a JSON array of your numeric Telegram user IDs), AI_BASE_URL, AI_API_KEY and AI_MODEL. Configure TARGET_CHANNEL_ID for publishing and grant the bot posting permissions in that channel. Local fallback is optional; configure its endpoint and model before enabling it.

Run from the repository root:

```sh
python app/main.py
```

## Commands

| Command | Purpose |
| --- | --- |
| /idea | Generate content ideas |
| /post | Generate a draft |
| /titles | Generate headlines |
| /improve | Improve a draft |
| /plan | Create a content plan |
| /style | Choose writing style |
| /adapt | Adapt content across platforms |
| /creative | Generate advertising creatives |
| /queue | Review drafts |
| /schedule | Schedule publication |
| /scheduled | List scheduled posts |
| /publish | Publish an approved draft |
| /reject | Reject a draft |

The Telegram interface is in Ukrainian. SQLite data is created locally. Keep credentials and runtime data out of version control. Only configured administrators can interact with the bot.
