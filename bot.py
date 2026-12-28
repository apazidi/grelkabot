import asyncio
import logging
from datetime import datetime
from typing import Dict, Set

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
    ConversationHandler,
)

from config import BOT_TOKEN, FEEDBACK_USERS_COUNT, STORY_COOLDOWN, ADMIN_USER_IDS
import database as db
from messages import (
    WELCOME_MESSAGE, HELP_MESSAGE, SHARE_PROMPT, NO_USERS_AVAILABLE,
    FEEDBACK_REQUEST, FEEDBACK_PROMPT, FEEDBACK_ALREADY_GIVEN,
    FEEDBACK_THANKS, FEEDBACK_ERROR, IMMEDIATE_FEEDBACK,
    COLLECTED_FEEDBACK, NO_STORIES, STORY_HEADER, UNKNOWN_USER,
    GENERAL_ERROR, STORY_SENT, OPERATION_CANCELLED
)

# Enable logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Conversation states
WAITING_FOR_STORY = 1
WAITING_FOR_FEEDBACK = 2

# Store active feedback requests
active_feedback_requests: Dict[int, Set[int]] = {}  # story_id -> set of user_ids

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /start command."""
    try:
        user = update.effective_user
        await db.get_or_create_user(
            user_id=user.id,
            first_name=user.first_name,
            username=user.username,
            chat_id=update.effective_chat.id
        )
        
        await update.message.reply_text(WELCOME_MESSAGE.format(first_name=user.first_name))
        logger.info(f"User {user.id} started the bot")
    except Exception as e:
        logger.error(f"Error in start command: {e}")
        await update.message.reply_text(GENERAL_ERROR)

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /help command."""
    try:
        await update.message.reply_text(HELP_MESSAGE)
        logger.info(f"User {update.effective_user.id} requested help")
    except Exception as e:
        logger.error(f"Error in help command: {e}")
        await update.message.reply_text(GENERAL_ERROR)

async def share_story(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle the /share command."""
    try:
        await update.message.reply_text(SHARE_PROMPT)
        logger.info(f"User {update.effective_user.id} started sharing a story")
        return WAITING_FOR_STORY
    except Exception as e:
        logger.error(f"Error in share_story: {e}")
        await update.message.reply_text(GENERAL_ERROR)
        return ConversationHandler.END

async def receive_story(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle the story submission and select random users for feedback."""
    try:
        user_id = update.effective_user.id
        story_text = update.message.text
        
        # Create the story
        story = await db.create_story(user_id, story_text)
        logger.info(f"Created story {story.story_id} for user {user_id}")
        
        # Get random users for feedback
        feedback_users = await db.get_random_users(user_id, FEEDBACK_USERS_COUNT)
        
        if not feedback_users:
            await update.message.reply_text(NO_USERS_AVAILABLE)
            return ConversationHandler.END
        
        # Store active feedback requests
        active_feedback_requests[story.story_id] = set()
        
        # Send feedback requests to selected users
        for user in feedback_users:
            keyboard = [
                [
                    InlineKeyboardButton("Дать отзыв", callback_data=f"feedback_{story.story_id}")
                ]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            await context.bot.send_message(
                chat_id=user.chat_id,
                text=FEEDBACK_REQUEST.format(story_text=story_text),
                reply_markup=reply_markup
            )
            logger.info(f"Sent feedback request for story {story.story_id} to user {user.user_id}")
        
        await update.message.reply_text(STORY_SENT)
        return ConversationHandler.END
    except Exception as e:
        logger.error(f"Error in receive_story: {e}")
        await update.message.reply_text(GENERAL_ERROR)
        return ConversationHandler.END

async def feedback_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle the feedback button press."""
    try:
        query = update.callback_query
        await query.answer()
        
        story_id = int(query.data.split('_')[1])
        user_id = update.effective_user.id
        
        if story_id in active_feedback_requests and user_id in active_feedback_requests[story_id]:
            await query.message.reply_text(FEEDBACK_ALREADY_GIVEN)
            return ConversationHandler.END
        
        # Store story_id in user_data for the feedback conversation
        context.user_data['story_id'] = story_id
        logger.info(f"Set story_id {story_id} in user_data for user {user_id}")
        
        await query.message.reply_text(FEEDBACK_PROMPT)
        logger.info(f"User {user_id} started giving feedback for story {story_id}")
        return WAITING_FOR_FEEDBACK
    except Exception as e:
        logger.error(f"Error in feedback_button: {e}")
        await update.callback_query.message.reply_text(GENERAL_ERROR)
        return ConversationHandler.END

async def receive_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle the feedback submission."""
    try:
        user_id = update.effective_user.id
        story_id = context.user_data.get('story_id')
        
        if not story_id:
            logger.error(f"No story_id found in context for user {user_id}")
            await update.message.reply_text(GENERAL_ERROR)
            return ConversationHandler.END
            
        feedback_text = update.message.text
        
        logger.info(f"Received feedback from user {user_id} for story {story_id}")
        logger.info(f"Feedback text: {feedback_text[:50]}...")
        
        # Get user info for the feedback message
        user = update.effective_user
        user_name = user.first_name
        if user.username:
            user_name = f"{user.first_name} (@{user.username})"
        
        # Create feedback
        try:
            feedback = await db.create_feedback(story_id, user_id, feedback_text)
            logger.info(f"Created feedback {feedback.feedback_id} for story {story_id}")
            
            # Send immediate feedback to story owner
            story = await db.get_story(story_id)
            if story and story.user.chat_id:
                await context.bot.send_message(
                    chat_id=story.user.chat_id,
                    text=IMMEDIATE_FEEDBACK.format(
                        feedback_text=feedback_text,
                        user_name=user_name
                    )
                )
                logger.info(f"Sent immediate feedback to story owner for story {story_id}")
        except Exception as e:
            logger.error(f"Error creating feedback: {e}")
            await update.message.reply_text(FEEDBACK_ERROR)
            return ConversationHandler.END
        
        # Add user to active feedback requests
        if story_id in active_feedback_requests:
            active_feedback_requests[story_id].add(user_id)
            logger.info(f"Added user {user_id} to active feedback requests for story {story_id}")
            logger.info(f"Current feedback count: {len(active_feedback_requests[story_id])}/{FEEDBACK_USERS_COUNT}")
        
        # Check if all feedback is collected
        if story_id in active_feedback_requests and len(active_feedback_requests[story_id]) >= FEEDBACK_USERS_COUNT:
            logger.info(f"All feedback collected for story {story_id}, sending to owner")
            await send_feedback_to_story_owner(context.bot, story_id)
        else:
            logger.info(f"Still waiting for more feedback for story {story_id}")
        
        await update.message.reply_text(FEEDBACK_THANKS)
        return ConversationHandler.END
    except Exception as e:
        logger.error(f"Error in receive_feedback: {e}")
        await update.message.reply_text(FEEDBACK_ERROR)
        return ConversationHandler.END

async def send_feedback_to_story_owner(bot, story_id: int):
    """Send collected feedback to the story owner."""
    try:
        story = await db.get_story(story_id)
        if not story:
            logger.error(f"Story {story_id} not found when sending feedback")
            return
        
        logger.info(f"Found story {story_id} with user {story.user.user_id} and chat_id {story.user.chat_id}")
        
        feedback_list = await db.get_story_feedback(story_id)
        if not feedback_list:
            logger.warning(f"No feedback found for story {story_id}")
            return
        
        logger.info(f"Found {len(feedback_list)} feedback entries for story {story_id}")
        
        feedback_text = COLLECTED_FEEDBACK
        for feedback in feedback_list:
            # Get responder info
            responder = await db.get_user(feedback.responder_id)
            responder_name = UNKNOWN_USER
            if responder:
                responder_name = responder.first_name
                if responder.username:
                    responder_name = f"{responder.first_name} (@{responder.username})"
            
            feedback_text += f"💭 {feedback.feedback_text}\n"
            feedback_text += f"От: {responder_name}\n\n"
        
        # Send feedback to story owner
        await bot.send_message(
            chat_id=story.user.chat_id,
            text=feedback_text
        )
        logger.info(f"Sent feedback to story owner for story {story_id}")
        
        # Mark story as feedback sent
        await db.mark_story_feedback_sent(story_id)
        
        # Clean up active feedback requests
        if story_id in active_feedback_requests:
            del active_feedback_requests[story_id]
            logger.info(f"Cleaned up active feedback requests for story {story_id}")
    except Exception as e:
        logger.error(f"Error in send_feedback_to_story_owner: {e}")

async def my_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /myfeedback command."""
    try:
        user_id = update.effective_user.id
        stories = await db.get_user_stories(user_id)
        
        if not stories:
            await update.message.reply_text(NO_STORIES)
            return
        
        logger.info(f"Found {len(stories)} stories for user {user_id}")
        
        for story in stories:
            feedback_list = await db.get_story_feedback(story.story_id)
            logger.info(f"Found {len(feedback_list)} feedback entries for story {story.story_id}")
            
            if not feedback_list:
                continue
            
            message = STORY_HEADER.format(story_text=story.story_text)
            for feedback in feedback_list:
                # Get responder info
                responder = await db.get_user(feedback.responder_id)
                responder_name = UNKNOWN_USER
                if responder:
                    responder_name = responder.first_name
                    if responder.username:
                        responder_name = f"{responder.first_name} (@{responder.username})"
                
                message += f"💭 {feedback.feedback_text}\n"
                message += f"От: {responder_name}\n\n"
            
            await update.message.reply_text(message)
        logger.info(f"User {user_id} viewed their feedback")
    except Exception as e:
        logger.error(f"Error in my_feedback command: {e}")
        await update.message.reply_text(FEEDBACK_ERROR)

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Cancel the current operation."""
    await update.message.reply_text(OPERATION_CANCELLED)
    return ConversationHandler.END

def main() -> None:
    """Start the bot."""
    try:
        # Create the Application
        application = Application.builder().token(BOT_TOKEN).build()
        
        # Add conversation handler for story submission
        story_conv_handler = ConversationHandler(
            entry_points=[CommandHandler("share", share_story)],
            states={
                WAITING_FOR_STORY: [MessageHandler(filters.TEXT & ~filters.COMMAND, receive_story)],
            },
            fallbacks=[CommandHandler("cancel", cancel)],
        )
        
        # Add conversation handler for feedback submission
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
        application.add_handler(story_conv_handler)
        application.add_handler(feedback_conv_handler)
        application.add_handler(CommandHandler("myfeedback", my_feedback))
        
        # Start the bot
        logger.info("Starting bot...")
        application.run_polling()
    except Exception as e:
        logger.error(f"Error in main: {e}")
        raise

if __name__ == '__main__':
    main() 