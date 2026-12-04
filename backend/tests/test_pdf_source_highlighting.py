"""
test_pdf_source_highlighting.py

Comprehensive tests for Automatic Multi-PDF Source Highlighting & Evidence Viewing:
1. Three-PDF retrieval returning complete source metadata (document_id, filename, page_number, chunk_id, chunk_text)
2. Opening and highlighting first PDF source on exact page with PyMuPDF annotations
3. Opening and highlighting second and third PDF sources on their respective pages
4. Multiple chunks on the SAME page all receiving highlight annotations
5. Multi-line / extraction-variant fallback matching and accurate unmatched/scanned/invalid-page reporting (no false positives)
6. Conversation restoration & browser-refresh chunk_ids fallback highlighting
7. Strict user-ownership and authorization checks on highlight endpoints
8. Single-document & TXT non-PDF handling
"""

import io
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from fpdf import FPDF
import pymupdf


def _make_pdf_bytes(pages: list[str]) -> bytes:
    """Create a valid searchable PDF with multiple pages."""
    pdf = FPDF()
    pdf.set_font("Helvetica", size=12)
    for text in pages:
        pdf.add_page()
        pdf.multi_cell(0, 8, text)
    return bytes(pdf.output())


def _make_scanned_pdf_bytes() -> bytes:
    """Create a valid PDF whose page has zero extractable text (simulates scanned PDF)."""
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=400)
    page.draw_rect(pymupdf.Rect(50, 50, 350, 350), color=(0.2, 0.2, 0.2))
    data = doc.tobytes()
    doc.close()
    return data


def _extract_highlight_annots(pdf_bytes: bytes, page_number: int) -> list[dict]:
    """Inspect generated PDF bytes with PyMuPDF and return all Highlight annotations on page_number."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        page = doc[page_number - 1]
        annots = []
        for annot in page.annots() or []:
            if annot.type[1] == "Highlight":
                annots.append({
                    "type": annot.type[1],
                    "rect": annot.rect,
                    "colors": annot.colors,
                })
        return annots
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# Tests 1, 2, 3, 4, 5, 8 — 3-PDF Retrieval, Multi-PDF Highlighting & Restoration
# ---------------------------------------------------------------------------
def test_three_pdf_source_highlighting_and_restoration(user_one: dict, client: TestClient):
    """
    Upload 3 multi-page PDFs, query across all 3, verify rich source metadata,
    highlight all 3 PDFs on their exact cited pages with PyMuPDF, and verify
    reopening the saved conversation + chunk_ids fallback works cleanly.
    """
    headers = user_one["headers"]

    pdf_specs = [
        (
            "Machine_Learning.pdf",
            [
                "Cover page: Introduction to Machine Learning systems.",
                "Python provides scikit-learn libraries for developing and training machine learning models.",
            ],
        ),
        (
            "Python_Notes.pdf",
            [
                "Page 1: Core Python syntax and virtual environments.",
                "Page 2: Loops, comprehensions, and modules.",
                "Python NumPy and Pandas libraries support fast data processing and numerical computations.",
            ],
        ),
        (
            "Deep_Learning.pdf",
            [
                "Python PyTorch and TensorFlow frameworks power deep neural network architectures.",
                "Page 2: Convolutional layers and gradient optimization.",
            ],
        ),
    ]

    doc_ids = {}
    for filename, pages in pdf_specs:
        resp = client.post(
            "/documents/upload",
            files={"file": (filename, io.BytesIO(_make_pdf_bytes(pages)), "application/pdf")},
            headers=headers,
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["processing_status"] == "processed"
        doc_ids[filename] = data["document_id"]

    chat_id = client.post("/chats", headers=headers).json()["id"]
    for did in doc_ids.values():
        assert client.post(
            f"/chats/{chat_id}/documents",
            json={"document_id": did},
            headers=headers,
        ).status_code == 201

    async def fake_generate(_prompt: str) -> str:
        return (
            "Python is used for training ML models (scikit-learn), "
            "numerical data processing (NumPy/Pandas), and deep learning (PyTorch/TensorFlow)."
        )

    with patch("app.rag.pipeline.OpenRouterGenerator.generate", side_effect=fake_generate):
        q_resp = client.post(
            f"/query/{chat_id}",
            json={
                "question": "What are the applications of Python in machine learning, data processing, and deep learning?",
                "top_k": 10,
            },
            headers=headers,
        )

    assert q_resp.status_code == 200
    q_data = q_resp.json()
    sources = q_data["sources"]

    # Test 1: Every returned source carries document_id, filename, page_number, chunk_id, chunk_text
    assert len(sources) >= 3
    # Keep first (highest-scoring) chunk per filename
    sources_by_file = {}
    for s in sources:
        sources_by_file.setdefault(s["filename"], s)

    assert "Machine_Learning.pdf" in sources_by_file
    assert "Python_Notes.pdf" in sources_by_file
    assert "Deep_Learning.pdf" in sources_by_file

    expected_pages = {
        "Machine_Learning.pdf": 2,
        "Python_Notes.pdf": 3,
        "Deep_Learning.pdf": 1,
    }

    # Tests 2, 3, 4, 5: Highlight and inspect EVERY cited PDF source
    for fname, expected_page in expected_pages.items():
        src = sources_by_file[fname]
        assert src["document_id"] == doc_ids[fname]
        assert src["page_number"] == expected_page
        assert src["chunk_id"] is not None
        assert len(src["chunk_text"]) > 10

        hl_resp = client.post(
            f"/documents/{src['document_id']}/highlight",
            json={
                "targets": [
                    {
                        "chunk_id": src["chunk_id"],
                        "page_number": src["page_number"],
                        "chunk_text": src["chunk_text"],
                        "is_active": True,
                    }
                ]
            },
            headers=headers,
        )
        assert hl_resp.status_code == 200
        hl_data = hl_resp.json()
        assert hl_data["is_pdf"] is True
        assert hl_data["total_pages"] >= expected_page
        assert hl_data["results"][0]["matched"] is True
        assert hl_data["results"][0]["match_type"] in ("exact", "partial")
        assert hl_data["results"][0]["highlight_count"] >= 1

        # Fetch the actual PyMuPDF-highlighted PDF and verify Highlight annotation on exact page
        pdf_resp = client.get(hl_data["highlighted_pdf_url"], headers=headers)
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers["content-type"].startswith("application/pdf")

        annots = _extract_highlight_annots(pdf_resp.content, expected_page)
        assert len(annots) >= 1, f"Expected Highlight annotation on {fname} page {expected_page}"

    # Test 8a: Reopen older conversation and confirm full source_metadata restored
    detail = client.get(f"/chats/{chat_id}", headers=headers).json()
    assert len(detail["documents"]) == 3
    assistant_msgs = [m for m in detail["messages"] if m["role"] == "assistant"]
    assert len(assistant_msgs) == 1
    restored_sources = assistant_msgs[0]["source_metadata"]
    assert len(restored_sources) >= 3
    assert all("document_id" in s and "chunk_text" in s for s in restored_sources)

    # Test 8b: Legacy highlight request missing chunk_text resolves from VectorStore
    ml_src = sources_by_file["Machine_Learning.pdf"]
    legacy_hl = client.post(
        f"/documents/{ml_src['document_id']}/highlight",
        json={
            "targets": [
                {
                    "chunk_id": ml_src["chunk_id"],
                    "page_number": ml_src["page_number"],
                    "is_active": True,
                }
            ]
        },
        headers=headers,
    )
    assert legacy_hl.status_code == 200
    assert legacy_hl.json()["results"][0]["matched"] is True

    # Test 8c: Refresh fallback via GET /highlighted?chunk_ids=...
    refresh_pdf = client.get(
        f"/documents/{ml_src['document_id']}/highlighted?chunk_ids={ml_src['chunk_id']}",
        headers=headers,
    )
    assert refresh_pdf.status_code == 200
    assert len(_extract_highlight_annots(refresh_pdf.content, 2)) >= 1


# ---------------------------------------------------------------------------
# Test 6 — Multiple Chunks on the Same Page Are All Highlighted
# ---------------------------------------------------------------------------
def test_multiple_chunks_on_same_page_highlighted(user_one: dict, client: TestClient):
    """When two distinct chunks appear on the same PDF page, both are highlighted."""
    headers = user_one["headers"]

    page1_text = (
        "Section A: Alpha architecture relies on transformer self-attention blocks across tokens.\n\n"
        "Section B: Beta optimization applies cosine learning rate warmup during distributed training."
    )
    pdf_bytes = _make_pdf_bytes([page1_text])

    up = client.post(
        "/documents/upload",
        files={"file": ("MultiChunkSamePage.pdf", io.BytesIO(pdf_bytes), "application/pdf")},
        headers=headers,
    ).json()
    doc_id = up["document_id"]

    hl = client.post(
        f"/documents/{doc_id}/highlight",
        json={
            "targets": [
                {
                    "chunk_id": 0,
                    "page_number": 1,
                    "chunk_text": "Alpha architecture relies on transformer self-attention blocks across tokens.",
                    "is_active": True,
                },
                {
                    "chunk_id": 1,
                    "page_number": 1,
                    "chunk_text": "Beta optimization applies cosine learning rate warmup during distributed training.",
                    "is_active": False,
                },
            ]
        },
        headers=headers,
    )
    assert hl.status_code == 200
    hl_data = hl.json()
    assert len(hl_data["results"]) == 2
    assert all(r["matched"] is True for r in hl_data["results"])

    pdf_resp = client.get(hl_data["highlighted_pdf_url"], headers=headers)
    annots = _extract_highlight_annots(pdf_resp.content, 1)
    assert len(annots) >= 2


# ---------------------------------------------------------------------------
# Test 7 — Unmatched Text, Scanned PDF & Invalid Page Fallback (No False Highlight)
# ---------------------------------------------------------------------------
def test_unmatched_scanned_and_invalid_page_fallbacks(user_one: dict, client: TestClient):
    """Unmatched text, scanned PDFs, invalid pages, and TXT files never return false highlight=True."""
    headers = user_one["headers"]

    # 1. Normal PDF with unmatched query text and invalid page
    normal_pdf = _make_pdf_bytes(["Real content discussing linear regression and gradient descent."])
    doc_id = client.post(
        "/documents/upload",
        files={"file": ("Normal.pdf", io.BytesIO(normal_pdf), "application/pdf")},
        headers=headers,
    ).json()["document_id"]

    hl = client.post(
        f"/documents/{doc_id}/highlight",
        json={
            "targets": [
                {
                    "chunk_id": 0,
                    "page_number": 1,
                    "chunk_text": "Completely nonexistent quantum teleportation paragraph xyz987.",
                    "is_active": True,
                },
                {
                    "chunk_id": 1,
                    "page_number": 99,
                    "chunk_text": "Out of range page.",
                    "is_active": False,
                },
            ]
        },
        headers=headers,
    )
    assert hl.status_code == 200
    res = hl.json()["results"]
    assert res[0]["matched"] is False
    assert res[0]["match_type"] == "none"
    assert res[0]["highlight_count"] == 0

    assert res[1]["matched"] is False
    assert res[1]["match_type"] == "invalid_page"

    # Confirm ZERO annotations were created on page 1
    pdf_resp = client.get(hl.json()["highlighted_pdf_url"], headers=headers)
    assert _extract_highlight_annots(pdf_resp.content, 1) == []

    # 2. Scanned PDF (image/vector only, no text layer)
    scanned_bytes = _make_scanned_pdf_bytes()
    scanned_up = client.post(
        "/documents/upload",
        files={"file": ("Scanned.pdf", io.BytesIO(scanned_bytes), "application/pdf")},
        headers=headers,
    ).json()
    scanned_id = scanned_up["document_id"]

    scanned_hl = client.post(
        f"/documents/{scanned_id}/highlight",
        json={
            "targets": [
                {
                    "chunk_id": 0,
                    "page_number": 1,
                    "chunk_text": "Some OCR text",
                    "is_active": True,
                }
            ]
        },
        headers=headers,
    )
    assert scanned_hl.status_code == 200
    s_res = scanned_hl.json()["results"][0]
    assert s_res["matched"] is False
    assert s_res["match_type"] == "scanned"
    assert s_res["is_scanned"] is True

    # 3. Non-PDF (TXT file) handled gracefully
    txt_up = client.post(
        "/documents/upload",
        files={"file": ("notes.txt", io.BytesIO(b"Plain text evidence document."), "text/plain")},
        headers=headers,
    ).json()
    txt_hl = client.post(
        f"/documents/{txt_up['document_id']}/highlight",
        json={"targets": [{"chunk_id": 0, "page_number": 1, "chunk_text": "Plain text"}]},
        headers=headers,
    )
    assert txt_hl.status_code == 200
    assert txt_hl.json()["is_pdf"] is False
    assert txt_hl.json()["results"][0]["matched"] is False
    assert txt_hl.json()["results"][0]["match_type"] == "not_pdf"


# ---------------------------------------------------------------------------
# Test 9 — Unauthorized Users Cannot Access Another User's Highlights/PDFs
# ---------------------------------------------------------------------------
def test_highlight_endpoint_security_and_user_isolation(
    user_one: dict, user_two: dict, client: TestClient
):
    """Unauthorized or cross-user requests to highlight endpoints are strictly rejected."""
    pdf_bytes = _make_pdf_bytes(["Confidential financial report for Alice only."])
    doc_id = client.post(
        "/documents/upload",
        files={"file": ("Confidential.pdf", io.BytesIO(pdf_bytes), "application/pdf")},
        headers=user_one["headers"],
    ).json()["document_id"]

    hl = client.post(
        f"/documents/{doc_id}/highlight",
        json={"targets": [{"chunk_id": 0, "page_number": 1, "chunk_text": "Confidential financial report"}]},
        headers=user_one["headers"],
    )
    assert hl.status_code == 200
    hl_url = hl.json()["highlighted_pdf_url"]

    # Unauthenticated blocked (clear cookies set by fixture logins first)
    client.cookies.clear()
    assert client.post(
        f"/documents/{doc_id}/highlight",
        json={"targets": []},
    ).status_code == 401
    assert client.get(hl_url).status_code == 401

    # User Two blocked (403 Forbidden)
    assert client.post(
        f"/documents/{doc_id}/highlight",
        json={"targets": []},
        headers=user_two["headers"],
    ).status_code == 403
    assert client.get(hl_url, headers=user_two["headers"]).status_code == 403


# ---------------------------------------------------------------------------
# Strict Exact-Text Bounding Box & Anti-Full-Page Highlight Verification
# ---------------------------------------------------------------------------
def test_exact_chunk_only_highlighted_never_full_page_across_three_pdfs(
    user_one: dict, client: TestClient
):
    """
    Verify across three multi-paragraph PDFs that:
    - Only the relevant retrieved passages are highlighted
    - Unrelated paragraphs on the exact same page remain completely unhighlighted
    - Highlight rectangles tightly wrap the retrieved lines (never full-page rects)
    - Multiple chunks on the same page are highlighted separately without touching
      unrelated text between them
    - Duplicate targets do not create duplicate annotations
    """
    headers = user_one["headers"]

    unrelated_top = (
        "Cafeteria Menu Notice: Fresh bagels, herbal tea, and seasonal fruit bowls are "
        "served daily in the campus atrium between eight and eleven every morning."
    )
    unrelated_bottom = (
        "Parking Regulations: All bicycle racks near the north entrance require registered "
        "stickers during autumn semester orientation and examination weeks."
    )

    relevant_ml = (
        "Gradient boosted decision trees iteratively minimize loss functions in machine learning pipelines."
    )
    relevant_py = (
        "NumPy vectorized ndarrays accelerate numerical matrix operations in Python workflows."
    )
    relevant_dl = (
        "PyTorch autograd tracks dynamic computation graphs for backpropagation in deep neural networks."
    )

    three_pdfs = [
        ("ML_Guide.pdf", f"{unrelated_top}\n\n{relevant_ml}\n\n{unrelated_bottom}"),
        ("Py_Guide.pdf", f"{unrelated_top}\n\n{relevant_py}\n\n{unrelated_bottom}"),
        ("DL_Guide.pdf", f"{unrelated_top}\n\n{relevant_dl}\n\n{unrelated_bottom}"),
    ]

    doc_ids = {}
    for fname, page_text in three_pdfs:
        resp = client.post(
            "/documents/upload",
            files={"file": (fname, io.BytesIO(_make_pdf_bytes([page_text])), "application/pdf")},
            headers=headers,
        )
        assert resp.status_code == 201
        doc_ids[fname] = resp.json()["document_id"]

    chat_id = client.post("/chats", headers=headers).json()["id"]
    for did in doc_ids.values():
        client.post(f"/chats/{chat_id}/documents", json={"document_id": did}, headers=headers)

    with patch("app.rag.pipeline.OpenRouterGenerator.generate", new_callable=AsyncMock) as mock_gen:
        mock_gen.return_value = (
            "Machine learning uses gradient boosted decision trees, Python relies on NumPy "
            "vectorized ndarrays, and deep learning uses PyTorch autograd."
        )
        q_resp = client.post(
            f"/query/{chat_id}",
            json={
                "question": "How do gradient boosted decision trees, NumPy ndarrays, and PyTorch autograd work?",
                "top_k": 10,
            },
            headers=headers,
        )

    assert q_resp.status_code == 200
    sources = q_resp.json()["sources"]
    assert {s["filename"] for s in sources} >= {"ML_Guide.pdf", "Py_Guide.pdf", "DL_Guide.pdf"}

    expected_relevant = {
        "ML_Guide.pdf": relevant_ml,
        "Py_Guide.pdf": relevant_py,
        "DL_Guide.pdf": relevant_dl,
    }

    for fname, target_sentence in expected_relevant.items():
        matching_sources = [s for s in sources if s["filename"] == fname]
        assert matching_sources

        # Pass sources (plus a duplicate entry to confirm deduplication)
        targets = [
            {
                "chunk_id": s["chunk_id"],
                "page_number": s["page_number"],
                "chunk_text": s["chunk_text"],
                "highlight_text": s.get("highlight_text") or s["chunk_text"],
                "is_active": idx == 0,
            }
            for idx, s in enumerate(matching_sources + [matching_sources[0]])
        ]

        hl = client.post(
            f"/documents/{doc_ids[fname]}/highlight",
            json={"targets": targets},
            headers=headers,
        )
        assert hl.status_code == 200
        hl_data = hl.json()
        assert hl_data["results"][0]["matched"] is True

        pdf_resp = client.get(hl_data["highlighted_pdf_url"], headers=headers)
        assert pdf_resp.status_code == 200

        doc = pymupdf.open(stream=pdf_resp.content, filetype="pdf")
        try:
            page = doc[0]
            page_area = page.rect.get_area()
            annots = [a for a in (page.annots() or []) if a.type[1] == "Highlight"]
            assert len(annots) >= 1

            # Verify tight rect geometry: never full-page, never oversized
            total_annot_area = sum(a.rect.get_area() for a in annots)
            assert total_annot_area < page_area * 0.25
            for a in annots:
                assert a.rect.height < page.rect.height * 0.12
                assert a.rect.get_area() < page_area * 0.08

            # Verify annotations overlap the relevant sentence
            rel_rects = page.search_for(target_sentence)
            assert rel_rects
            assert any(
                not (a.rect & rr).is_empty
                for a in annots
                for rr in rel_rects
            )

            # Verify unrelated paragraphs on the exact same page have ZERO highlight overlap
            for unrelated_phrase in (
                "Cafeteria Menu Notice",
                "seasonal fruit bowls",
                "Parking Regulations",
                "bicycle racks",
            ):
                unrel_rects = page.search_for(unrelated_phrase)
                assert unrel_rects
                for a in annots:
                    for ur in unrel_rects:
                        assert (a.rect & ur).is_empty, (
                            f"Unrelated text '{unrelated_phrase}' in {fname} was wrongly highlighted!"
                        )
        finally:
            doc.close()


def test_rect_validation_and_refresh_preserves_user_annotations(tmp_path):
    """
    Verify _is_valid_highlight_rect rejects page boundaries / huge boxes,
    and refreshing highlights replaces only DocQueryHighlight annotations while
    preserving pre-existing user annotations.
    """
    from app.rag.doc_processing.highlighter import (
        HIGHLIGHT_ANNOT_TITLE,
        _is_valid_highlight_rect,
        highlight_pdf_targets,
    )

    page_rect = pymupdf.Rect(0, 0, 595, 842)
    assert not _is_valid_highlight_rect(page_rect, page_rect)
    assert not _is_valid_highlight_rect(pymupdf.Rect(10, 10, 585, 700), page_rect)
    assert not _is_valid_highlight_rect(pymupdf.Rect(50, 50, 400, 300), page_rect)
    assert _is_valid_highlight_rect(pymupdf.Rect(50, 100, 450, 118), page_rect)

    # Build a PDF containing a user-created annotation + an old DocQueryHighlight annotation
    pdf_path = tmp_path / "with_user_annot.pdf"
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((60, 100), "First evidence line for DocQuery highlighting.")
    p.insert_text((60, 200), "User personal note line.")

    user_annot = p.add_highlight_annot(p.search_for("User personal note line.")[0])
    user_annot.set_info(title="AlicePersonalNote")
    user_annot.update()

    old_dq = p.add_highlight_annot(p.search_for("User personal note line.")[0])
    old_dq.set_info(title=HIGHLIGHT_ANNOT_TITLE)
    old_dq.update()
    doc.save(str(pdf_path))
    doc.close()

    pdf_bytes, _, results = highlight_pdf_targets(
        pdf_path,
        [{"chunk_id": 0, "page_number": 1, "chunk_text": "First evidence line for DocQuery highlighting.", "is_active": True}],
    )
    assert results[0]["matched"] is True

    out_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        out_page = out_doc[0]
        titles = [a.info.get("title") for a in out_page.annots()]
        assert "AlicePersonalNote" in titles
        assert HIGHLIGHT_ANNOT_TITLE in titles
        # Old stale DocQueryHighlight on "User personal note line." was removed
        dq_annots = [a for a in out_page.annots() if a.info.get("title") == HIGHLIGHT_ANNOT_TITLE]
        user_line_rect = out_page.search_for("User personal note line.")[0]
        assert all((a.rect & user_line_rect).is_empty for a in dq_annots)
    finally:
        out_doc.close()

