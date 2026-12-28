import os
import logging
import random
from datetime import datetime
from typing import Dict, List, Optional

from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

from database import Database, User, Story, Feedback

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Initialize database
db = Database()

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /start command."""
    user = update.effective_user
    chat_id = update.effective_chat.id
    
    # Register user in database
    await db.add_user(
        user_id=user.id,
        first_name=user.first_name,
        username=user.username,
        chat_id=chat_id
    )
    
    welcome_message = (
        f"👋 Hello {user.first_name}!\n\n"
        "Welcome to the Story Sharing Bot! Here you can:\n"
        "• Share your stories with others\n"
        "• Receive positive feedback from the community\n"
        "• Support others with kind words\n\n"
        "Use /share to submit your story or /help to learn more!"
    )
    
    await update.message.reply_text(welcome_message)

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /help command."""
    help_text = (
        "📚 *How to use this bot:*\n\n"
        "1️⃣ /share - Submit your story\n"
        "2️⃣ /myfeedback - View feedback you've received\n"
        "3️⃣ /help - Show this help message\n\n"
        "When someone shares a story, you might be randomly selected "
        "to provide positive feedback. Your feedback helps create a "
        "supportive community! 🌟"
    )
    
    await update.message.reply_text(help_text, parse_mode='Markdown')

async def share_story(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /share command and story submission."""
    if not context.user_data.get('sharing_story'):
        context.user_data['sharing_story'] = True
        await update.message.reply_text(
            "Please share your story. You can write it in one message, "
            "and I'll save it for others to provide feedback."
        )
        return

    # Save the story
    story_text = update.message.text
    user_id = update.effective_user.id
    
    story_id = await db.add_story(
        user_id=user_id,
        story_text=story_text
    )
    
    # Select random users for feedback
    users = await db.get_all_users()
    users = [u for u in users if u.user_id != user_id]  # Exclude story author
    
    if len(users) > 10:
        selected_users = random.sample(users, 10)
    else:
        selected_users = users
    
    # Send story to selected users for feedback
    for user in selected_users:
        keyboard = [
            [InlineKeyboardButton("Send Feedback", callback_data=f"feedback_{story_id}")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        await context.bot.send_message(
            chat_id=user.chat_id,
            text=f"📝 *New Story to Review:*\n\n{story_text}\n\n"
                 "Please provide positive feedback for this story!",
            reply_markup=reply_markup,
            parse_mode='Markdown'
        )
    
    context.user_data['sharing_story'] = False
    await update.message.reply_text(
        "Thank you for sharing your story! Selected community members "
        "will provide feedback soon. 🌟"
    )

async def handle_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle feedback submission."""
    query = update.callback_query
    await query.answer()
    
    story_id = int(query.data.split('_')[1])
    story = await db.get_story(story_id)
    
    if not story:
        await query.message.reply_text("Sorry, this story is no longer available.")
        return
    
    context.user_data['feedback_story_id'] = story_id
    await query.message.reply_text(
        "Please write your positive feedback for this story. "
        "Be kind and supportive! 🌟"
    )

async def save_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Save the feedback and notify the story author."""
    if 'feedback_story_id' not in context.user_data:
        return
    
    story_id = context.user_data['feedback_story_id']
    feedback_text = update.message.text
    responder_id = update.effective_user.id
    
    # Save feedback
    await db.add_feedback(
        story_id=story_id,
        responder_id=responder_id,
        feedback_text=feedback_text
    )
    
    # Get story author
    story = await db.get_story(story_id)
    if story:
        # Send feedback to story author
        await context.bot.send_message(
            chat_id=story.user_id,
            text=f"🌟 *New Feedback Received!*\n\n{feedback_text}",
            parse_mode='Markdown'
        )
    
    del context.user_data['feedback_story_id']
    await update.message.reply_text(
        "Thank you for your feedback! The story author will appreciate your kind words. 🌟"
    )

async def my_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show feedback received by the user."""
    user_id = update.effective_user.id
    feedbacks = await db.get_user_feedback(user_id)
    
    if not feedbacks:
        await update.message.reply_text(
            "You haven't received any feedback yet. Share a story to get started! 🌟"
        )
        return
    
    message = "📚 *Your Received Feedback:*\n\n"
    for feedback in feedbacks:
        message += f"• {feedback.feedback_text}\n\n"
    
    await update.message.reply_text(message, parse_mode='Markdown')

def main() -> None:
    """Start the bot."""
    # Create the Application and pass it your bot's token
    application = Application.builder().token(os.getenv('TELEGRAM_BOT_TOKEN')).build()

    # Add handlers
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("share", share_story))
    application.add_handler(CommandHandler("myfeedback", my_feedback))
    application.add_handler(CallbackQueryHandler(handle_feedback, pattern="^feedback_"))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, save_feedback))

    # Start the Bot
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == '__main__':
    main() 