FROM python:3.12-slim

WORKDIR /app

RUN useradd --create-home --uid 10001 appuser

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot ./bot
COPY assets ./assets
COPY base_bot ./base_bot
COPY current_creators.example.json ./current_creators.example.json

USER appuser

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# BOT_MODE picks the bot: profitbuddy (default), affiliate, sidechat, or base.
CMD ["python", "-m", "bot"]
