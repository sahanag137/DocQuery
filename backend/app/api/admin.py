"""
admin.py

Protected Admin Dashboard API routes for DocQuery.
Every endpoint requires a validated administrator session (`get_current_admin`).
"""

import json
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Literal, Optional

import fitz
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.api.auth import get_current_admin
from app.core.config import settings
from app.database.connection import get_db
from app.models.activity_log import ActivityLog
from app.models.conversation import Conversation
from app.models.document import Document
from app.models.feedback import Feedback
from app.models.message import Message
from app.models.query_log import QueryLog
from app.models.user import User
from app.services import document_service
from app.services.activity_service import record_activity

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(get_current_admin)],
)


class UserStatusUpdateRequest(BaseModel):
    is_active: bool


class UserRoleUpdateRequest(BaseModel):
    role: Literal["user", "admin"]


class FeedbackStatusUpdateRequest(BaseModel):
    status: Literal["open", "reviewed", "resolved"]


def _utc_today_date():
    return datetime.now(timezone.utc).date()


def _date_str(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.date().isoformat()


def _format_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.isoformat()


def _safe_pdf_page_count(doc: Document) -> Optional[int]:
    """
    Read PDF page count safely without extracting or exposing document text.
    """
    mime = (doc.mime_type or "").lower()
    name = (doc.original_filename or doc.filename or "").lower()
    if "pdf" not in mime and not name.endswith(".pdf"):
        return None
    if not doc.file_path:
        return None
    path = Path(doc.file_path)
    if not path.is_file():
        return None
    try:
        with fitz.open(str(path)) as pdf:
            return int(pdf.page_count)
    except Exception:
        return None


def _serialize_activity(item: ActivityLog) -> Dict:
    return {
        "id": item.id,
        "actor_user_id": item.actor_user_id,
        "actor_email": item.actor_email,
        "actor_role": item.actor_role,
        "action": item.action,
        "target_type": item.target_type,
        "target_id": item.target_id,
        "details": item.details,
        "created_at": _format_iso(item.created_at),
    }


@router.get("/overview")
def get_admin_overview(
    db: Session = Depends(get_db),
) -> Dict:
    """
    Return real platform overview metrics, 14-day trends, and recent system activity.
    """
    total_registered_users = db.query(func.count(User.id)).filter(User.role == "user").scalar() or 0
    total_accounts = db.query(func.count(User.id)).scalar() or 0
    active_users = (
        db.query(func.count(User.id))
        .filter(User.role == "user", User.is_active.is_(True))
        .scalar()
        or 0
    )
    admin_users = db.query(func.count(User.id)).filter(User.role == "admin").scalar() or 0

    total_documents = db.query(func.count(Document.id)).scalar() or 0
    processed_documents = (
        db.query(func.count(Document.id))
        .filter(Document.processing_status == "processed")
        .scalar()
        or 0
    )
    failed_documents = (
        db.query(func.count(Document.id))
        .filter(Document.processing_status == "failed")
        .scalar()
        or 0
    )
    pending_documents = max(0, total_documents - processed_documents - failed_documents)

    storage_used_bytes = db.query(func.coalesce(func.sum(Document.file_size), 0)).scalar() or 0
    total_conversations = db.query(func.count(Conversation.id)).scalar() or 0

    query_log_count = db.query(func.count(QueryLog.id)).scalar() or 0
    legacy_user_msgs = (
        db.query(func.count(Message.id)).filter(Message.role == "user").scalar() or 0
    )
    total_questions_asked = query_log_count if query_log_count > 0 else legacy_user_msgs

    seven_days_ago = datetime.now(timezone.utc) - timedelta(days=7)
    recent_query_user_ids = {
        row[0]
        for row in db.query(QueryLog.user_id)
        .filter(QueryLog.created_at >= seven_days_ago, QueryLog.user_id.isnot(None))
        .distinct()
        .all()
    }
    recent_upload_user_ids = {
        row[0]
        for row in db.query(Document.user_id)
        .filter(Document.uploaded_at >= seven_days_ago)
        .distinct()
        .all()
    }
    active_users_7d = len(recent_query_user_ids | recent_upload_user_ids)

    # 14-day trend series
    today = _utc_today_date()
    days = [(today - timedelta(days=offset)).isoformat() for offset in range(13, -1, -1)]
    cutoff = datetime.now(timezone.utc) - timedelta(days=14)

    query_daily = Counter()
    if query_log_count > 0:
        for (dt,) in db.query(QueryLog.created_at).filter(QueryLog.created_at >= cutoff).all():
            ds = _date_str(dt)
            if ds:
                query_daily[ds] += 1
    else:
        for (dt,) in (
            db.query(Message.created_at)
            .filter(Message.role == "user", Message.created_at >= cutoff)
            .all()
        ):
            ds = _date_str(dt)
            if ds:
                query_daily[ds] += 1

    upload_daily = Counter()
    for (dt,) in db.query(Document.uploaded_at).filter(Document.uploaded_at >= cutoff).all():
        ds = _date_str(dt)
        if ds:
            upload_daily[ds] += 1

    signup_daily = Counter()
    for (dt,) in (
        db.query(User.created_at)
        .filter(User.role == "user", User.created_at >= cutoff)
        .all()
    ):
        ds = _date_str(dt)
        if ds:
            signup_daily[ds] += 1

    daily_trends = [
        {
            "date": day,
            "queries": query_daily[day],
            "uploads": upload_daily[day],
            "registrations": signup_daily[day],
        }
        for day in days
    ]

    recent_activity_rows = (
        db.query(ActivityLog)
        .order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc())
        .limit(12)
        .all()
    )

    return {
        "metrics": {
            "total_users": int(total_registered_users),
            "total_accounts": int(total_accounts),
            "active_users": int(active_users),
            "active_users_7d": int(active_users_7d),
            "admin_users": int(admin_users),
            "total_documents": int(total_documents),
            "processed_documents": int(processed_documents),
            "failed_documents": int(failed_documents),
            "pending_documents": int(pending_documents),
            "total_questions": int(total_questions_asked),
            "total_conversations": int(total_conversations),
            "storage_used_bytes": int(storage_used_bytes),
        },
        "daily_trends": daily_trends,
        "recent_activity": [_serialize_activity(item) for item in recent_activity_rows],
    }


@router.get("/users")
def list_users_for_admin(
    search: Optional[str] = Query(default=None),
    role: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
) -> Dict:
    """
    List platform users with safe non-secret profile metadata and usage counts.
    """
    query = db.query(User)
    if role in ("user", "admin"):
        query = query.filter(User.role == role)
    if status_filter == "active":
        query = query.filter(User.is_active.is_(True))
    elif status_filter == "inactive":
        query = query.filter(User.is_active.is_(False))

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            (User.email.ilike(pattern)) | (User.full_name.ilike(pattern))
        )

    users: List[User] = query.order_by(User.created_at.desc(), User.id.desc()).all()

    doc_counts = dict(
        db.query(Document.user_id, func.count(Document.id)).group_by(Document.user_id).all()
    )
    conv_counts = dict(
        db.query(Conversation.user_id, func.count(Conversation.id)).group_by(Conversation.user_id).all()
    )
    query_counts = dict(
        db.query(QueryLog.user_id, func.count(QueryLog.id))
        .filter(QueryLog.user_id.isnot(None))
        .group_by(QueryLog.user_id)
        .all()
    )

    items = [
        {
            "id": user.id,
            "full_name": user.full_name,
            "email": user.email,
            "role": user.role,
            "is_active": bool(user.is_active),
            "created_at": _format_iso(user.created_at),
            "documents_count": int(doc_counts.get(user.id, 0)),
            "conversations_count": int(conv_counts.get(user.id, 0)),
            "queries_count": int(query_counts.get(user.id, 0)),
        }
        for user in users
    ]

    return {"users": items, "total": len(items)}


@router.patch("/users/{user_id}/status")
def update_user_status(
    user_id: int,
    payload: UserStatusUpdateRequest,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
) -> Dict:
    """
    Activate or deactivate a user account. Protects against self-lockout and losing all admins.
    """
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if target.id == current_admin.id and not payload.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot deactivate your own administrator account.",
        )

    if target.role == "admin" and not payload.is_active:
        active_admins = (
            db.query(func.count(User.id))
            .filter(User.role == "admin", User.is_active.is_(True), User.id != target.id)
            .scalar()
            or 0
        )
        if active_admins < 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot deactivate the last active administrator account.",
            )

    target.is_active = bool(payload.is_active)
    db.commit()
    db.refresh(target)

    action = "admin.user.activate" if target.is_active else "admin.user.deactivate"
    record_activity(
        db,
        action=action,
        actor_user_id=current_admin.id,
        actor_email=current_admin.email,
        actor_role=current_admin.role,
        target_type="user",
        target_id=str(target.id),
        details=f"Set active={target.is_active} for '{target.email}'",
    )

    return {
        "id": target.id,
        "email": target.email,
        "role": target.role,
        "is_active": bool(target.is_active),
    }


@router.patch("/users/{user_id}/role")
def update_user_role(
    user_id: int,
    payload: UserRoleUpdateRequest,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
) -> Dict:
    """
    Promote or demote a user role cleanly with self-demotion and last-admin protection.
    """
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")

    if target.id == current_admin.id and payload.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot demote your own administrator account.",
        )

    if target.role == "admin" and payload.role != "admin":
        other_active_admins = (
            db.query(func.count(User.id))
            .filter(User.role == "admin", User.is_active.is_(True), User.id != target.id)
            .scalar()
            or 0
        )
        if other_active_admins < 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot demote the last active administrator account.",
            )

    previous_role = target.role
    target.role = payload.role
    db.commit()
    db.refresh(target)

    record_activity(
        db,
        action="admin.user.role_change",
        actor_user_id=current_admin.id,
        actor_email=current_admin.email,
        actor_role=current_admin.role,
        target_type="user",
        target_id=str(target.id),
        details=f"Changed role for '{target.email}' from '{previous_role}' to '{target.role}'",
    )

    return {
        "id": target.id,
        "email": target.email,
        "role": target.role,
        "is_active": bool(target.is_active),
    }


@router.get("/documents")
def list_documents_for_admin(
    search: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
) -> Dict:
    """
    List all uploaded documents across users with metadata only (never exposing document text).
    """
    query = db.query(Document, User).join(User, Document.user_id == User.id)
    if status_filter and status_filter != "all":
        query = query.filter(Document.processing_status == status_filter)
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            (Document.original_filename.ilike(pattern))
            | (Document.filename.ilike(pattern))
            | (User.email.ilike(pattern))
            | (User.full_name.ilike(pattern))
        )

    rows = query.order_by(Document.uploaded_at.desc(), Document.id.desc()).all()

    items = []
    for doc, owner in rows:
        items.append(
            {
                "id": doc.id,
                "document_id": doc.document_id or str(doc.id),
                "filename": doc.original_filename or doc.filename,
                "mime_type": doc.mime_type or doc.file_type,
                "file_size": int(doc.file_size or 0),
                "processing_status": doc.processing_status or doc.status,
                "uploaded_at": _format_iso(doc.uploaded_at),
                "page_count": _safe_pdf_page_count(doc),
                "owner": {
                    "id": owner.id,
                    "email": owner.email,
                    "full_name": owner.full_name,
                },
            }
        )

    return {"documents": items, "total": len(items)}


@router.delete("/documents/{document_id}")
def admin_delete_document(
    document_id: str,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
) -> Dict:
    """
    Delete a document permanently as administrator, removing physical file, FAISS vectors, and DB row.
    """
    doc = None
    if document_id.isdigit():
        doc = db.query(Document).filter(Document.id == int(document_id)).first()
    if doc is None:
        doc = db.query(Document).filter(Document.document_id == document_id).first()

    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    owner_id = doc.user_id
    doc_name = doc.original_filename or doc.filename or str(doc.id)
    doc_ref = str(doc.document_id or doc.id)

    storage_dir = settings.STORAGE_DIR / "vector_store" / f"user_{owner_id}"
    try:
        if storage_dir.exists():
            from app.rag.doc_processing.vector_store import VectorStore

            store = VectorStore(str(storage_dir))
            if doc.document_id:
                store.remove_document(str(doc.document_id))
            if doc.id:
                store.remove_document(str(doc.id))
    except Exception:
        pass

    document_service.delete_document(db, doc)

    record_activity(
        db,
        action="admin.document.delete",
        actor_user_id=current_admin.id,
        actor_email=current_admin.email,
        actor_role=current_admin.role,
        target_type="document",
        target_id=doc_ref,
        details=f"Admin deleted document '{doc_name}' (owner_user_id={owner_id})",
    )

    return {
        "document_id": doc_ref,
        "message": "Document deleted successfully.",
    }


@router.get("/analytics")
def get_query_analytics(
    db: Session = Depends(get_db),
) -> Dict:
    """
    Return real query analytics computed strictly from QueryLog and database metadata.
    """
    logs: List[QueryLog] = db.query(QueryLog).all()
    total_logs = len(logs)

    legacy_user_messages = (
        db.query(func.count(Message.id)).filter(Message.role == "user").scalar() or 0
    )

    today = _utc_today_date()
    days = [(today - timedelta(days=offset)).isoformat() for offset in range(13, -1, -1)]
    daily_counter = Counter()

    if total_logs > 0:
        success_count = sum(1 for log in logs if log.status == "success")
        abstained_count = sum(1 for log in logs if log.status == "abstained")
        failed_count = sum(1 for log in logs if log.status == "failed")
        latencies = [log.response_time_ms for log in logs if log.response_time_ms is not None]
        avg_response_time_ms = int(round(sum(latencies) / len(latencies))) if latencies else 0

        user_counts = Counter()
        doc_counts = Counter()
        for log in logs:
            ds = _date_str(log.created_at)
            if ds in days:
                daily_counter[ds] += 1
            if log.user_id is not None:
                user_counts[log.user_id] += 1
            if log.document_ids_json:
                try:
                    parsed = json.loads(log.document_ids_json)
                    if isinstance(parsed, list):
                        for doc_key in parsed:
                            if doc_key is not None:
                                doc_counts[str(doc_key)] += 1
                except Exception:
                    pass

        total_questions = total_logs
    else:
        total_questions = int(legacy_user_messages)
        success_count = int(legacy_user_messages)
        abstained_count = 0
        failed_count = 0
        avg_response_time_ms = 0
        user_counts = Counter()
        doc_counts = Counter()
        cutoff = datetime.now(timezone.utc) - timedelta(days=14)
        for (dt,) in (
            db.query(Message.created_at)
            .filter(Message.role == "user", Message.created_at >= cutoff)
            .all()
        ):
            ds = _date_str(dt)
            if ds in days:
                daily_counter[ds] += 1

    # Resolve top users cleanly without leaking secrets
    top_users = []
    if user_counts:
        top_ids = [uid for uid, _ in user_counts.most_common(5)]
        users_map = {
            u.id: u for u in db.query(User).filter(User.id.in_(top_ids)).all()
        }
        for uid, count in user_counts.most_common(5):
            u = users_map.get(uid)
            if u:
                top_users.append(
                    {
                        "user_id": u.id,
                        "email": u.email,
                        "full_name": u.full_name,
                        "query_count": int(count),
                    }
                )

    # Resolve top referenced documents cleanly without leaking document contents
    top_documents = []
    if doc_counts:
        all_docs = db.query(Document).all()
        doc_lookup: Dict[str, Document] = {}
        for d in all_docs:
            doc_lookup[str(d.id)] = d
            if d.document_id:
                doc_lookup[str(d.document_id)] = d

        for doc_key, count in doc_counts.most_common(5):
            d = doc_lookup.get(doc_key)
            top_documents.append(
                {
                    "document_id": doc_key,
                    "filename": (d.original_filename or d.filename) if d else f"Document {doc_key}",
                    "query_count": int(count),
                }
            )

    return {
        "summary": {
            "total_questions": int(total_questions),
            "success_count": int(success_count),
            "abstained_count": int(abstained_count),
            "failed_count": int(failed_count),
            "avg_response_time_ms": int(avg_response_time_ms),
        },
        "daily_queries": [{"date": day, "count": daily_counter[day]} for day in days],
        "top_active_users": top_users,
        "most_referenced_documents": top_documents,
    }


@router.get("/monitoring")
async def get_rag_monitoring(
    db: Session = Depends(get_db),
) -> Dict:
    """
    Perform real runtime probes and distinguish configured vs live operational status.
    """
    # 1. Database health probe
    db_status = "operational"
    db_detail = "SQLite/SQLAlchemy query probe succeeded (SELECT 1)."
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        db_status = "error"
        db_detail = f"Database probe failed: {type(exc).__name__}"

    # 2. Vector store / FAISS probe
    vs_root = settings.STORAGE_DIR / "vector_store"
    user_indexes = 0
    vs_status = "not_initialized"
    vs_detail = "No user FAISS index directories created yet."
    try:
        if vs_root.exists():
            user_dirs = [p for p in vs_root.iterdir() if p.is_dir()]
            user_indexes = len(user_dirs)
            faiss_files = list(vs_root.rglob("*.faiss")) + list(vs_root.rglob("index.*"))
            if faiss_files:
                vs_status = "operational"
                vs_detail = f"{len(faiss_files)} FAISS index artifact(s) across {user_indexes} user workspace(s)."
            else:
                vs_status = "configured"
                vs_detail = f"Vector store root exists ({user_indexes} user folder(s)), awaiting first indexed chunk."
        else:
            vs_status = "not_initialized"
    except Exception as exc:
        vs_status = "error"
        vs_detail = f"Vector store inspection error: {type(exc).__name__}"

    # 3. Document processing pipeline status
    processed_docs = (
        db.query(func.count(Document.id))
        .filter(Document.processing_status == "processed")
        .scalar()
        or 0
    )
    failed_docs = (
        db.query(func.count(Document.id))
        .filter(Document.processing_status == "failed")
        .scalar()
        or 0
    )
    doc_pipeline_status = "degraded" if failed_docs > 0 else "operational"

    # 4. Embedding model status (check importability + singleton cache without downloading)
    embed_status = "configured"
    embed_detail = f"Model '{settings.EMBEDDING_MODEL}' configured (lazy-loaded on first ingestion/query)."
    try:
        from app.rag.doc_processing import embedder as embedder_module

        if settings.EMBEDDING_MODEL in getattr(embedder_module, "_MODEL_CACHE", {}):
            embed_status = "operational"
            embed_detail = f"Model '{settings.EMBEDDING_MODEL}' loaded and cached in memory."
    except Exception as exc:
        embed_status = "error"
        embed_detail = f"Embedder module unavailable: {type(exc).__name__}"

    # 5. LLM API configured vs live connectivity check for active provider
    llm_provider = (os.getenv("LLM_PROVIDER") or settings.LLM_PROVIDER or "groq").strip().lower()
    llm_model = (os.getenv("LLM_MODEL") or settings.LLM_MODEL).strip()
    if llm_provider == "groq":
        provider_label = "Groq"
        key_name = "GROQ_API_KEY"
        api_key = (os.getenv("GROQ_API_KEY") or settings.GROQ_API_KEY or "").strip()
        base_url = (os.getenv("GROQ_BASE_URL") or settings.GROQ_BASE_URL).strip().rstrip("/")
    elif llm_provider == "openrouter":
        provider_label = "OpenRouter"
        key_name = "OPENROUTER_API_KEY"
        api_key = (os.getenv("OPENROUTER_API_KEY") or settings.OPENROUTER_API_KEY or "").strip()
        base_url = (os.getenv("OPENROUTER_BASE_URL") or settings.OPENROUTER_BASE_URL).strip().rstrip("/")
    else:
        provider_label = llm_provider or "Unknown"
        key_name = "LLM_PROVIDER"
        api_key = ""
        base_url = ""

    if llm_provider not in ("groq", "openrouter"):
        llm_status = "error"
        llm_detail = f"Unsupported LLM_PROVIDER '{llm_provider}'. Expected 'groq' or 'openrouter'."
    elif not api_key:
        llm_status = "not_configured"
        llm_detail = f"{key_name} is not set in environment."
    else:
        llm_status = "configured"
        llm_detail = f"{key_name} is configured for model '{llm_model}'."
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                resp = await client.get(
                    f"{base_url}/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
            if 200 <= resp.status_code < 300:
                available_ids = {
                    m.get("id")
                    for m in (resp.json().get("data") or [])
                    if isinstance(m, dict) and m.get("id")
                }
                if available_ids and llm_model not in available_ids:
                    llm_status = "error"
                    llm_detail = f"{provider_label} API reachable, but model '{llm_model}' was not found."
                else:
                    llm_status = "operational"
                    llm_detail = f"{provider_label} API reachable (HTTP {resp.status_code}) for '{llm_model}'."
            elif resp.status_code in (401, 403):
                llm_status = "error"
                llm_detail = f"{provider_label} rejected API key (HTTP {resp.status_code})."
            else:
                llm_status = "configured"
                llm_detail = f"Key configured; {provider_label} returned HTTP {resp.status_code}."
        except Exception as exc:
            llm_status = "configured"
            llm_detail = f"Key configured; live probe unreachable ({type(exc).__name__})."

    # 6. Recent failure logs
    failed_queries = (
        db.query(QueryLog)
        .filter(QueryLog.status == "failed")
        .order_by(QueryLog.created_at.desc(), QueryLog.id.desc())
        .limit(10)
        .all()
    )
    failed_doc_rows = (
        db.query(Document)
        .filter(Document.processing_status == "failed")
        .order_by(Document.uploaded_at.desc(), Document.id.desc())
        .limit(10)
        .all()
    )

    recent_errors = [
        {
            "source": "query",
            "id": q.id,
            "message": q.error_message or "Query pipeline failure",
            "timestamp": _format_iso(q.created_at),
        }
        for q in failed_queries
    ] + [
        {
            "source": "document_ingestion",
            "id": d.id,
            "message": f"Failed processing '{d.original_filename or d.filename}'",
            "timestamp": _format_iso(d.uploaded_at),
        }
        for d in failed_doc_rows
    ]
    recent_errors.sort(key=lambda item: item["timestamp"] or "", reverse=True)

    return {
        "components": {
            "backend": {
                "name": "Backend API",
                "status": "operational",
                "detail": "FastAPI application responding.",
            },
            "database": {
                "name": "Database",
                "status": db_status,
                "detail": db_detail,
            },
            "vector_store": {
                "name": "Vector Store (FAISS)",
                "status": vs_status,
                "detail": vs_detail,
                "user_workspaces": user_indexes,
            },
            "document_processing": {
                "name": "Document Processing",
                "status": doc_pipeline_status,
                "detail": f"{processed_docs} processed, {failed_docs} failed.",
                "processed": int(processed_docs),
                "failed": int(failed_docs),
            },
            "embedding_model": {
                "name": "Embedding Model",
                "status": embed_status,
                "detail": embed_detail,
            },
            "llm_api": {
                "name": f"LLM API ({provider_label})",
                "provider": llm_provider,
                "model": llm_model,
                "status": llm_status,
                "detail": llm_detail,
            },
        },
        "recent_errors": recent_errors[:12],
    }


@router.get("/feedback")
def list_feedback_for_admin(
    rating: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
) -> Dict:
    """
    Review user answer feedback and abstention / low-confidence signals.
    """
    query = db.query(Feedback, User).outerjoin(User, Feedback.user_id == User.id)
    if rating in ("helpful", "not_helpful"):
        query = query.filter(Feedback.rating == rating)
    if status_filter in ("open", "reviewed", "resolved"):
        query = query.filter(Feedback.status == status_filter)

    rows = query.order_by(Feedback.created_at.desc(), Feedback.id.desc()).all()

    total_feedback = db.query(func.count(Feedback.id)).scalar() or 0
    helpful_count = (
        db.query(func.count(Feedback.id)).filter(Feedback.rating == "helpful").scalar() or 0
    )
    not_helpful_count = (
        db.query(func.count(Feedback.id)).filter(Feedback.rating == "not_helpful").scalar() or 0
    )
    open_issues_count = (
        db.query(func.count(Feedback.id)).filter(Feedback.status == "open").scalar() or 0
    )
    abstained_queries_count = (
        db.query(func.count(QueryLog.id)).filter(QueryLog.status == "abstained").scalar() or 0
    )

    items = [
        {
            "id": fb.id,
            "user_id": fb.user_id,
            "user_email": owner.email if owner else None,
            "user_name": owner.full_name if owner else None,
            "conversation_id": fb.conversation_id,
            "message_id": fb.message_id,
            "rating": fb.rating,
            "issue_type": fb.issue_type,
            "comment": fb.comment,
            "status": fb.status,
            "created_at": _format_iso(fb.created_at),
        }
        for fb, owner in rows
    ]

    return {
        "summary": {
            "total_feedback": int(total_feedback),
            "helpful_count": int(helpful_count),
            "not_helpful_count": int(not_helpful_count),
            "open_issues_count": int(open_issues_count),
            "unanswered_or_low_confidence_count": int(abstained_queries_count),
        },
        "items": items,
    }


@router.patch("/feedback/{feedback_id}")
def update_feedback_status(
    feedback_id: int,
    payload: FeedbackStatusUpdateRequest,
    db: Session = Depends(get_db),
    current_admin: User = Depends(get_current_admin),
) -> Dict:
    """
    Update moderation/triage status on a user feedback item.
    """
    fb = db.query(Feedback).filter(Feedback.id == feedback_id).first()
    if not fb:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feedback entry not found.")

    fb.status = payload.status
    db.commit()
    db.refresh(fb)

    record_activity(
        db,
        action="admin.feedback.update",
        actor_user_id=current_admin.id,
        actor_email=current_admin.email,
        actor_role=current_admin.role,
        target_type="feedback",
        target_id=str(fb.id),
        details=f"Updated feedback #{fb.id} status to '{fb.status}'",
    )

    return {
        "id": fb.id,
        "status": fb.status,
    }


@router.get("/activity")
def list_activity_logs(
    action: Optional[str] = Query(default=None),
    actor_role: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> Dict:
    """
    Return chronological platform audit activity logs.
    """
    query = db.query(ActivityLog)
    if action and action.strip():
        query = query.filter(ActivityLog.action.ilike(f"%{action.strip()}%"))
    if actor_role in ("user", "admin"):
        query = query.filter(ActivityLog.actor_role == actor_role)

    rows = (
        query.order_by(ActivityLog.created_at.desc(), ActivityLog.id.desc())
        .limit(limit)
        .all()
    )

    return {
        "items": [_serialize_activity(item) for item in rows],
        "total": len(rows),
    }


@router.get("/settings")
def get_admin_settings() -> Dict:
    """
    Return non-secret runtime platform configuration for admin inspection.
    Never exposes API keys, secrets, or admin passwords.
    """
    admin_email_configured = bool(
        (settings.ADMIN_EMAIL or os.getenv("ADMIN_EMAIL") or "").strip()
    )
    llm_provider = (os.getenv("LLM_PROVIDER") or settings.LLM_PROVIDER or "groq").strip().lower()
    llm_model = (os.getenv("LLM_MODEL") or settings.LLM_MODEL).strip()
    groq_configured = bool((os.getenv("GROQ_API_KEY") or settings.GROQ_API_KEY or "").strip())
    openrouter_configured = bool(
        (os.getenv("OPENROUTER_API_KEY") or settings.OPENROUTER_API_KEY or "").strip()
    )
    llm_api_configured = (
        groq_configured if llm_provider == "groq"
        else openrouter_configured if llm_provider == "openrouter"
        else False
    )

    return {
        "app_name": settings.PROJECT_NAME,
        "debug": bool(settings.DEBUG),
        "llm_provider": llm_provider,
        "llm_model": llm_model,
        "llm_api_configured": llm_api_configured,
        "groq_configured": groq_configured,
        "openrouter_configured": openrouter_configured,
        "llm_max_input_tokens": settings.LLM_MAX_INPUT_TOKENS,
        "llm_max_completion_tokens": settings.LLM_MAX_COMPLETION_TOKENS,
        "llm_max_context_chars": settings.LLM_MAX_CONTEXT_CHARS,
        "embedding_model": settings.EMBEDDING_MODEL,
        "chunk_size": settings.CHUNK_SIZE,
        "chunk_overlap": settings.CHUNK_OVERLAP,
        "max_file_size_mb": settings.MAX_FILE_SIZE_MB,
        "allowed_extensions": sorted(list(settings.ALLOWED_DOCUMENT_EXTENSIONS)),
        "admin_credentials_configured": admin_email_configured,
        "access_token_expire_minutes": settings.ACCESS_TOKEN_EXPIRE_MINUTES,
    }
