"""
feedback.py

User answer-quality feedback endpoints for DocQuery.
Allows authenticated users to submit Helpful / Not helpful feedback
on assistant messages for admin quality review.
"""

from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.database.connection import get_db
from app.models.conversation import Conversation
from app.models.feedback import Feedback
from app.models.message import Message
from app.models.user import User
from app.services.activity_service import record_activity

router = APIRouter(prefix="/feedback", tags=["feedback"])


class FeedbackCreateRequest(BaseModel):
    conversation_id: Optional[int] = None
    message_id: Optional[int] = None
    rating: Literal["helpful", "not_helpful"]
    issue_type: Optional[str] = Field(default=None, max_length=64)
    comment: Optional[str] = Field(default=None, max_length=1000)


class FeedbackResponse(BaseModel):
    id: int
    user_id: int
    conversation_id: Optional[int] = None
    message_id: Optional[int] = None
    rating: str
    issue_type: Optional[str] = None
    comment: Optional[str] = None
    status: str
    created_at: str


def _serialize_feedback(fb: Feedback) -> Dict:
    return {
        "id": fb.id,
        "user_id": fb.user_id,
        "conversation_id": fb.conversation_id,
        "message_id": fb.message_id,
        "rating": fb.rating,
        "issue_type": fb.issue_type,
        "comment": fb.comment,
        "status": fb.status,
        "created_at": fb.created_at.isoformat() if fb.created_at else "",
    }


@router.post("", response_model=FeedbackResponse, status_code=status.HTTP_201_CREATED)
def submit_feedback(
    payload: FeedbackCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict:
    """
    Submit or update user helpfulness feedback on an assistant message.
    """
    conv_id = payload.conversation_id

    if payload.message_id is not None:
        msg = db.query(Message).filter(Message.id == payload.message_id).first()
        if not msg:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Message not found.",
            )
        convo = (
            db.query(Conversation)
            .filter(
                Conversation.id == msg.conversation_id,
                Conversation.user_id == current_user.id,
            )
            .first()
        )
        if not convo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found.",
            )
        if conv_id is not None and conv_id != convo.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Message does not belong to the specified conversation.",
            )
        conv_id = convo.id
    elif conv_id is not None:
        convo = (
            db.query(Conversation)
            .filter(
                Conversation.id == conv_id,
                Conversation.user_id == current_user.id,
            )
            .first()
        )
        if not convo:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation not found.",
            )

    clean_issue = (payload.issue_type or "").strip() or None
    clean_comment = (payload.comment or "").strip() or None

    existing = None
    if payload.message_id is not None:
        existing = (
            db.query(Feedback)
            .filter(
                Feedback.user_id == current_user.id,
                Feedback.message_id == payload.message_id,
            )
            .first()
        )

    if existing:
        existing.rating = payload.rating
        existing.issue_type = clean_issue if payload.rating == "not_helpful" else None
        existing.comment = clean_comment
        existing.status = "open"
        fb = existing
    else:
        fb = Feedback(
            user_id=current_user.id,
            conversation_id=conv_id,
            message_id=payload.message_id,
            rating=payload.rating,
            issue_type=clean_issue if payload.rating == "not_helpful" else None,
            comment=clean_comment,
            status="open",
        )
        db.add(fb)

    db.commit()
    db.refresh(fb)

    record_activity(
        db,
        action="feedback.submit",
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        actor_role=current_user.role,
        target_type="message" if payload.message_id else "conversation",
        target_id=str(payload.message_id or conv_id or fb.id),
        details=f"Submitted '{payload.rating}' feedback"
        + (f" ({clean_issue})" if clean_issue else ""),
    )

    return _serialize_feedback(fb)


@router.get("/conversation/{conversation_id}")
def get_conversation_feedback(
    conversation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict:
    """
    Return the current user's submitted feedback for messages in a conversation.
    """
    convo = (
        db.query(Conversation)
        .filter(
            Conversation.id == conversation_id,
            Conversation.user_id == current_user.id,
        )
        .first()
    )
    if not convo:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )

    rows: List[Feedback] = (
        db.query(Feedback)
        .filter(
            Feedback.user_id == current_user.id,
            Feedback.conversation_id == conversation_id,
        )
        .order_by(Feedback.created_at.desc())
        .all()
    )

    items = [_serialize_feedback(row) for row in rows]
    by_message_id: Dict[str, Dict] = {}
    for row in items:
        if row["message_id"] is not None:
            by_message_id[str(row["message_id"])] = row

    return {
        "conversation_id": conversation_id,
        "items": items,
        "by_message_id": by_message_id,
    }
