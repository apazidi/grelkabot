import os
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Bot configuration
BOT_TOKEN = os.getenv('TELEGRAM_TOKEN')
if not BOT_TOKEN:
    raise ValueError("TELEGRAM_TOKEN not found in environment variables. Please add it to your .env file.")

# Webhook configuration
WEBHOOK_URL = os.getenv('WEBHOOK_URL')
if WEBHOOK_URL and not WEBHOOK_URL.startswith('https://'):
    raise ValueError("WEBHOOK_URL must use HTTPS protocol")
PORT = int(os.getenv('PORT', 443))  # Changed to 443 for HTTPS

# Database configuration
DATABASE_URL = os.getenv('DATABASE_URL', 'sqlite+aiosqlite:///bot.db')

# Feedback configuration
REQUIRED_FEEDBACK_COUNT = 1  # Number of feedback responses required before sending to story owner

# Bot Settings
FEEDBACK_USERS_COUNT = 10
FEEDBACK_TIMEOUT = 15  # 1 hour in seconds
STORY_COOLDOWN = 60  # 24 hours in seconds

# Admin Settings
ADMIN_USER_IDS = [int(id) for id in os.getenv('ADMIN_USER_IDS', '').split(',') if id] 