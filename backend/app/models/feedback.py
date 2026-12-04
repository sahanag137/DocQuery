"""
feedback.py

SQLAlchemy model for user feedback on assistant answers.
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, utcnow


class Feedback(Base):
    """User answer quality feedback linked to conversation and message."""

    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), index=True, nullable=True
    )
    conversation_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("conversations.id", ondelete="CASCADE"), index=True, nullable=True
    )
    message_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("messages.id", ondelete="CASCADE"), index=True, nullable=True
    )
    # rating: "helpful" | "not_helpful"
    rating: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    # issue_type: None | "unanswered" | "incorrect_answer" | "citation_issue" | "other"
    issue_type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # status: "open" | "reviewed" | "resolved"
    status: Mapped[str] = mapped_column(String(32), default="open", index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True, nullable=False
    )
