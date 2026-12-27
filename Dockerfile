FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DB_PATH=/data/content_bot.sqlite3
WORKDIR /app
RUN groupadd --system bot && useradd --system --gid bot bot && mkdir /data && chown bot:bot /data
COPY pyproject.toml README.md ./
COPY app/ ./app/
RUN python -m pip install --no-cache-dir .
USER bot
VOLUME ["/data"]
CMD ["python", "app/main.py"]
