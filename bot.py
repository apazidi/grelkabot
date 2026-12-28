import os
import logging
import asyncio
from typing import Optional
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ConversationHandler,
    filters,
    ContextTypes,
)
from database import init_db, get_db, User, Story, Feedback
from messages import (
    WELCOME_MESSAGE,
    HELP_MESSAGE,
    SHARE_PROMPT,
    STORY_SENT,
    FEEDBACK_REQUEST,
    FEEDBACK_PROMPT,
    FEEDBACK_THANKS,
    FEEDBACK_ALREADY_GIVEN,
    FEEDBACK_ERROR,
    IMMEDIATE_FEEDBACK,
    COLLECTED_FEEDBACK,
    NO_STORIES,
    STORY_HEADER,
    NO_USERS_AVAILABLE,
    GENERAL_ERROR,
    OPERATION_CANCELLED,
    UNKNOWN_USER,
)
from dotenv import load_dotenv
from config import (
    BOT_TOKEN,
    REQUIRED_FEEDBACK_COUNT,
    FEEDBACK_USERS_COUNT,
    FEEDBACK_TIMEOUT,
    STORY_COOLDOWN,
    ADMIN_USER_IDS,
)

# Enable logging
logging.basicConfig(
    filename='bot.log',
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Conversation states
WAITING_FOR_STORY = 0
WAITING_FOR_FEEDBACK = 1

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send a message when the command /start is issued."""
    try:
        user = update.effective_user
        logger.info(f"User {user.id} started the bot")
        
        # Create or update user in database
        async with get_db().async_session() as session:
            await get_db().create_or_update_user(
                user_id=user.id,
                first_name=user.first_name,
                username=user.username,
                chat_id=update.effective_chat.id
            )
        
        welcome_message = (
            "Привет! Я бот для обмена историями и получения обратной связи.\n\n"
            "Доступные команды:\n"
            "/start - Начать работу с ботом\n"
            "/help - Показать справку\n"
            "/share - Поделиться историей\n"
            "/myfeedback - Посмотреть полученную обратную связь"
        )
        await update.message.reply_text(welcome_message)
    except Exception as e:
        logger.error(f"Error in start command: {e}")
        await update.message.reply_text(
            "Произошла ошибка. Пожалуйста, попробуйте позже или свяжитесь с администратором."
        )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send help message when the command /help is issued."""
    await update.message.reply_text(HELP_MESSAGE)

async def share_story(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Start the story sharing conversation."""
    await update.message.reply_text(SHARE_PROMPT)
    return WAITING_FOR_STORY

async def receive_story(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Receive and store the user's story."""
    try:
        user = update.effective_user
        story_text = update.message.text
        logger.info(f"Received story from user {user.id}")
        
        # Store the story in database
        async with get_db().async_session() as session:
            story = await get_db().create_story(user.id, story_text)
            logger.info(f"Created story {story.story_id} for user {user.id}")
        
        # Create keyboard for feedback
        keyboard = [[InlineKeyboardButton("Дать обратную связь", callback_data=f"feedback_{story.story_id}")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        # Send the story with feedback button
        await update.message.reply_text(
            f"История сохранена! Теперь другие пользователи могут оставить обратную связь.\n\n"
            f"Ваша история:\n{story_text}",
            reply_markup=reply_markup
        )
        
        return ConversationHandler.END
    except Exception as e:
        logger.error(f"Error receiving story: {e}")
        await update.message.reply_text(
            "Произошла ошибка при сохранении истории. Пожалуйста, попробуйте позже."
        )
        return ConversationHandler.END

async def feedback_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle the feedback button press."""
    query = update.callback_query
    await query.answer()
    
    story_id = int(query.data.split('_')[1])
    user_id = update.effective_user.id
    db = get_db()
    
    # Check if user already gave feedback
    if await db.has_user_given_feedback(story_id, user_id):
        await query.message.reply_text(FEEDBACK_ALREADY_GIVEN)
        return ConversationHandler.END
    
    # Store story_id in user_data for the feedback conversation
    context.user_data['story_id'] = story_id
    logger.info(f"Set story_id {story_id} for user {user_id} feedback")
    
    await query.message.reply_text(FEEDBACK_PROMPT)
    return WAITING_FOR_FEEDBACK

async def receive_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Receive and store feedback, then send it to the story owner."""
    feedback_text = update.message.text
    user_id = update.effective_user.id
    story_id = context.user_data.get('story_id')
    
    if not story_id:
        await update.message.reply_text(GENERAL_ERROR)
        return ConversationHandler.END
    
    db = get_db()
    
    try:
        # Create feedback
        async with db.async_session() as session:
            feedback = await db.create_feedback(story_id, user_id, feedback_text)
            logger.info(f"Created feedback {feedback.feedback_id} for story {story_id}")
        
        # Get story and its owner
        async with db.async_session() as session:
            story = await db.get_story(story_id)
            if story and story.user.chat_id:
                # Get feedback sender's info
                async with db.async_session() as session:
                    sender = await db.get_user(user_id)
                    sender_name = f"{sender.first_name} (@{sender.username})" if sender.username else sender.first_name
                
                # Send immediate feedback to story owner
                await context.bot.send_message(
                    chat_id=story.user.chat_id,
                    text=IMMEDIATE_FEEDBACK.format(
                        user_name=sender_name,
                        feedback_text=feedback_text
                    )
                )
                logger.info(f"Sent immediate feedback to story owner {story.user.user_id}")
        
        await update.message.reply_text(FEEDBACK_THANKS)
    except Exception as e:
        logger.error(f"Error creating feedback: {e}")
        await update.message.reply_text(FEEDBACK_ERROR)
    
    return ConversationHandler.END

async def my_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send the user's feedback history."""
    try:
        user = update.effective_user
        logger.info(f"User {user.id} requested feedback history")
        
        # Get user's stories with feedback
        async with get_db().async_session() as session:
            stories = await get_db().get_user_stories_with_feedback(user.id)
        
        if not stories:
            await update.message.reply_text("У вас пока нет историй с обратной связью.")
            return
        
        # Send each story with its feedback
        for story in stories:
            feedback_text = "\n\n".join([f.feedback_text for f in story.feedback])
            message = (
                f"История:\n{story.story_text}\n\n"
                f"Обратная связь:\n{feedback_text}"
            )
            await update.message.reply_text(message)
    except Exception as e:
        logger.error(f"Error getting feedback: {e}")
        await update.message.reply_text(
            "Произошла ошибка при получении обратной связи. Пожалуйста, попробуйте позже."
        )

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancel the current conversation."""
    await update.message.reply_text(OPERATION_CANCELLED)
    return ConversationHandler.END

def main():
    """Start the bot."""
    # Create the Application and pass it your bot's token
    application = Application.builder().token(BOT_TOKEN).build()

    # Add conversation handler for story sharing
    story_conv_handler = ConversationHandler(
        entry_points=[CommandHandler("share", share_story)],
        states={
            WAITING_FOR_STORY: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_story)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    # Add conversation handler for feedback
    feedback_conv_handler = ConversationHandler(
        entry_points=[CallbackQueryHandler(feedback_button, pattern="^feedback_")],
        states={
            WAITING_FOR_FEEDBACK: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_feedback)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    # Add handlers
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("myfeedback", my_feedback))
    application.add_handler(story_conv_handler)
    application.add_handler(feedback_conv_handler)

    # Add error handler
    application.add_error_handler(error_handler)

    # Start the Bot
    logger.info("Starting bot...")
    application.run_polling()

async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log the error and send a message to the user."""
    logger.error(f"Update {update} caused error {context.error}")
    if update and update.effective_message:
        await update.effective_message.reply_text(
            "Произошла ошибка. Пожалуйста, попробуйте позже или свяжитесь с администратором."
        )

if __name__ == '__main__':
    main() 