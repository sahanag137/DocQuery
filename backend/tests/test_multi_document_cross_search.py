"""
test_multi_document_cross_search.py

End-to-end tests covering all Multi-PDF Upload & Cross-Document Search scenarios:
1. Multiple PDF sequential upload & processing
2. Cross-document search retrieving chunks from multiple attached PDFs
3. Source attribution with accurate filenames and page numbers
4. Removing one document from a conversation (preserving library file & remaining search)
5. Attaching existing library documents to a conversation without duplicates
6. Multi-document conversation restoration & single-document summarization within multi-doc chat
7. Single-document backward compatibility
8. Error handling (invalid format, corrupted/failed processing, partial batch resilience)
9. Conversation isolation (unattached user documents excluded from retrieval)
"""

import io
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from fpdf import FPDF


def _make_pdf_bytes(pages: list[str]) -> bytes:
    """Create a valid PDF in memory with the given list of page texts."""
    pdf = FPDF()
    pdf.set_font("Helvetica", size=12)
    for text in pages:
        pdf.add_page()
        pdf.multi_cell(0, 8, text)
    return bytes(pdf.output())


# ---------------------------------------------------------------------------
# Test 1 — Multiple PDF Upload
# ---------------------------------------------------------------------------
def test_multiple_pdf_sequential_upload(user_one: dict, client: TestClient):
    """Upload three PDFs sequentially and verify all three process cleanly."""
    headers = user_one["headers"]

    specs = [
        ("Machine_Learning.pdf", ["Machine learning uses supervised and unsupervised models on datasets."]),
        ("Python_Notes.pdf", ["NumPy and Pandas are essential Python libraries for data manipulation."]),
        ("Deep_Learning.pdf", ["Convolutional neural networks excel at image recognition tasks."]),
    ]

    uploaded_ids = []
    for filename, pages in specs:
        pdf_bytes = _make_pdf_bytes(pages)
        resp = client.post(
            "/documents/upload",
            files={"file": (filename, io.BytesIO(pdf_bytes), "application/pdf")},
            headers=headers,
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["processing_status"] == "processed"
        assert data["original_filename"] == filename
        uploaded_ids.append(data["document_id"])

    assert len(set(uploaded_ids)) == 3

    list_resp = client.get("/documents", headers=headers)
    assert list_resp.status_code == 200
    names = {d["original_filename"] for d in list_resp.json()}
    assert {"Machine_Learning.pdf", "Python_Notes.pdf", "Deep_Learning.pdf"}.issubset(names)


# ---------------------------------------------------------------------------
# Test 2 & Test 3 — Cross-Document Search & Source Attribution
# ---------------------------------------------------------------------------
def test_cross_document_search_and_source_attribution(user_one: dict, client: TestClient):
    """Attach two distinct PDFs and verify a single query retrieves chunks and citations from both."""
    headers = user_one["headers"]

    ml_bytes = _make_pdf_bytes([
        "Chapter 1: Gradient boosting and random forests are top machine learning algorithms.",
        "Page 2: Feature engineering improves supervised classification accuracy.",
    ])
    py_bytes = _make_pdf_bytes([
        "Page 1: Python environment setup with virtual environments.",
        "Page 2: Pandas DataFrames and NumPy arrays power Python data workflows.",
    ])

    r1 = client.post(
        "/documents/upload",
        files={"file": ("Machine_Learning.pdf", io.BytesIO(ml_bytes), "application/pdf")},
        headers=headers,
    )
    r2 = client.post(
        "/documents/upload",
        files={"file": ("Python_Notes.pdf", io.BytesIO(py_bytes), "application/pdf")},
        headers=headers,
    )
    assert r1.status_code == 201 and r2.status_code == 201
    doc1_id = r1.json()["document_id"]
    doc2_id = r2.json()["document_id"]

    chat_resp = client.post("/chats", headers=headers)
    assert chat_resp.status_code == 201
    chat_id = chat_resp.json()["id"]

    for doc_id in (doc1_id, doc2_id):
        assoc = client.post(
            f"/chats/{chat_id}/documents",
            json={"document_id": doc_id},
            headers=headers,
        )
        assert assoc.status_code == 201

    captured_prompts: list[str] = []

    async def fake_generate(prompt: str) -> str:
        captured_prompts.append(prompt)
        return (
            "Random forests and gradient boosting are key ML algorithms (Machine_Learning.pdf), "
            "while Pandas and NumPy handle Python data workflows (Python_Notes.pdf)."
        )

    with patch("app.rag.pipeline.OpenRouterGenerator.generate", side_effect=fake_generate):
        q_resp = client.post(
            f"/query/{chat_id}",
            json={
                "question": "Which machine learning algorithms and Python libraries are discussed?",
                "top_k": 10,
            },
            headers=headers,
        )

    assert q_resp.status_code == 200
    q_data = q_resp.json()
    assert "Random forests" in q_data["answer"]
    assert "Pandas" in q_data["answer"]

    # Verify prompt sent to LLM contained context from BOTH PDFs
    assert len(captured_prompts) == 1
    assert "Machine_Learning.pdf" in captured_prompts[0]
    assert "Python_Notes.pdf" in captured_prompts[0]

    # Verify source attribution includes both filenames and page numbers
    source_pairs = {(s["source"], s["page"]) for s in q_data["sources"]}
    assert ("Machine_Learning.pdf", 1) in source_pairs or ("Machine_Learning.pdf", 2) in source_pairs
    assert ("Python_Notes.pdf", 2) in source_pairs or ("Python_Notes.pdf", 1) in source_pairs


# ---------------------------------------------------------------------------
# Test 4 — Remove One Document from Conversation
# ---------------------------------------------------------------------------
def test_remove_one_document_keeps_library_and_remaining_searchable(
    user_one: dict, client: TestClient
):
    """Removing one PDF from chat keeps it in library and keeps remaining PDF searchable."""
    headers = user_one["headers"]

    alpha_bytes = _make_pdf_bytes(["AlphaProtocol uses quantum key encryption version 42."])
    beta_bytes = _make_pdf_bytes(["BetaProtocol uses classical AES256 symmetric keys."])

    d1 = client.post(
        "/documents/upload",
        files={"file": ("Alpha.pdf", io.BytesIO(alpha_bytes), "application/pdf")},
        headers=headers,
    ).json()["document_id"]
    d2 = client.post(
        "/documents/upload",
        files={"file": ("Beta.pdf", io.BytesIO(beta_bytes), "application/pdf")},
        headers=headers,
    ).json()["document_id"]

    chat_id = client.post("/chats", headers=headers).json()["id"]
    client.post(f"/chats/{chat_id}/documents", json={"document_id": d1}, headers=headers)
    client.post(f"/chats/{chat_id}/documents", json={"document_id": d2}, headers=headers)

    # Remove Alpha.pdf from conversation
    del_resp = client.delete(f"/chats/{chat_id}/documents/{d1}", headers=headers)
    assert del_resp.status_code == 200

    # Alpha.pdf must STILL exist in the user's document library
    lib_docs = client.get("/documents", headers=headers).json()
    assert any(d["document_id"] == d1 for d in lib_docs)

    # Conversation should now only list Beta.pdf
    chat_docs = client.get(f"/chats/{chat_id}/documents", headers=headers).json()
    assert len(chat_docs) == 1
    assert chat_docs[0]["document_id"] == d2

    captured_prompts: list[str] = []

    async def fake_generate(prompt: str) -> str:
        captured_prompts.append(prompt)
        return "BetaProtocol uses AES256 symmetric keys."

    with patch("app.rag.pipeline.OpenRouterGenerator.generate", side_effect=fake_generate):
        q_resp = client.post(
            f"/query/{chat_id}",
            json={"question": "What encryption does BetaProtocol use?", "top_k": 10},
            headers=headers,
        )

    assert q_resp.status_code == 200
    assert len(captured_prompts) == 1
    assert "Beta.pdf" in captured_prompts[0]
    assert "Alpha.pdf" not in captured_prompts[0]


# ---------------------------------------------------------------------------
# Test 5 — Existing Document Attachment (Idempotent)
# ---------------------------------------------------------------------------
def test_attach_existing_library_documents_without_duplicates(
    user_one: dict, client: TestClient
):
    """Attaching existing documents repeatedly never creates duplicate associations."""
    headers = user_one["headers"]

    doc_a = client.post(
        "/documents/upload",
        files={"file": ("NotesA.txt", io.BytesIO(b"Topic A: Neural attention mechanisms."), "text/plain")},
        headers=headers,
    ).json()["document_id"]
    doc_b = client.post(
        "/documents/upload",
        files={"file": ("NotesB.md", io.BytesIO(b"# Topic B\nTransformer positional encoding."), "text/markdown")},
        headers=headers,
    ).json()["document_id"]

    chat_id = client.post("/chats", headers=headers).json()["id"]

    # Attach both, plus re-attach doc_a
    assert client.post(f"/chats/{chat_id}/documents", json={"document_id": doc_a}, headers=headers).status_code == 201
    assert client.post(f"/chats/{chat_id}/documents", json={"document_id": doc_b}, headers=headers).status_code == 201
    assert client.post(f"/chats/{chat_id}/documents", json={"document_id": doc_a}, headers=headers).status_code == 201

    chat_docs = client.get(f"/chats/{chat_id}/documents", headers=headers).json()
    assert len(chat_docs) == 2
    assert {d["document_id"] for d in chat_docs} == {doc_a, doc_b}


# ---------------------------------------------------------------------------
# Test 6 — Conversation Restoration & Individual Summarize in Multi-Doc Chat
# ---------------------------------------------------------------------------
def test_restore_multi_document_conversation_and_single_doc_summarize(
    user_one: dict, client: TestClient
):
    """GET /chats/{id} restores ALL attached PDFs & messages; summarize targets one PDF only."""
    headers = user_one["headers"]

    doc1 = client.post(
        "/documents/upload",
        files={"file": ("One.pdf", io.BytesIO(_make_pdf_bytes(["Document One focuses on solar energy."])), "application/pdf")},
        headers=headers,
    ).json()["document_id"]
    doc2 = client.post(
        "/documents/upload",
        files={"file": ("Two.pdf", io.BytesIO(_make_pdf_bytes(["Document Two focuses on wind turbines."])), "application/pdf")},
        headers=headers,
    ).json()["document_id"]
    doc3 = client.post(
        "/documents/upload",
        files={"file": ("Three.pdf", io.BytesIO(_make_pdf_bytes(["Document Three focuses on hydro power."])), "application/pdf")},
        headers=headers,
    ).json()["document_id"]

    chat_id = client.post("/chats", headers=headers).json()["id"]
    for doc_id in (doc1, doc2, doc3):
        client.post(f"/chats/{chat_id}/documents", json={"document_id": doc_id}, headers=headers)

    with patch("app.rag.pipeline.OpenRouterGenerator.generate", new_callable=AsyncMock) as mock_gen:
        mock_gen.return_value = "The documents cover solar energy, wind turbines, and hydro power."
        q_resp = client.post(
            f"/query/{chat_id}",
            json={"question": "What renewable sources are discussed across these PDFs?", "top_k": 10},
            headers=headers,
        )
        assert q_resp.status_code == 200

        # Individual summarization targets ONLY doc2 (Two.pdf)
        mock_gen.return_value = "Summary of Two.pdf: Focuses on wind turbines."
        sum_resp = client.post(f"/query/{chat_id}/summarize/{doc2}", headers=headers)
        assert sum_resp.status_code == 200
        assert all(s["source"] == "Two.pdf" for s in sum_resp.json()["sources"])

    # Restore full conversation
    detail = client.get(f"/chats/{chat_id}", headers=headers).json()
    restored_ids = {d["document_id"] for d in detail["documents"]}
    assert restored_ids == {doc1, doc2, doc3}
    assert len(detail["messages"]) == 4  # 2 user + 2 assistant messages
    assert detail["messages"][1]["source_metadata"] is not None


# ---------------------------------------------------------------------------
# Test 7 — Single Document Compatibility
# ---------------------------------------------------------------------------
def test_single_document_workflow_still_works(user_one: dict, client: TestClient):
    """Single-PDF workflow remains completely compatible."""
    headers = user_one["headers"]

    pdf_bytes = _make_pdf_bytes(["DocQuery supports single-document question answering cleanly."])
    doc_id = client.post(
        "/documents/upload",
        files={"file": ("Single.pdf", io.BytesIO(pdf_bytes), "application/pdf")},
        headers=headers,
    ).json()["document_id"]

    chat_id = client.post("/chats", headers=headers).json()["id"]
    client.post(f"/chats/{chat_id}/documents", json={"document_id": doc_id}, headers=headers)

    with patch("app.rag.pipeline.OpenRouterGenerator.generate", new_callable=AsyncMock) as mock_gen:
        mock_gen.return_value = "Yes, DocQuery supports single-document QA."
        resp = client.post(
            f"/query/{chat_id}",
            json={"question": "What does DocQuery support?", "top_k": 10},
            headers=headers,
        )
    assert resp.status_code == 200
    assert resp.json()["sources"][0]["source"] == "Single.pdf"


# ---------------------------------------------------------------------------
# Test 8 — Error Handling & Partial Failures
# ---------------------------------------------------------------------------
def test_error_handling_and_partial_upload_resilience(user_one: dict, client: TestClient):
    """Invalid format fails cleanly, corrupted PDF marks failed, valid PDF stays searchable."""
    headers = user_one["headers"]

    # 1. Invalid extension rejected with HTTP 400
    bad_ext = client.post(
        "/documents/upload",
        files={"file": ("malware.exe", io.BytesIO(b"MZ..."), "application/octet-stream")},
        headers=headers,
    )
    assert bad_ext.status_code == 400

    # 2. Corrupted PDF returns HTTP 201 with processing_status == 'failed'
    corrupt_pdf = client.post(
        "/documents/upload",
        files={"file": ("broken.pdf", io.BytesIO(b"not-a-valid-pdf"), "application/pdf")},
        headers=headers,
    )
    assert corrupt_pdf.status_code == 201
    broken_data = corrupt_pdf.json()
    assert broken_data["processing_status"] == "failed"

    # 3. Valid PDF uploaded alongside the failed one remains usable
    valid_pdf = client.post(
        "/documents/upload",
        files={"file": ("Healthy.pdf", io.BytesIO(_make_pdf_bytes(["Healthy document content is valid."])), "application/pdf")},
        headers=headers,
    )
    assert valid_pdf.status_code == 201
    healthy_id = valid_pdf.json()["document_id"]
    assert valid_pdf.json()["processing_status"] == "processed"

    chat_id = client.post("/chats", headers=headers).json()["id"]
    client.post(f"/chats/{chat_id}/documents", json={"document_id": broken_data["document_id"]}, headers=headers)
    client.post(f"/chats/{chat_id}/documents", json={"document_id": healthy_id}, headers=headers)

    with patch("app.rag.pipeline.OpenRouterGenerator.generate", new_callable=AsyncMock) as mock_gen:
        mock_gen.return_value = "Healthy document content is valid."
        q_resp = client.post(
            f"/query/{chat_id}",
            json={"question": "Is the healthy document content valid?", "top_k": 10},
            headers=headers,
        )
    assert q_resp.status_code == 200
    assert all(s["source"] == "Healthy.pdf" for s in q_resp.json()["sources"])


# ---------------------------------------------------------------------------
# Test 9 — Conversation Isolation
# ---------------------------------------------------------------------------
def test_conversation_isolation_excludes_unattached_documents(
    user_one: dict, client: TestClient
):
    """Querying a conversation searches ONLY its attached documents, not other library docs."""
    headers = user_one["headers"]

    attached_bytes = _make_pdf_bytes(["AttachedDoc discusses public API design patterns."])
    unrelated_bytes = _make_pdf_bytes(["SecretUnattachedDoc contains confidential launch code ZULU999."])

    attached_id = client.post(
        "/documents/upload",
        files={"file": ("AttachedDoc.pdf", io.BytesIO(attached_bytes), "application/pdf")},
        headers=headers,
    ).json()["document_id"]
    _unrelated_id = client.post(
        "/documents/upload",
        files={"file": ("SecretUnattachedDoc.pdf", io.BytesIO(unrelated_bytes), "application/pdf")},
        headers=headers,
    ).json()["document_id"]

    chat_id = client.post("/chats", headers=headers).json()["id"]
    client.post(f"/chats/{chat_id}/documents", json={"document_id": attached_id}, headers=headers)

    captured_prompts: list[str] = []

    async def fake_generate(prompt: str) -> str:
        captured_prompts.append(prompt)
        return "I couldn't find enough relevant information in the provided documents to answer this question."

    with patch("app.rag.pipeline.OpenRouterGenerator.generate", side_effect=fake_generate):
        q_resp = client.post(
            f"/query/{chat_id}",
            json={"question": "What is the confidential launch code ZULU999?", "top_k": 10},
            headers=headers,
        )

    assert q_resp.status_code == 200
    data = q_resp.json()
    # Must not leak anything from SecretUnattachedDoc.pdf
    assert all(s["source"] != "SecretUnattachedDoc.pdf" for s in data["sources"])
    for prompt in captured_prompts:
        assert "ZULU999" not in prompt
        assert "SecretUnattachedDoc.pdf" not in prompt
