# Грелка 🦝 · 23 апреля 2025 года

Архив исходников Telegram Story Bot с русскими сообщениями «ботика-енотика». В предыдущем коммите этой ветки сохранён англоязычный прототип от 7 апреля.

**Для запуска и разработки используй [актуальную версию в main](https://github.com/apazidi/grelkabot/tree/main).** Код 2025 года сохранён без исправлений. В нём есть расхождения между обработчиками и базой данных. Например, `bot.py` обращается к `get_db().async_session()`, а `database.py` возвращает асинхронный генератор.

В этой копии `config.py` читает токен из `TELEGRAM_TOKEN`. Старый обработчик вебхука в `app.py` записывает адрес с токеном и входящие сообщения в журнал. Не подключай к нему действующего бота. Локальные настройки, журналы и база данных исключены.

<details>
<summary>Исходный README от 23 апреля</summary>

# Telegram Story Bot

A Telegram bot that allows users to share stories and receive feedback from other users.

## Features

- Share stories with the community
- Receive feedback from other users
- View feedback history
- Immediate feedback notifications
- User-friendly interface in Russian

## Setup

1. Clone the repository:
```bash
git clone https://github.com/yourusername/telegram_story_bot.git
cd telegram_story_bot
```

2. Create a virtual environment and activate it:
```bash
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate
```

3. Install dependencies:
```bash
pip install -r requirements.txt
```

4. Create a `.env` file with your bot token:
```
BOT_TOKEN=your_bot_token_here
```

5. Initialize the database:
```bash
python -c "import database; import asyncio; asyncio.run(database.init_db())"
```

6. Start the bot:
```bash
python bot.py
```

## Commands

- `/start` - Start the bot
- `/help` - Show help information
- `/share` - Share a new story
- `/myfeedback` - View your feedback history

## Feedback System

- Users can share stories using the `/share` command
- Other users can provide feedback by clicking the "Give Feedback" button
- Story owners receive immediate notifications when feedback is received
- All feedback is stored and can be viewed using the `/myfeedback` command

## License

MIT License

</details>
