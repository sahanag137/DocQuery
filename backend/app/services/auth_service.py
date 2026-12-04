
"""
auth_service.py

Service layer for user registration, authentication, token management,
and secure password recovery workflows.
"""

from datetime import datetime, timedelta, timezone
import os
import secrets
from typing import Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import (
    create_access_token,
    generate_reset_token,
    get_password_hash,
    hash_token,
    validate_password_strength,
    verify_password,
)
from app.models.password_reset_token import PasswordResetToken
from app.models.user import User
from app.models.user_settings import UserSettings
from app.schemas.auth import SignUpRequest, TokenResponse
from app.schemas.user import UserResponse, UserSettingsResponse
from app.services.activity_service import record_activity


def get_configured_admin_credentials() -> Tuple[Optional[str], Optional[str]]:
    """
    Read predefined administrator credentials from backend settings or environment.
    Returns (None, None) if either variable is unconfigured.
    """
    admin_email = (settings.ADMIN_EMAIL or os.getenv("ADMIN_EMAIL") or "").strip()
    admin_password = settings.ADMIN_PASSWORD or os.getenv("ADMIN_PASSWORD") or ""
    if not admin_email or not admin_password:
        return None, None
    return admin_email.lower(), admin_password


def ensure_predefined_admin(db: Session) -> Optional[User]:
    """
    Initialize or synchronize the single predefined administrator account from
    backend environment variables without ever creating an insecure default.
    """
    admin_email, admin_password = get_configured_admin_credentials()
    if not admin_email or not admin_password:
        return None

    admin_user = db.execute(
        select(User).where(User.email == admin_email)
    ).scalar_one_or_none()

    if not admin_user:
        admin_user = User(
            full_name="System Administrator",
            email=admin_email,
            hashed_password=get_password_hash(admin_password),
            role="admin",
            is_active=True,
        )
        db.add(admin_user)
        db.flush()
        db.add(UserSettings(user_id=admin_user.id, theme="light", language="en"))
        db.commit()
        db.refresh(admin_user)
        return admin_user

    changed = False
    if admin_user.role != "admin":
        admin_user.role = "admin"
        changed = True
    if not admin_user.is_active:
        admin_user.is_active = True
        changed = True
    if not verify_password(admin_password, admin_user.hashed_password):
        admin_user.hashed_password = get_password_hash(admin_password)
        changed = True

    if changed:
        db.commit()
        db.refresh(admin_user)
    return admin_user


def register_user(db: Session, signup_data: SignUpRequest) -> User:
    """
    Register a new user account.

    Creates the User record and provisions default settings
    only when settings do not already exist.
    """

    # 1. Validate password strength
    is_valid, msg = validate_password_strength(signup_data.password)

    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=msg,
        )

    # 2. Check for duplicate or reserved admin email
    email_clean = signup_data.email.lower().strip()
    admin_email, _ = get_configured_admin_credentials()
    if admin_email and email_clean == admin_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This email address is reserved and cannot be registered.",
        )

    existing_user = db.execute(
        select(User).where(User.email == email_clean)
    ).scalar_one_or_none()

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A user with this email address already exists.",
        )

    # 3. Create user (always locked to 'user' role)
    hashed_pwd = get_password_hash(signup_data.password)

    new_user = User(
        full_name=signup_data.full_name.strip(),
        email=email_clean,
        hashed_password=hashed_pwd,
        role="user",
        is_active=True,
    )

    try:
        db.add(new_user)
        db.flush()

        # 4. Check whether settings already exist
        existing_settings = db.execute(
            select(UserSettings).where(
                UserSettings.user_id == new_user.id
            )
        ).scalar_one_or_none()

        # Create default settings only if they do not exist
        if existing_settings is None:
            default_settings = UserSettings(
                user_id=new_user.id,
                theme="light",
                language="en",
            )
            db.add(default_settings)

        # 5. Save user and settings
        db.commit()
        db.refresh(new_user)

        record_activity(
            db,
            action="user.register",
            actor_user_id=new_user.id,
            actor_email=new_user.email,
            actor_role="user",
            target_type="user",
            target_id=str(new_user.id),
            details="New user registered.",
        )

        return new_user

    except Exception:
        db.rollback()
        raise


def authenticate_user(db: Session, email: str, password: str) -> User:
    """
    Authenticate a normal user by email and password.
    Rejects administrator accounts from signing into the user workspace.
    """

    email_clean = email.lower().strip()
    admin_email, _ = get_configured_admin_credentials()

    user = db.execute(
        select(User).where(User.email == email_clean)
    ).scalar_one_or_none()

    if not user or not verify_password(password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.role == "admin" or (admin_email and email_clean == admin_email):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator accounts must sign in on the Administrator Login page.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive. Please contact support.",
        )

    return user


def authenticate_admin(db: Session, email: str, password: str) -> User:
    """
    Authenticate the predefined administrator against backend-configured
    ADMIN_EMAIL and ADMIN_PASSWORD environment variables.
    """
    admin_email, admin_password = get_configured_admin_credentials()
    if not admin_email or not admin_password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Administrator authentication is not configured. Set ADMIN_EMAIL and ADMIN_PASSWORD on the backend.",
        )

    email_clean = (email or "").lower().strip()
    admin_user = ensure_predefined_admin(db)

    email_matches = secrets.compare_digest(email_clean, admin_email)
    password_matches = bool(
        admin_user and password and verify_password(password, admin_user.hashed_password)
    )

    if not (email_matches and password_matches):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid administrator credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not admin_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator account is inactive.",
        )

    return admin_user


def create_user_tokens(user: User) -> TokenResponse:
    """Generate a role-scoped access token for an authenticated user or admin."""
    role = getattr(user, "role", "user") or "user"
    scope = "admin" if role == "admin" else "user"
    access_token = create_access_token(
        subject=user.id,
        extra_claims={"role": role, "scope": scope},
    )

    settings_resp = None

    if user.settings:
        settings_resp = UserSettingsResponse(
            id=user.settings.id,
            user_id=user.settings.user_id,
            theme=user.settings.theme,
            language=user.settings.language,
            updated_at=user.settings.updated_at,
        )

    user_resp = UserResponse(
        id=user.id,
        full_name=user.full_name,
        email=user.email,
        role=role,
        avatar_path=user.avatar_path,
        is_active=user.is_active,
        created_at=user.created_at,
        updated_at=user.updated_at,
        settings=settings_resp,
    )

    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        user=user_resp,
    )


def request_password_reset(
    db: Session,
    email: str
) -> Tuple[Optional[str], str]:
    """
    Initiate a password reset flow.
    Generates a secure token and hashes it for database storage.
    """

    email_clean = email.lower().strip()

    user = db.execute(
        select(User).where(User.email == email_clean)
    ).scalar_one_or_none()

    generic_msg = (
        "If an account exists with this email, "
        "password reset instructions have been generated."
    )

    if not user:
        return None, generic_msg

    raw_token, token_hash = generate_reset_token()

    expires_at = datetime.now(timezone.utc) + timedelta(
        minutes=settings.PASSWORD_RESET_TOKEN_EXPIRE_MINUTES
    )

    reset_record = PasswordResetToken(
        user_id=user.id,
        token_hash=token_hash,
        expires_at=expires_at,
        used_at=None,
    )

    db.add(reset_record)
    db.commit()

    return raw_token, generic_msg


def reset_password_with_token(
    db: Session,
    token: str,
    new_password: str
) -> None:
    """
    Validate a reset token and set a new password.
    """

    is_valid, msg = validate_password_strength(new_password)

    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=msg,
        )

    hashed_input_token = hash_token(token)

    record = db.execute(
        select(PasswordResetToken).where(
            PasswordResetToken.token_hash == hashed_input_token
        )
    ).scalar_one_or_none()

    if not record:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset token.",
        )

    if record.used_at is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This password reset token has already been used.",
        )

    # Check expiration
    now = datetime.now(timezone.utc)
    expires_at = record.expires_at

    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if expires_at < now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This password reset token has expired.",
        )

    # Update user password
    user = db.get(User, record.user_id)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Associated user not found.",
        )

    user.hashed_password = get_password_hash(new_password)
    record.used_at = now

    db.commit()
