"""
Tests for DocQuery Exhaustive / Full-Document Analysis mode (complete TOC,
all chapters/subsections/headings, lists, tables, and full PDF scans).
"""

import io
from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np
import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.rag.doc_processing.vector_store import VectorStore
from app.rag.pipeline import RAGPipeline
from app.rag.retrieval.retriever import QueryIntent, detect_intent


def _make_pdf_bytes(pages_text: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages_text:
        page = doc.new_page()
        page.insert_text((72, 72), text, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


def test_detect_intent_routes_exhaustive_without_breaking_normal_rag():
    """Exhaustive prompts trigger EXHAUSTIVE intent while normal queries stay unchanged."""
    exhaustive_queries = [
        "I need the COMPLETE Table of Contents for the entire uploaded report, not just the entries found on page 5.",
        "List all chapters and subsections in this document.",
        "Extract all headings and subheadings from first page to last.",
        "Provide a complete list of tables in the entire PDF.",
        "Analyze the entire uploaded PDF and list every section.",
    ]
    for q in exhaustive_queries:
        intent, _ = detect_intent(q)
        assert intent == QueryIntent.EXHAUSTIVE, f"Expected EXHAUSTIVE for: {q}"

    # Existing intents must remain intact
    assert detect_intent("What is described on page 5?")[0] == QueryIntent.PAGE_SPECIFIC
    assert detect_intent("Summarize this document")[0] == QueryIntent.SUMMARY
    assert detect_intent("What are the key topics covered?")[0] == QueryIntent.TOPICS
    assert detect_intent("Compare TCP and UDP")[0] == QueryIntent.COMPARISON
    assert detect_intent("What is TCP/IP?")[0] == QueryIntent.FACTUAL


@pytest.mark.anyio
async def test_exhaustive_mode_reads_all_28_pages_in_order_under_token_budget(
    tmp_path: Path, monkeypatch
):
    """
    Simulate a 28-page report whose printed TOC on page 5 lists only 3 entries
    while Chapters 1-9 span pages 6-28; verify tight token budget runs ordered
    map-reduce across EVERY page and preserves PDF vs printed page labels.
    """
    store_dir = tmp_path / "vec_28"
    store = VectorStore(str(store_dir))

    pages = [
        ("Cover Page Title", 1),
        ("CERTIFICATE", 2),
        ("ACKNOWLEDGEMENT", 3),
        ("DECLARATION", 4),
        ("TABLE OF CONTENTS\n1 Introduction 1\n2 Objectives 2-3\n3 About water conservation 4", 5),
    ]
    for ch in range(1, 10):
        pdf_pg = 5 + ch * 2
        rep_pg = ch * 2
        pages.append(
            (
                f"{rep_pg - 1} | P a g e\nCHAPTER {ch}\nCHAPTER {ch} HEADING " + ("detail " * 80),
                pdf_pg - 1 if ch == 1 else pdf_pg,
            )
        )
    # Build clean 28 distinct pages (pages 6..28)
    all_chunks = []
    for pdf_p in range(1, 29):
        if pdf_p == 1:
            txt = "Report Cover Page"
        elif pdf_p == 2:
            txt = "CERTIFICATE"
        elif pdf_p == 3:
            txt = "ACKNOWLEDGEMENT"
        elif pdf_p == 4:
            txt = "DECLARATION"
        elif pdf_p == 5:
            txt = "TABLE OF CONTENTS\n1 Introduction 1\n2 Objectives 2-3\n3 About water conservation 4"
        else:
            report_p = pdf_p - 5
            txt = f"{report_p} | P a g e\n"
            if pdf_p in (6, 7, 9, 11, 13, 25, 26, 27, 28):
                ch_map = {6: 1, 7: 2, 9: 3, 11: 4, 13: 5, 25: 6, 26: 7, 27: 8, 28: 9}
                ch_no = ch_map[pdf_p]
                txt += f"CHAPTER {ch_no}\nSECTION TITLE {ch_no} "
            if pdf_p == 13:
                txt += "5.1 GREEN BODY\n5.1.1 POND AS A GREEN BODY "
            if pdf_p == 16:
                txt += "5.1.2 SPRINKLER IRRIGATION SYSTEM FOR GREEN BODY "
            if pdf_p == 20:
                txt += "5.2 BLUE BODY\n5.2.1 WELL AS A BLUE BODY "
            txt += "body text " * 70
        all_chunks.append(
            {
                "document_id": "nss_report",
                "filename": "5th_sem_nss_17.pdf",
                "source": "5th_sem_nss_17.pdf",
                "page": pdf_p,
                "page_number": pdf_p,
                "chunk_id": pdf_p - 1,
                "chunk_index": pdf_p - 1,
                "text": txt,
                "chunk_text": txt,
            }
        )

    embeddings = np.ones((len(all_chunks), 4), dtype="float32")
    store.create(embeddings, all_chunks)

    # Tighten token budget so map-reduce triggers across multiple ordered batches
    monkeypatch.setattr(settings, "LLM_MAX_INPUT_TOKENS", 1800)

    pipeline = RAGPipeline(storage_dir=str(store_dir))
    prompts_seen: list[str] = []

    async def fake_generate(prompt: str) -> str:
        prompts_seen.append(prompt)
        if "BATCH EXTRACTIONS:" in prompt:
            return "- Extracted headings verified from batch [PDF Page preserved]"
        return "Complete Table of Contents covering PDF Pages 1-28 (Chapters 1-9)."

    mock_gen = AsyncMock()
    mock_gen.generate.side_effect = fake_generate
    pipeline.generator = mock_gen

    res = await pipeline.ask(
        "I need the COMPLETE Table of Contents for the entire uploaded report, not just the entries found on page 5."
    )

    # Must run multiple batch calls + 1 synthesis call cleanly
    batch_prompts = [p for p in prompts_seen if "BATCH EXTRACTIONS:" in p]
    synth_prompts = [p for p in prompts_seen if "FINAL COMPLETE RESPONSE:" in p]
    assert len(batch_prompts) >= 2
    assert len(synth_prompts) == 1

    # Verify EVERY page (1..28) entered batches in ascending order, including Chapters 1 & 9
    combined_batch_inputs = "\n".join(batch_prompts)
    for pdf_p in range(1, 29):
        assert f"[Document: 5th_sem_nss_17.pdf | PDF Page: {pdf_p}]" in combined_batch_inputs
    assert "CHAPTER 1" in combined_batch_inputs
    assert "CHAPTER 9" in combined_batch_inputs
    assert "5.2.1 WELL AS A BLUE BODY" in combined_batch_inputs
    assert combined_batch_inputs.index("CHAPTER 1") < combined_batch_inputs.index("CHAPTER 9")

    # Verify all 28 pages are represented in returned source attribution
    source_pages = [s["page_number"] for s in res["sources"]]
    assert source_pages == list(range(1, 29))


@pytest.mark.anyio
async def test_exhaustive_mode_single_pass_for_small_multi_pdf(tmp_path: Path, monkeypatch):
    """Small multi-PDF sets complete in 1 LLM call preserving both PDFs and document order."""
    store_dir = tmp_path / "vec_multi"
    store = VectorStore(str(store_dir))

    chunks = [
        {"document_id": "docA", "filename": "DocA.pdf", "source": "DocA.pdf", "page": 1, "page_number": 1, "chunk_id": 0, "chunk_index": 0, "text": "1. Overview of DocA", "chunk_text": "1. Overview of DocA"},
        {"document_id": "docA", "filename": "DocA.pdf", "source": "DocA.pdf", "page": 2, "page_number": 2, "chunk_id": 1, "chunk_index": 1, "text": "2. Results in DocA", "chunk_text": "2. Results in DocA"},
        {"document_id": "docB", "filename": "DocB.pdf", "source": "DocB.pdf", "page": 1, "page_number": 1, "chunk_id": 2, "chunk_index": 0, "text": "1. Introduction of DocB", "chunk_text": "1. Introduction of DocB"},
        {"document_id": "docB", "filename": "DocB.pdf", "source": "DocB.pdf", "page": 2, "page_number": 2, "chunk_id": 3, "chunk_index": 1, "text": "2. Summary of DocB", "chunk_text": "2. Summary of DocB"},
    ]
    store.create(np.ones((4, 4), dtype="float32"), chunks)
    monkeypatch.setattr(settings, "LLM_MAX_INPUT_TOKENS", 5200)

    pipeline = RAGPipeline(storage_dir=str(store_dir))
    mock_gen = AsyncMock()
    mock_gen.generate.return_value = "Combined outline for DocA.pdf and DocB.pdf."
    pipeline.generator = mock_gen

    res = await pipeline.ask("List all headings across the entire uploaded PDFs.")
    mock_gen.generate.assert_called_once()
    sent_prompt = mock_gen.generate.call_args.args[0]
    assert "[Document: DocA.pdf | PDF Page: 1]" in sent_prompt
    assert "[Document: DocB.pdf | PDF Page: 2]" in sent_prompt
    assert len(res["sources"]) == 4


def test_exhaustive_query_e2e_via_api_and_pdf_highlighting(client: TestClient, user_one):
    """Upload a multi-page PDF via API, run exhaustive TOC query, and verify PDF highlighting works."""
    headers = user_one["headers"]
    pages = [
        "Title Page\nAnnual Project Report",
        "TABLE OF CONTENTS\n1 Introduction\n2 Methodology",
        "1 | P a g e\nCHAPTER 1\nINTRODUCTION\nWater system basics.",
        "2 | P a g e\nCHAPTER 2\nMETHODOLOGY\nSensor deployment approach.",
        "3 | P a g e\nCHAPTER 3\nCONCLUSION\nFinal project findings.",
    ]
    pdf_bytes = _make_pdf_bytes(pages)
    up_resp = client.post(
        "/documents/upload",
        files={"file": ("report.pdf", io.BytesIO(pdf_bytes), "application/pdf")},
        headers=headers,
    )
    assert up_resp.status_code == 201
    doc_id = up_resp.json()["document_id"]

    chat_id = client.post("/chats", headers=headers).json()["id"]
    client.post(f"/chats/{chat_id}/documents", json={"document_id": doc_id}, headers=headers)

    async def fake_groq(prompt: str) -> str:
        assert "CHAPTER 3" in prompt
        return (
            "1. CHAPTER 1: INTRODUCTION (PDF Page 3 / Report Page 1)\n"
            "2. CHAPTER 2: METHODOLOGY (PDF Page 4 / Report Page 2)\n"
            "3. CHAPTER 3: CONCLUSION (PDF Page 5 / Report Page 3)"
        )

    with patch("app.rag.pipeline.GroqGenerator.generate", side_effect=fake_groq):
        q_resp = client.post(
            f"/query/{chat_id}",
            json={
                "question": "Extract the COMPLETE Table of Contents across all chapters from first page to last.",
            },
            headers=headers,
        )

    assert q_resp.status_code == 200
    data = q_resp.json()
    assert "CHAPTER 3: CONCLUSION" in data["answer"]
    assert {s["page_number"] for s in data["sources"]} == {1, 2, 3, 4, 5}

    # Verify PDF highlighting endpoint still succeeds cleanly on Chapter 3 page
    hl_resp = client.post(
        f"/documents/{doc_id}/highlight",
        json={
            "targets": [
                {"page_number": 5, "chunk_text": "CHAPTER 3\nCONCLUSION", "is_active": True}
            ]
        },
        headers=headers,
    )
    assert hl_resp.status_code == 200
    hl_data = hl_resp.json()
    assert hl_data["results"][0]["matched"] is True
    assert hl_data["results"][0]["page_number"] == 5
