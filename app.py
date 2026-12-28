from flask import Flask, request, jsonify
import logging
from datetime import datetime
import os
from dotenv import load_dotenv
import asyncio
from telegram.ext import Application

import database as db
from config import BOT_TOKEN

# Load environment variables
load_dotenv()

# Configure logging to file
logging.basicConfig(
    filename='bot.log',
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Create Flask app
application = Flask(__name__)

# Create Telegram bot application
bot_application = None

def init_bot():
    """Initialize the Telegram bot application."""
    global bot_application
    if bot_application is None:
        bot_application = Application.builder().token(BOT_TOKEN).build()
        logger.info("Telegram bot application initialized")

@application.route('/')
def index():
    return "Telegram Bot is running!"

@application.route(f'/{BOT_TOKEN}', methods=['POST'])
def webhook():
    """Handle incoming updates from Telegram."""
    try:
        init_bot()  # Ensure bot is initialized
        update = request.get_json()
        logger.info(f"Received update: {update}")
        
        # Process the update
        asyncio.run(bot_application.process_update(update))
        
        return jsonify({'status': 'ok'})
    except Exception as e:
        logger.error(f"Error processing update: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

@application.route('/set_webhook', methods=['GET'])
def set_webhook():
    """Set the webhook URL for the bot."""
    try:
        init_bot()  # Ensure bot is initialized
        # Get the webhook URL from environment variable
        webhook_url = os.getenv('WEBHOOK_URL')
        if not webhook_url:
            return "WEBHOOK_URL not set in environment variables", 500
        
        # Set the webhook
        asyncio.run(bot_application.bot.set_webhook(url=f"{webhook_url}/{BOT_TOKEN}"))
        logger.info(f"Webhook set to: {webhook_url}/{BOT_TOKEN}")
        
        return "Webhook set successfully!"
    except Exception as e:
        logger.error(f"Error setting webhook: {e}")
        return f"Error setting webhook: {str(e)}", 500

@application.route('/init_db', methods=['GET'])
def init_database():
    """Initialize the database."""
    try:
        asyncio.run(db.init_db())
        logger.info("Database initialized successfully")
        return "Database initialized successfully!"
    except Exception as e:
        logger.error(f"Error initializing database: {e}")
        return f"Error initializing database: {str(e)}", 500

if __name__ == '__main__':
    # Initialize database
    asyncio.run(db.init_db())
    
    # Initialize bot
    init_bot()
    
    # Set webhook
    webhook_url = os.getenv('WEBHOOK_URL')
    if webhook_url:
        asyncio.run(bot_application.bot.set_webhook(url=f"{webhook_url}/{BOT_TOKEN}"))
        logger.info(f"Webhook set to: {webhook_url}/{BOT_TOKEN}")
    
    # Run the Flask app
    application.run(host='0.0.0.0', port=int(os.getenv('PORT', 5000))) 