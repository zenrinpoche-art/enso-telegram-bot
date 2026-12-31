# ENSO-бот

Мини-приложение для рисования энсо и Telegram-бот для получения толкований.

## Публикация Mini App

Текущий публикационный адрес: https://zenrinpoche-art.github.io/enso-telegram-bot/
Telegram-бот: @ai_enso_bot

1. Создайте Telegram-бота через `@BotFather` командой `/newbot`.
2. Разместите `index.html` на HTTPS-хостинге. Для GitHub Pages достаточно включить Pages
   для ветки `main` и каталога `/ (root)`.
3. В BotFather выполните `/setdomain` и укажите домен хостинга без пути.
4. Запустите бота с адресом опубликованной страницы:

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export BOT_TOKEN="токен-бота"
export WEBAPP_URL="https://ваш-домен/index.html"
export OPENROUTER_API_KEY="ключ" # необязательно
export OPENROUTER_MODEL="anthropic/claude-sonnet-4.5"
export OWNER_ID="ваш-Telegram-ID" # необязательная защита платного ИИ
python bot.py
```

## Docker

```bash
docker build -t enso-bot .
docker run --restart unless-stopped \
  -e BOT_TOKEN="$BOT_TOKEN" \
  -e WEBAPP_URL="$WEBAPP_URL" \
  -e OPENROUTER_API_KEY="$OPENROUTER_API_KEY" \
  -e OWNER_ID="$OWNER_ID" \
  enso-bot
```

Токен бота и API-ключ должны храниться только в переменных окружения хостинга.
Локальный `bot.py` должен работать постоянно: polling Telegram прекращается при остановке процесса.
