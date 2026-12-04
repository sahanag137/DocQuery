"""
documents.py

API routes for document upload, listing, details, inline viewing,
secure download, and deletion.
"""
import logging

from starlette.concurrency import run_in_threadpool
from app.rag.doc_processing.ingest import ingest_document
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.core.config import settings
from app.database.connection import get_db
from app.models.document import Document
from app.models.user import User
from app.schemas.document import (
    DocumentHighlightRequest,
    DocumentHighlightResponse,
    DocumentResponse,
    DocumentUploadResponse,
    HighlightTargetResult,
)
from app.rag.doc_processing.highlighter import (
    get_cached_highlighted_pdf,
    highlight_pdf_targets,
    store_highlighted_pdf,
)
from app.services import document_service
from app.services.activity_service import record_activity
from app.services.document_service import _to_document_response
from app.utils.file_handler import range_request_response
logger = logging.getLogger(__name__)
router = APIRouter(prefix="/documents", tags=["documents"])


def _resolve_physical_file(doc: Document) -> Path:
    """Resolve physical document file on disk with backward-compatibility fallbacks."""
    if doc.file_path and Path(doc.file_path).is_file():
        return Path(doc.file_path)

    # Check storage/documents
    if doc.stored_filename:
        storage_path = settings.DOCUMENTS_DIR / doc.stored_filename
        if storage_path.is_file():
            return storage_path

    # Check matches in settings.DOCUMENTS_DIR by document_id or filename
    if doc.document_id:
        matches = list(settings.DOCUMENTS_DIR.glob(f"{doc.document_id}*"))
        if matches and matches[0].is_file():
            return matches[0]

    if doc.original_filename:
        matches = list(settings.DOCUMENTS_DIR.glob(f"*{doc.original_filename}*"))
        if matches and matches[0].is_file():
            return matches[0]

    # Check legacy data/documents directory
    legacy_dir = settings.DOCUMENTS_DIR.parents[1] / "data" / "documents"
    if legacy_dir.is_dir():
        if doc.document_id:
            matches = list(legacy_dir.glob(f"{doc.document_id}*"))
            if matches and matches[0].is_file():
                return matches[0]
        if doc.original_filename:
            matches = list(legacy_dir.glob(f"*{doc.original_filename}*"))
            if matches and matches[0].is_file():
                return matches[0]

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="The physical document file could not be found on the server.",
    )



@router.post(
    "/upload",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED
)
async def upload_document(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DocumentUploadResponse:

    """
    Upload and process a document using the RAG pipeline.
    Supports PDF, TXT and Markdown.
    """

    # 1. Save the uploaded file and database record.
    document = await document_service.save_uploaded_document(
        db=db,
        user_id=current_user.id,
        file=file
    )

    doc_id = document.document_id or str(document.id)

    resolved_name = (
        document.original_filename
        or document.filename
        or file.filename
        or "Uploaded document"
    )

    resolved_mime = (
        document.mime_type
        or document.file_type
        or "application/octet-stream"
    )

    # 2. Mark document as processing.
    document.processing_status = "processing"
    db.commit()
    db.refresh(document)

    # 3. Create a separate vector store for this user.
    storage_dir = (
        settings.STORAGE_DIR
        / "vector_store"
        / f"user_{current_user.id}"
    )

    try:
        # 4. Extract, chunk, embed and store document.
        file_path = _resolve_physical_file(document)

        chunk_count = await run_in_threadpool(
            ingest_document,
            file_path=str(file_path),
            document_id=doc_id,
            user_id=current_user.id,
            storage_dir=str(storage_dir),
            original_filename=resolved_name
        )

        # 5. Mark document as successfully processed.
        document.processing_status = "processed"
        db.commit()
        db.refresh(document)

        record_activity(
            db,
            action="document.upload",
            actor_user_id=current_user.id,
            actor_email=current_user.email,
            actor_role=current_user.role,
            target_type="document",
            target_id=str(doc_id),
            details=f"Uploaded and indexed '{resolved_name}' ({chunk_count} chunks)",
        )

        message = (
            f"File uploaded and processed successfully. "
            f"{chunk_count} chunks created."
        )

    except Exception:
        logger.exception(
            "Document ingestion failed for document %s",
            doc_id
        )

        document.processing_status = "failed"
        db.commit()
        db.refresh(document)

        record_activity(
            db,
            action="document.upload_failed",
            actor_user_id=current_user.id,
            actor_email=current_user.email,
            actor_role=current_user.role,
            target_type="document",
            target_id=str(doc_id),
            details=f"Upload processing failed for '{resolved_name}'",
        )

        message = (
            "File uploaded, but document processing failed. "
            "Please check the backend logs."
        )

    # 6. Return upload and processing information.
    return DocumentUploadResponse(
        id=document.id,
        document_id=doc_id,
        filename=resolved_name,
        original_filename=resolved_name,
        file_type=resolved_mime,
        mime_type=resolved_mime,
        status="uploaded",
        processing_status=document.processing_status,
        message=message
    )



@router.get("", response_model=List[DocumentResponse])
def list_documents(
    status_filter: Optional[str] = Query(None, alias="status"),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[DocumentResponse]:
    """
    List all documents uploaded by or accessible to the current user.
    """
    docs = document_service.get_user_documents(
        db, user_id=current_user.id, status_filter=status_filter, skip=skip, limit=limit
    )
    return [_to_document_response(d) for d in docs]


@router.get("/{document_id}", response_model=DocumentResponse)
def get_document_details(
    document_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DocumentResponse:
    """
    Retrieve metadata for a specific document by its ID.
    """
    doc = document_service.get_document_by_id_or_uuid(
        db, document_id, user_id=current_user.id
    )
    return _to_document_response(doc)


@router.get("/{document_id}/view")
def view_document_inline(
    document_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    """
    Stream a document for inline viewing (supports HTTP 206 Partial Content range requests).
    Ideal for PDF viewers embedded in the frontend UI.
    """
    doc = document_service.get_document_by_id_or_uuid(
        db, document_id, user_id=current_user.id
    )
    file_path = _resolve_physical_file(doc)
    return range_request_response(
        file_path=file_path,
        request=request,
        content_type=doc.mime_type,
        inline_filename=doc.original_filename,
    )


def _fill_missing_chunk_texts(
    doc: Document,
    user_id: int,
    targets: List[dict],
) -> List[dict]:
    """
    Backfill chunk_text from VectorStore by chunk_id if a caller (e.g. an older chat)
    did not supply chunk_text in its request.
    """
    if not any(
        not (t.get("highlight_text") or t.get("chunk_text") or "").strip()
        and t.get("chunk_id") is not None
        for t in targets
    ):
        return targets

    storage_dir = settings.STORAGE_DIR / "vector_store" / f"user_{user_id}"
    try:
        from app.rag.doc_processing.vector_store import VectorStore
        store = VectorStore(str(storage_dir))
        chunks = []
        if doc.document_id:
            chunks = store.get_document_chunks(str(doc.document_id))
        if not chunks and doc.id is not None:
            chunks = store.get_document_chunks(str(doc.id))
        chunk_by_id = {str(c.get("chunk_id")): c for c in chunks if c.get("chunk_id") is not None}
    except Exception:
        chunk_by_id = {}

    enriched = []
    for t in targets:
        item = dict(t)
        if not (item.get("chunk_text") or "").strip() and item.get("chunk_id") is not None:
            matched_chunk = chunk_by_id.get(str(item["chunk_id"]))
            if matched_chunk:
                item["chunk_text"] = matched_chunk.get("chunk_text") or matched_chunk.get("text") or ""
        enriched.append(item)
    return enriched


@router.post("/{document_id}/highlight", response_model=DocumentHighlightResponse)
async def create_highlighted_document(
    document_id: str,
    payload: DocumentHighlightRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> DocumentHighlightResponse:
    """
    Locate retrieved chunk text on the target PDF pages using PyMuPDF,
    create highlight annotations, cache the annotated PDF for this user,
    and return per-target match details plus the authenticated viewer URL.
    """
    doc = document_service.get_document_by_id_or_uuid(
        db, document_id, user_id=current_user.id
    )
    file_path = _resolve_physical_file(doc)
    doc_key = doc.document_id or str(doc.id)
    resolved_name = doc.original_filename or doc.filename or "Document"

    is_pdf = (
        file_path.suffix.lower() == ".pdf"
        or (doc.mime_type or "").lower() == "application/pdf"
    )
    raw_targets = [t.model_dump() for t in payload.targets]

    if not is_pdf:
        return DocumentHighlightResponse(
            document_id=doc_key,
            filename=resolved_name,
            total_pages=1,
            is_pdf=False,
            highlight_id=None,
            highlighted_pdf_url=None,
            results=[
                HighlightTargetResult(
                    chunk_id=t.get("chunk_id"),
                    page_number=int(t.get("page_number") or 1),
                    matched=False,
                    match_type="not_pdf",
                    highlight_count=0,
                    is_scanned=False,
                    reason="PDF annotation highlighting is only available for PDF files; showing text evidence.",
                )
                for t in raw_targets
            ],
        )

    targets = await run_in_threadpool(
        _fill_missing_chunk_texts, doc, current_user.id, raw_targets
    )

    try:
        pdf_bytes, total_pages, match_results = await run_in_threadpool(
            highlight_pdf_targets, file_path, targets
        )
    except Exception as exc:
        logger.exception("PDF highlight generation failed for document %s: %s", doc_key, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to process PDF for highlighting.",
        ) from exc

    highlight_id = store_highlighted_pdf(current_user.id, doc_key, pdf_bytes)

    return DocumentHighlightResponse(
        document_id=doc_key,
        filename=resolved_name,
        total_pages=total_pages,
        is_pdf=True,
        highlight_id=highlight_id,
        highlighted_pdf_url=f"/documents/{doc_key}/highlighted?highlight_id={highlight_id}",
        results=[HighlightTargetResult(**r) for r in match_results],
    )


@router.get("/{document_id}/highlighted")
async def get_highlighted_pdf(
    document_id: str,
    highlight_id: Optional[str] = Query(None),
    chunk_ids: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Response:
    """
    Serve an authenticated, PyMuPDF-highlighted PDF for inline viewing.
    Strictly verifies user ownership; falls back to regenerating highlights
    by chunk_ids or streaming the original PDF if cache expired.
    """
    doc = document_service.get_document_by_id_or_uuid(
        db, document_id, user_id=current_user.id
    )
    file_path = _resolve_physical_file(doc)
    doc_key = doc.document_id or str(doc.id)
    resolved_name = doc.original_filename or doc.filename or "document.pdf"

    pdf_bytes: Optional[bytes] = None
    if highlight_id:
        pdf_bytes = get_cached_highlighted_pdf(highlight_id, current_user.id, doc_key)

    if pdf_bytes is None and chunk_ids:
        # Regenerate highlights directly from VectorStore chunk IDs if cache expired
        id_list = [cid.strip() for cid in chunk_ids.split(",") if cid.strip()]
        storage_dir = settings.STORAGE_DIR / "vector_store" / f"user_{current_user.id}"
        targets = []
        try:
            from app.rag.doc_processing.vector_store import VectorStore
            store = VectorStore(str(storage_dir))
            chunks = store.get_document_chunks(doc_key) or (
                store.get_document_chunks(str(doc.id)) if doc.id else []
            )
            by_id = {str(c.get("chunk_id")): c for c in chunks}
            for idx, cid in enumerate(id_list):
                c = by_id.get(cid)
                if c:
                    targets.append({
                        "chunk_id": c.get("chunk_id"),
                        "page_number": int(c.get("page_number") or c.get("page") or 1),
                        "chunk_text": c.get("chunk_text") or c.get("text") or "",
                        "is_active": idx == 0,
                    })
        except Exception:
            targets = []

        if targets:
            pdf_bytes, _, _ = await run_in_threadpool(
                highlight_pdf_targets, file_path, targets
            )

    if pdf_bytes is None:
        pdf_bytes = file_path.read_bytes()

    return Response(
        content=pdf_bytes,
        media_type=doc.mime_type or "application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{resolved_name}"',
            "Cache-Control": "private, max-age=300",
        },
    )


@router.get("/{document_id}/download")
def download_document(
    document_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    """
    Download the original uploaded document as a file attachment.
    """
    doc = document_service.get_document_by_id_or_uuid(
        db, document_id, user_id=current_user.id
    )
    file_path = _resolve_physical_file(doc)
    return FileResponse(
        path=str(file_path),
        media_type=doc.mime_type,
        filename=doc.original_filename,
        headers={"Content-Disposition": f'attachment; filename="{doc.original_filename}"'},
    )


@router.delete("/{document_id}")
def delete_document(
    document_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, str]:
    """
    Permanently delete a document, its physical file, and its indexed chunks.
    """
    doc = document_service.get_document_by_id_or_uuid(
        db, document_id, user_id=current_user.id
    )

    # Purge from user's vector store if indexed
    storage_dir = settings.STORAGE_DIR / "vector_store" / f"user_{current_user.id}"
    try:
        from app.rag.doc_processing.vector_store import VectorStore
        store = VectorStore(str(storage_dir))
        if doc.document_id:
            store.remove_document(str(doc.document_id))
        if doc.id:
            store.remove_document(str(doc.id))
    except Exception as cleanup_err:
        logger.warning("Vector store cleanup warning for doc %s: %s", document_id, cleanup_err)

    doc_name = doc.original_filename or doc.filename or str(document_id)
    doc_target_id = str(doc.document_id or doc.id)
    document_service.delete_document(db, doc)
    record_activity(
        db,
        action="document.delete",
        actor_user_id=current_user.id,
        actor_email=current_user.email,
        actor_role=current_user.role,
        target_type="document",
        target_id=doc_target_id,
        details=f"Deleted document '{doc_name}'",
    )
    return {
        "document_id": str(document_id),
        "message": "Document deleted successfully.",
    }
