"""
document.py

Pydantic schemas for Document operations.
"""

from datetime import datetime
from typing import List, Optional, Union
from pydantic import BaseModel, ConfigDict, Field


class DocumentResponse(BaseModel):
    """Document details response."""
    id: int
    document_id: Optional[str] = None
    user_id: Optional[int] = None
    original_filename: str
    filename: Optional[str] = None
    stored_filename: Optional[str] = ""
    mime_type: str
    file_type: Optional[str] = None
    file_size: int
    processing_status: str
    status: Optional[str] = None
    uploaded_at: datetime
    upload_date: Optional[datetime] = None
    view_url: Optional[str] = None
    download_url: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class DocumentUploadResponse(BaseModel):
    """Response returned upon successful file upload."""
    id: int
    document_id: str
    filename: str
    original_filename: Optional[str] = None
    file_type: str
    mime_type: Optional[str] = None
    status: str
    processing_status: Optional[str] = None
    message: str

    model_config = ConfigDict(from_attributes=True)


class DocumentAssociateRequest(BaseModel):
    """Request payload to associate an existing document with a conversation."""
    document_id: str = Field(..., description="The ID (integer id or UUID string) of the document to associate")


class HighlightTargetRequest(BaseModel):
    """A single retrieved chunk target to locate and highlight inside a PDF."""
    chunk_id: Optional[Union[int, str]] = None
    page_number: int = Field(default=1, ge=1)
    chunk_text: Optional[str] = None
    highlight_text: Optional[str] = None
    is_active: bool = False


class DocumentHighlightRequest(BaseModel):
    """Request payload containing one or more chunk targets to highlight in a PDF."""
    targets: List[HighlightTargetRequest] = Field(default_factory=list)


class HighlightTargetResult(BaseModel):
    """Highlighting result status for an individual target chunk."""
    chunk_id: Optional[Union[int, str]] = None
    page_number: int
    matched: bool
    match_type: str
    highlight_count: int = 0
    is_scanned: bool = False
    reason: str = ""


class DocumentHighlightResponse(BaseModel):
    """Response metadata and URL for viewing a highlighted PDF."""
    document_id: str
    filename: str
    total_pages: int
    is_pdf: bool
    highlight_id: Optional[str] = None
    highlighted_pdf_url: Optional[str] = None
    results: List[HighlightTargetResult] = Field(default_factory=list)
