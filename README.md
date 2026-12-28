# Грелка 🦝 · 7 апреля 2025 года

Ранний прототип Telegram Story Sharing Bot. В этой версии бот выбирает до десяти читателей для каждой истории. Интерфейс на английском языке.

Для запуска и разработки используй [актуальную версию в main](https://github.com/apazidi/grelkabot/tree/main). Здесь сохранён исторический код без исправлений. В комплект не входят файлы окружения. В прототипе токен читается из переменной `TELEGRAM_BOT_TOKEN`.

<details>
<summary>Исходный README от 7 апреля</summary>

# Telegram Story Sharing Bot

A Telegram bot that enables users to share personal stories and receive positive feedback from a randomly selected group of users.

## Features

- User registration and management
- Story submission and sharing
- Random user selection for feedback
- Anonymous feedback collection
- Feedback viewing and management

## Setup

1. Clone this repository
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Create a new bot with [@BotFather](https://t.me/BotFather) on Telegram
4. Copy `.env.example` to `.env` and add your bot token:
   ```bash
   cp .env.example .env
   ```
5. Edit `.env` and replace `your_bot_token_here` with your actual bot token

## Running the Bot

1. Start the bot:
   ```bash
   python bot.py
   ```

## Commands

- `/start` - Register and greet user
- `/share` - Begin the story submission process
- `/myfeedback` - View received feedback
- `/help` - Show help message

## How It Works

1. Users start the bot with `/start` to register
2. Users can share stories using `/share`
3. When a story is shared, 10 random users are selected to provide feedback
4. Selected users receive the story and can provide feedback
5. Feedback is collected and sent to the story author
6. Users can view their received feedback using `/myfeedback`

## Database

The bot uses SQLite with SQLAlchemy for data storage. The database file (`story_bot.db`) will be created automatically when the bot starts.

## Contributing

Feel free to submit issues and enhancement requests!

</details>
