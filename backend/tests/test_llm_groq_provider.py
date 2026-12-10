"""
Comprehensive tests for Groq free-tier migration, OpenRouter rollback,
error/quota/Retry-After handling, multi-PDF context budgeting, admin monitoring,
and end-to-end RAG workflows without hitting paid OpenRouter APIs.
"""

import io
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.conversation import Conversation
from app.models.conversation_document import ConversationDocument
from app.models.document import Document
from app.rag.generation.context_builder import build_context
from app.rag.generation.generator import (
    GroqGenerator,
    LLMConfigurationError,
    LLMProviderError,
    LLMRateLimitError,
    OpenRouterGenerator,
    create_llm_generator,
)
from app.rag.pipeline import RAGPipeline, _pack_chunks_into_batches
from app.services import auth_service


def _fake_http_response(
    status_code: int,
    json_body=None,
    headers=None,
    text: str = "",
) -> httpx.Response:
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    if json_body is not None:
        return httpx.Response(
            status_code=status_code,
            json=json_body,
            headers=headers or {},
            request=req,
        )
    return httpx.Response(
        status_code=status_code,
        text=text,
        headers=headers or {},
        request=req,
    )


def test_provider_selection_and_openrouter_rollback(monkeypatch):
    """Factory selects Groq by default, allows explicit OpenRouter rollback, and rejects invalid providers."""
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_dummy_key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or_test_dummy_key")

    gen_default = create_llm_generator(provider="groq", model="openai/gpt-oss-120b")
    assert isinstance(gen_default, GroqGenerator)
    assert gen_default.url == "https://api.groq.com/openai/v1/chat/completions"
    assert gen_default.model == "openai/gpt-oss-120b"

    gen_rollback = create_llm_generator(provider="openrouter", model="openai/gpt-4o-mini")
    assert isinstance(gen_rollback, OpenRouterGenerator)
    assert gen_rollback.url == "https://openrouter.ai/api/v1/chat/completions"
    assert gen_rollback.model == "openai/gpt-4o-mini"

    with pytest.raises(LLMConfigurationError):
        create_llm_generator(provider="unknown-provider", model="foo")


def test_missing_groq_key_never_falls_back_to_openrouter(monkeypatch):
    """Missing GROQ_API_KEY must raise LLMConfigurationError even if OPENROUTER_API_KEY is present."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(settings, "GROQ_API_KEY", None)
    monkeypatch.setenv("OPENROUTER_API_KEY", "or_test_should_not_be_used")
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")

    with pytest.raises(LLMConfigurationError, match="GROQ_API_KEY"):
        create_llm_generator(provider="groq", model="openai/gpt-oss-120b")


@pytest.mark.anyio
async def test_groq_generation_payload_and_zero_openrouter_calls(monkeypatch):
    """GroqGenerator sends OpenAI-compatible payload to api.groq.com and never calls openrouter.ai."""
    captured = {}

    async def fake_post(self, url, headers=None, json=None, **kwargs):
        captured["url"] = url
        captured["headers"] = headers
        captured["json"] = json
        assert "openrouter.ai" not in url
        return _fake_http_response(
            200,
            {"choices": [{"message": {"content": "TCP/IP uses 4 layers (Page 2)."}}]},
        )

    gen = GroqGenerator(
        api_key="gsk_test_123",
        model="openai/gpt-oss-120b",
        reasoning_effort="low",
        max_completion_tokens=1500,
    )
    with patch.object(httpx.AsyncClient, "post", new=fake_post):
        result = await gen.generate("Explain TCP/IP layers.")

    assert result == "TCP/IP uses 4 layers (Page 2)."
    assert captured["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert captured["json"]["model"] == "openai/gpt-oss-120b"
    assert captured["json"]["max_completion_tokens"] == 1500
    assert captured["json"]["reasoning_effort"] == "low"


@pytest.mark.anyio
async def test_groq_rate_limit_retry_after_and_daily_quota_no_retry():
    """Transient 429 retries honoring Retry-After; daily quota 429 fails fast without looping."""
    call_count = 0
    sleep_durations = []

    async def transient_then_ok(self, url, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return _fake_http_response(
                429,
                {"error": {"message": "Rate limit reached for TPM"}},
                headers={"retry-after": "1"},
            )
        return _fake_http_response(
            200,
            {"choices": [{"message": {"content": "Recovered answer"}}]},
        )

    async def fake_sleep(seconds):
        sleep_durations.append(seconds)

    gen = GroqGenerator(api_key="gsk_test", model="openai/gpt-oss-120b", max_retries=2)
    with patch.object(httpx.AsyncClient, "post", new=transient_then_ok), patch(
        "app.rag.generation.generator.asyncio.sleep", new=fake_sleep
    ):
        ans = await gen.generate("Test prompt")

    assert ans == "Recovered answer"
    assert call_count == 2
    assert len(sleep_durations) == 1 and 1.0 <= sleep_durations[0] <= 1.5

    # Exhausted daily quota must NOT retry
    daily_calls = 0

    async def daily_quota_429(self, url, **kwargs):
        nonlocal daily_calls
        daily_calls += 1
        return _fake_http_response(
            429,
            {"error": {"message": "Rate limit reached on tokens per day (TPD)"}},
            headers={"retry-after": "1200"},
        )

    with patch.object(httpx.AsyncClient, "post", new=daily_quota_429):
        with pytest.raises(LLMRateLimitError) as exc_info:
            await gen.generate("Test daily limit")

    assert exc_info.value.is_daily_limit is True
    assert daily_calls == 1


@pytest.mark.anyio
async def test_groq_error_matrix_invalid_model_413_timeout_never_leaks_key():
    """404 invalid model, 413 oversized payload, and timeouts raise clear errors without keys."""
    secret_key = "gsk_super_secret_do_not_leak"
    gen = GroqGenerator(api_key=secret_key, model="invalid/model-id", max_retries=0)

    async def return_404(self, url, **kwargs):
        return _fake_http_response(404, {"error": {"message": "Model not found"}})

    with patch.object(httpx.AsyncClient, "post", new=return_404):
        with pytest.raises(LLMProviderError) as exc_404:
            await gen.generate("Hello")
    assert exc_404.value.status_code == 404
    assert secret_key not in str(exc_404.value)

    async def return_413(self, url, **kwargs):
        return _fake_http_response(413, {"error": {"message": "Request too large for TPM"}})

    with patch.object(httpx.AsyncClient, "post", new=return_413):
        with pytest.raises(LLMProviderError) as exc_413:
            await gen.generate("Too huge")
    assert exc_413.value.status_code == 413

    async def raise_timeout(self, url, **kwargs):
        raise httpx.ReadTimeout("timed out")

    with patch.object(httpx.AsyncClient, "post", new=raise_timeout):
        with pytest.raises(LLMProviderError, match="timed out"):
            await gen.generate("Slow query")


def test_context_builder_preserves_multi_pdf_balance_under_token_budget():
    """Document-balanced interleaving keeps evidence from all 3 PDFs even under a tight token budget."""
    results = [
        {"document_id": "doc1", "filename": "DocA.pdf", "page_number": 1, "text": "DocA primary topic " + ("alpha " * 90)},
        {"document_id": "doc1", "filename": "DocA.pdf", "page_number": 2, "text": "DocA secondary topic " + ("beta " * 90)},
        {"document_id": "doc2", "filename": "DocB.pdf", "page_number": 3, "text": "DocB vital networking " + ("gamma " * 60)},
        {"document_id": "doc3", "filename": "DocC.pdf", "page_number": 5, "text": "DocC code example " + ("delta " * 60)},
    ]
    ctx = build_context(results, max_characters=5000, max_tokens=500)
    assert "[Document: DocA.pdf | Page: 1]" in ctx
    assert "[Document: DocB.pdf | Page: 3]" in ctx
    assert "[Document: DocC.pdf | Page: 5]" in ctx


def test_summarization_batching_respects_token_budget():
    """Dense chunks exceeding token cap split dynamically into multiple safe batches."""
    chunks = [
        {"page": i + 1, "text": f"Page {i+1}: " + ("word " * 250)}
        for i in range(6)
    ]
    batches = _pack_chunks_into_batches(chunks, max_chunks_per_batch=10, max_batch_tokens=800)
    assert len(batches) > 1
    assert sum(len(b) for b in batches) == 6


def test_query_endpoint_maps_groq_errors_and_passes_provider_config(
    client: TestClient, db_session: Session, user_one, test_temp_dir: Path, monkeypatch
):
    """POST /query passes configured provider/model and returns 429 or 503 cleanly on Groq errors."""
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "LLM_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-120b")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(settings, "GROQ_API_KEY", None)

    sample = test_temp_dir / "networking.txt"
    sample.write_text("TCP/IP defines Application, Transport, Internet, and Network Access layers.", encoding="utf-8")

    doc = Document(
        user_id=user_one["user"]["id"],
        original_filename="networking.txt",
        stored_filename="networking.txt",
        file_path=str(sample),
        mime_type="text/plain",
        file_size=sample.stat().st_size,
        processing_status="processed",
        filename="networking.txt",
        file_type="text/plain",
        status="processed",
        document_id="doc-net-1",
    )
    db_session.add(doc)
    convo = Conversation(user_id=user_one["user"]["id"], title="Net Chat")
    db_session.add(convo)
    db_session.flush()
    db_session.add(ConversationDocument(conversation_id=convo.id, document_id=doc.id))
    db_session.commit()

    # 1. Mock high-scoring retrieval + missing GROQ_API_KEY -> 503 cleanly (no OpenRouter fallback)
    fake_chunks = [
        {
            "document_id": "doc-net-1",
            "filename": "networking.txt",
            "source": "networking.txt",
            "page_number": 1,
            "page": 1,
            "chunk_id": 0,
            "chunk_text": "TCP/IP defines four layers.",
            "text": "TCP/IP defines four layers.",
            "score": 0.85,
        }
    ]
    with patch("app.rag.retrieval.retriever.Retriever.retrieve", return_value=fake_chunks):
        res_503 = client.post(
            f"/query/{convo.id}",
            headers=user_one["headers"],
            json={"question": "Explain TCP/IP layers."},
        )
    assert res_503.status_code == 503
    assert "GROQ_API_KEY" in res_503.json()["detail"]

    # 2. Mock rate limit -> HTTP 429 with Retry-After header
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_dummy")
    with patch("app.rag.retrieval.retriever.Retriever.retrieve", return_value=fake_chunks), patch(
        "app.rag.pipeline.GroqGenerator.generate",
        new=AsyncMock(side_effect=LLMRateLimitError("Groq rate limit reached.", retry_after=12)),
    ):
        res_429 = client.post(
            f"/query/{convo.id}",
            headers=user_one["headers"],
            json={"question": "Explain TCP/IP layers."},
        )
    assert res_429.status_code == 429
    assert res_429.headers.get("Retry-After") == "12"


def test_admin_monitoring_probes_groq_and_reports_active_provider(
    client: TestClient, db_session: Session, monkeypatch
):
    """Admin monitoring probes Groq /models when GROQ_API_KEY is configured and never leaks keys."""
    admin_email = "admin.groq@example.com"
    admin_pass = "GroqAdmin!2026"
    monkeypatch.setenv("ADMIN_EMAIL", admin_email)
    monkeypatch.setenv("ADMIN_PASSWORD", admin_pass)
    monkeypatch.setattr(settings, "ADMIN_EMAIL", admin_email)
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", admin_pass)
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setattr(settings, "LLM_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_live_probe_secret")

    auth_service.ensure_predefined_admin(db_session)
    login_res = client.post("/auth/admin/login", json={"email": admin_email, "password": admin_pass})
    assert login_res.status_code == 200
    admin_headers = {"Authorization": f"Bearer {login_res.json()['access_token']}"}

    async def fake_models_get(self, url, **kwargs):
        assert url == "https://api.groq.com/openai/v1/models"
        return httpx.Response(
            status_code=200,
            json={"data": [{"id": "openai/gpt-oss-120b"}, {"id": "openai/gpt-oss-20b"}]},
            request=httpx.Request("GET", url),
        )

    with patch.object(httpx.AsyncClient, "get", new=fake_models_get):
        mon = client.get("/admin/monitoring", headers=admin_headers).json()

    llm_comp = mon["components"]["llm_api"]
    assert llm_comp["status"] == "operational"
    assert llm_comp["provider"] == "groq"
    assert llm_comp["model"] == "openai/gpt-oss-120b"
    assert "gsk_live_probe_secret" not in str(mon)

    cfg = client.get("/admin/settings", headers=admin_headers).json()
    assert cfg["llm_provider"] == "groq"
    assert cfg["llm_model"] == "openai/gpt-oss-120b"
    assert cfg["llm_api_configured"] is True
    assert "gsk_live_probe_secret" not in str(cfg)


def test_rag_program_followup_and_abstention_with_mocked_groq(
    client: TestClient, user_one, monkeypatch
):
    """Test upload + technical/code QA + follow-up chat history + out-of-scope abstention on Groq path."""
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_rag")

    headers = user_one["headers"]
    chat_id = client.post("/chats", headers=headers).json()["id"]

    doc_text = (
        "Python TCP Echo Server Example.\n"
        "Dependencies: standard library socket module (Python 3.10+).\n"
        "Code uses socket.socket(AF_INET, SOCK_STREAM), binds 127.0.0.1:65432, and echoes received bytes.\n"
        "Execution: run `python server.py` then send 'hello'. Expected output: Received b'hello'."
    ).encode("utf-8")

    up_resp = client.post(
        "/documents/upload",
        files={"file": ("tcp_guide.txt", io.BytesIO(doc_text), "text/plain")},
        headers=headers,
    )
    assert up_resp.status_code == 201
    doc_id = up_resp.json()["document_id"]
    client.post(f"/chats/{chat_id}/documents", json={"document_id": doc_id}, headers=headers)

    seen_prompts = []

    async def fake_groq_generate(prompt: str) -> str:
        seen_prompts.append(prompt)
        if "PREVIOUS CONVERSATION CONTEXT" in prompt:
            return "Run `python server.py` and connect a client; expected output is `Received b'hello'` (Page 1)."
        return (
            "Dependencies: Python 3.10+ standard `socket` module.\n"
            "```python\nimport socket\n```\n"
            "Expected output: `Received b'hello'` (Page 1)."
        )

    with patch("app.rag.pipeline.GroqGenerator.generate", side_effect=fake_groq_generate):
        r1 = client.post(
            f"/query/{chat_id}",
            json={"question": "Provide the complete Python TCP echo server program, dependencies, and expected output."},
            headers=headers,
        )
        assert r1.status_code == 200
        assert "Dependencies" in r1.json()["answer"]

        # Follow-up question must pass previous turn into prompt
        r2 = client.post(
            f"/query/{chat_id}",
            json={"question": "How do I run that server program and what output does it print?"},
            headers=headers,
        )
        assert r2.status_code == 200
        assert "PREVIOUS CONVERSATION CONTEXT" in seen_prompts[-1]

        # Out-of-scope question triggers abstention without calling Groq
        before_calls = len(seen_prompts)
        r3 = client.post(
            f"/query/{chat_id}",
            json={"question": "What is the capital city of Mars and ancient Martian recipes?"},
            headers=headers,
        )
        assert r3.status_code == 200
        assert "couldn't find enough relevant information" in r3.json()["answer"].lower()
        assert len(seen_prompts) == before_calls
