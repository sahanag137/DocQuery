"""
activity_service.py

Helper for recording security, authentication, document, and administrative
audit events to the activity_logs table.
"""

import logging
from typing import Optional

from sqlalchemy.orm import Session

from app.models.activity_log import ActivityLog

logger = logging.getLogger(__name__)


def record_activity(
    db: Session,
    action: str,
    actor_user_id: Optional[int] = None,
    actor_email: Optional[str] = None,
    actor_role: str = "user",
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    details: Optional[str] = None,
    commit: bool = True,
) -> None:
    """Safely persist an activity log record without breaking caller flows on non-critical errors."""
    try:
        entry = ActivityLog(
            actor_user_id=actor_user_id,
            actor_email=actor_email,
            actor_role=actor_role or "user",
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            details=details,
        )
        db.add(entry)
        if commit:
            db.commit()
    except Exception as exc:
        logger.warning("Failed to write activity log (%s): %s", action, exc)
        try:
            db.rollback()
        except Exception:
            pass
