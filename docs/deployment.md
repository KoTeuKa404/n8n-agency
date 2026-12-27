# Docker deployment

Build: `docker build -t ai-content-bot .`

Run: `docker run --rm --env-file .env -e DB_PATH=/data/content_bot.sqlite3 -v ai-content-data:/data ai-content-bot`

Use a Docker named volume for persistent data. Keep .env outside the image.
Run only one polling instance per Telegram bot token. Local AI endpoints
must be reachable from the container; container localhost is not the host.
