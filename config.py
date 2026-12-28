import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Bot Token
BOT_TOKEN = os.getenv('BOT_TOKEN')

# Database
DATABASE_URL = os.getenv('DATABASE_URL', 'sqlite+aiosqlite:///bot.db')

# Bot Settings
FEEDBACK_USERS_COUNT = 10
FEEDBACK_TIMEOUT = 15  # 1 hour in seconds
STORY_COOLDOWN = 60  # 24 hours in seconds

# Admin Settings
ADMIN_USER_IDS = [int(id) for id in os.getenv('ADMIN_USER_IDS', '').split(',') if id] 