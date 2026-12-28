from datetime import datetime
from typing import List, Optional

from sqlalchemy import create_engine, Column, Integer, String, Text, DateTime, ForeignKey, Boolean
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker

Base = declarative_base()

class User(Base):
    __tablename__ = 'users'
    
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, unique=True)
    first_name = Column(String(100))
    username = Column(String(100), nullable=True)
    chat_id = Column(Integer)
    last_active = Column(DateTime, default=datetime.utcnow)
    
    stories = relationship("Story", back_populates="author")
    feedback_given = relationship("Feedback", back_populates="responder")

class Story(Base):
    __tablename__ = 'stories'
    
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.user_id'))
    story_text = Column(Text)
    timestamp = Column(DateTime, default=datetime.utcnow)
    feedback_sent = Column(Boolean, default=False)
    
    author = relationship("User", back_populates="stories")
    feedback = relationship("Feedback", back_populates="story")

class Feedback(Base):
    __tablename__ = 'feedback'
    
    id = Column(Integer, primary_key=True)
    story_id = Column(Integer, ForeignKey('stories.id'))
    responder_id = Column(Integer, ForeignKey('users.user_id'))
    feedback_text = Column(Text)
    timestamp = Column(DateTime, default=datetime.utcnow)
    
    story = relationship("Story", back_populates="feedback")
    responder = relationship("User", back_populates="feedback_given")

class Database:
    def __init__(self):
        self.engine = create_async_engine('sqlite+aiosqlite:///story_bot.db', echo=True)
        self.async_session = sessionmaker(
            self.engine, class_=AsyncSession, expire_on_commit=False
        )
        
    async def init_db(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    
    async def add_user(self, user_id: int, first_name: str, username: Optional[str], chat_id: int) -> None:
        async with self.async_session() as session:
            user = await session.query(User).filter(User.user_id == user_id).first()
            if not user:
                user = User(
                    user_id=user_id,
                    first_name=first_name,
                    username=username,
                    chat_id=chat_id
                )
                session.add(user)
                await session.commit()
    
    async def add_story(self, user_id: int, story_text: str) -> int:
        async with self.async_session() as session:
            story = Story(
                user_id=user_id,
                story_text=story_text
            )
            session.add(story)
            await session.commit()
            return story.id
    
    async def add_feedback(self, story_id: int, responder_id: int, feedback_text: str) -> None:
        async with self.async_session() as session:
            feedback = Feedback(
                story_id=story_id,
                responder_id=responder_id,
                feedback_text=feedback_text
            )
            session.add(feedback)
            await session.commit()
    
    async def get_story(self, story_id: int) -> Optional[Story]:
        async with self.async_session() as session:
            return await session.query(Story).filter(Story.id == story_id).first()
    
    async def get_all_users(self) -> List[User]:
        async with self.async_session() as session:
            result = await session.query(User).all()
            return result
    
    async def get_user_feedback(self, user_id: int) -> List[Feedback]:
        async with self.async_session() as session:
            stories = await session.query(Story).filter(Story.user_id == user_id).all()
            story_ids = [story.id for story in stories]
            feedback = await session.query(Feedback).filter(Feedback.story_id.in_(story_ids)).all()
            return feedback 