from datetime import datetime
from sqlalchemy import Column, Integer, String, Text, DateTime, Boolean, ForeignKey
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship

Base = declarative_base()

class User(Base):
    __tablename__ = 'users'
    
    user_id = Column(Integer, primary_key=True)
    first_name = Column(String(100))
    username = Column(String(100), nullable=True)
    chat_id = Column(Integer)
    last_active = Column(DateTime, default=datetime.utcnow)
    
    stories = relationship("Story", back_populates="user", cascade="all, delete-orphan")
    feedback_given = relationship("Feedback", back_populates="responder", cascade="all, delete-orphan")

class Story(Base):
    __tablename__ = 'stories'
    
    story_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey('users.user_id', ondelete='CASCADE'))
    story_text = Column(Text)
    timestamp = Column(DateTime, default=datetime.utcnow)
    feedback_sent = Column(Boolean, default=False)
    
    user = relationship("User", back_populates="stories")
    feedback = relationship("Feedback", back_populates="story", cascade="all, delete-orphan")

class Feedback(Base):
    __tablename__ = 'feedback'
    
    feedback_id = Column(Integer, primary_key=True)
    story_id = Column(Integer, ForeignKey('stories.story_id', ondelete='CASCADE'))
    responder_id = Column(Integer, ForeignKey('users.user_id', ondelete='CASCADE'))
    feedback_text = Column(Text)
    timestamp = Column(DateTime, default=datetime.utcnow)
    
    story = relationship("Story", back_populates="feedback")
    responder = relationship("User", back_populates="feedback_given") 