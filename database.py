from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker, selectinload
from sqlalchemy import select, func
import random
from datetime import datetime, timedelta
import logging
import asyncio
from sqlalchemy import create_engine, Column, Integer, String, DateTime, ForeignKey, Boolean
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.exc import SQLAlchemyError

from config import DATABASE_URL
from models import Base, User, Story, Feedback

# Enable logging
logging.basicConfig(
    filename='bot.log',
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Create base class for models
Base = declarative_base()

# Create async engine
engine = create_async_engine(DATABASE_URL, echo=True)
async_session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

async def get_db():
    """Get a database session."""
    async with async_session() as session:
        try:
            yield session
        finally:
            await session.close()

async def init_db():
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        logger.info("Database initialized successfully")
    except Exception as e:
        logger.error(f"Error initializing database: {e}")
        raise

async def get_or_create_user(user_id: int, first_name: str, username: str, chat_id: int) -> User:
    try:
        async with async_session() as session:
            result = await session.execute(select(User).where(User.user_id == user_id))
            user = result.scalar_one_or_none()
            
            if not user:
                user = User(
                    user_id=user_id,
                    first_name=first_name,
                    username=username,
                    chat_id=chat_id
                )
                session.add(user)
                await session.commit()
                logger.info(f"Created new user: {user_id}")
            else:
                # Update user's last active time and chat_id
                user.last_active = datetime.utcnow()
                user.chat_id = chat_id
                await session.commit()
                logger.info(f"Updated existing user: {user_id}")
            
            return user
    except Exception as e:
        logger.error(f"Error in get_or_create_user: {e}")
        raise

async def create_story(user_id: int, story_text: str) -> Story:
    try:
        async with async_session() as session:
            # Verify user exists
            user = await session.get(User, user_id)
            if not user:
                raise ValueError(f"User {user_id} not found")
            
            story = Story(user_id=user_id, story_text=story_text)
            session.add(story)
            await session.commit()
            await session.refresh(story)  # Refresh to get the story_id
            logger.info(f"Created new story {story.story_id} for user {user_id}")
            return story
    except Exception as e:
        logger.error(f"Error in create_story: {e}")
        raise

async def get_story(story_id: int) -> Story:
    try:
        async with async_session() as session:
            # Use a more direct approach to get the story with its user
            story = await session.get(Story, story_id)
            if story:
                # Explicitly load the user relationship
                await session.refresh(story, ['user'])
                logger.info(f"Found story {story_id} with user {story.user.user_id} and chat_id {story.user.chat_id}")
            else:
                logger.warning(f"Story not found: {story_id}")
            return story
    except Exception as e:
        logger.error(f"Error in get_story: {e}")
        raise

async def get_random_users(exclude_user_id: int, count: int) -> list[User]:
    try:
        async with async_session() as session:
            result = await session.execute(
                select(User)
                .where(User.user_id != exclude_user_id)
                .order_by(func.random())
                .limit(count)
            )
            users = result.scalars().all()
            logger.info(f"Found {len(users)} random users")
            return users
    except Exception as e:
        logger.error(f"Error in get_random_users: {e}")
        raise

async def create_feedback(story_id: int, responder_id: int, feedback_text: str) -> Feedback:
    try:
        async with async_session() as session:
            # Verify story and user exist
            story = await session.get(Story, story_id)
            if not story:
                logger.error(f"Story {story_id} not found when creating feedback")
                raise ValueError(f"Story {story_id} not found")
            
            user = await session.get(User, responder_id)
            if not user:
                logger.error(f"User {responder_id} not found when creating feedback")
                raise ValueError(f"User {responder_id} not found")
            
            # Create feedback object
            feedback = Feedback(
                story_id=story_id,
                responder_id=responder_id,
                feedback_text=feedback_text,
                timestamp=datetime.utcnow()
            )
            
            # Add to session and commit
            session.add(feedback)
            await session.commit()
            
            # Refresh to get the feedback_id
            await session.refresh(feedback)
            
            logger.info(f"Created feedback {feedback.feedback_id} for story {story_id} from user {responder_id}")
            logger.info(f"Feedback text: {feedback_text[:50]}...")
            
            return feedback
    except Exception as e:
        logger.error(f"Error in create_feedback: {e}")
        raise

async def get_story_feedback(story_id: int) -> list[Feedback]:
    try:
        async with async_session() as session:
            # First check if the story exists
            story = await session.get(Story, story_id)
            if not story:
                logger.error(f"Story {story_id} not found when getting feedback")
                return []
            
            result = await session.execute(
                select(Feedback)
                .where(Feedback.story_id == story_id)
                .order_by(Feedback.timestamp)
            )
            feedback_list = result.scalars().all()
            logger.info(f"Found {len(feedback_list)} feedback entries for story {story_id}")
            for feedback in feedback_list:
                logger.info(f"Feedback {feedback.feedback_id}: {feedback.feedback_text[:50]}...")
            return feedback_list
    except Exception as e:
        logger.error(f"Error in get_story_feedback: {e}")
        raise

async def mark_story_feedback_sent(story_id: int):
    try:
        async with async_session() as session:
            story = await session.get(Story, story_id)
            if story:
                story.feedback_sent = True
                await session.commit()
                logger.info(f"Marked story {story_id} as feedback sent")
            else:
                logger.warning(f"Story {story_id} not found when marking feedback sent")
    except Exception as e:
        logger.error(f"Error in mark_story_feedback_sent: {e}")
        raise

async def get_user_stories(user_id: int) -> list[Story]:
    try:
        async with async_session() as session:
            result = await session.execute(
                select(Story)
                .where(Story.user_id == user_id)
                .order_by(Story.timestamp.desc())
            )
            stories = result.scalars().all()
            logger.info(f"Found {len(stories)} stories for user: {user_id}")
            return stories
    except Exception as e:
        logger.error(f"Error in get_user_stories: {e}")
        raise

async def check_story_cooldown(user_id: int, cooldown_seconds: int) -> bool:
    try:
        async with async_session() as session:
            result = await session.execute(
                select(Story)
                .where(Story.user_id == user_id)
                .order_by(Story.timestamp.desc())
                .limit(1)
            )
            last_story = result.scalar_one_or_none()
            
            if not last_story:
                return False
                
            time_diff = datetime.utcnow() - last_story.timestamp
            is_in_cooldown = time_diff.total_seconds() < cooldown_seconds
            logger.info(f"User {user_id} cooldown check: {is_in_cooldown}")
            return is_in_cooldown
    except Exception as e:
        logger.error(f"Error in check_story_cooldown: {e}")
        raise

async def get_user(user_id: int) -> User:
    """Get a user by ID."""
    try:
        async with async_session() as session:
            user = await session.get(User, user_id)
            if user:
                logger.info(f"Found user {user_id}: {user.first_name}")
            else:
                logger.warning(f"User not found: {user_id}")
            return user
    except Exception as e:
        logger.error(f"Error in get_user: {e}")
        raise 