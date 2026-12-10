"""
pipeline.py

RAGPipeline orchestrator for DocQuery.
Manages:
- Intent-aware retrieval and question answering
- Multi-turn conversation awareness
- Dedicated hierarchical document summarization
- Reliable source attribution
- Configurable LLM provider/model and free-tier token budgeting
"""

import logging
import os
import re
from typing import Dict, List, Optional, Set, Union

from app.core.config import settings

from .doc_processing.vector_store import VectorStore
from .generation.context_builder import (
    build_context,
    estimate_tokens,
    format_chat_history,
)
from .generation.generator import (
    GroqGenerator,
    OpenRouterGenerator,
    create_llm_generator,
)
from .generation.prompt import (
    build_exhaustive_batch_prompt,
    build_exhaustive_single_pass_prompt,
    build_exhaustive_synthesis_prompt,
    build_prompt,
)
from .retrieval.abstention import get_abstention_message, should_abstain
from .retrieval.retriever import QueryIntent, Retriever, detect_intent

logger = logging.getLogger(__name__)

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
    "can", "could", "did", "do", "does", "for", "from", "had", "has", "have",
    "he", "her", "here", "his", "how", "i", "if", "in", "into", "is", "it",
    "its", "may", "might", "more", "most", "must", "no", "not", "of", "on",
    "or", "our", "out", "she", "should", "so", "some", "such", "than", "that",
    "the", "their", "them", "then", "there", "these", "they", "this", "those",
    "through", "to", "too", "under", "up", "use", "used", "using", "was", "we",
    "were", "what", "when", "where", "which", "who", "why", "will", "with",
    "would", "you", "your",
}


def _meaningful_tokens(text: str) -> Set[str]:
    if not text:
        return set()
    return {
        t
        for t in re.findall(r"[a-z0-9][a-z0-9_\-]{1,}", text.lower())
        if t not in _STOPWORDS and len(t) >= 2
    }


def _filter_relevant_results(results: List[Dict], intent: str) -> List[Dict]:
    """
    Exclude trailing low-relevance chunks so only retrieved passages actually
    pertinent to the query enter the prompt context and highlighted sources.
    """
    if not results:
        return []
    if intent in (QueryIntent.SUMMARY, QueryIntent.TOPICS, QueryIntent.PAGE_SPECIFIC):
        return results

    best_score = float(results[0].get("score") or 0.0)
    min_keep_score = max(0.18, best_score * 0.45)

    filtered = [
        r
        for idx, r in enumerate(results)
        if idx == 0 or float(r.get("score") or 0.0) >= min_keep_score
    ]
    return filtered


def _extract_relevant_passages(chunk_text: str, question: str, answer: str) -> str:
    """
    When a single retrieved chunk spans multiple paragraphs or several sentences,
    narrow the highlight target to the passage(s) inside that chunk that actually
    support the question/answer so unrelated paragraphs on the page stay unhighlighted.
    """
    text = (chunk_text or "").strip()
    if not text or len(text) <= 220:
        return text

    ref_tokens = _meaningful_tokens(question) | _meaningful_tokens(answer)
    if not ref_tokens:
        return text

    # Prefer paragraph granularity first, then sentences if chunk is one block
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
    units = (
        paragraphs
        if len(paragraphs) >= 2
        else [s.strip() for s in re.split(r"(?<=[\.\!\?])\s+", text) if s.strip()]
    )

    if len(units) < 2:
        return text

    scored = []
    for unit in units:
        u_tokens = _meaningful_tokens(unit)
        overlap = len(u_tokens & ref_tokens)
        scored.append((unit, overlap))

    max_overlap = max(score for _, score in scored)
    if max_overlap <= 0:
        return text

    threshold = max(1, int(max_overlap * 0.40))
    selected = [unit for unit, score in scored if score >= threshold]
    if not selected or len(selected) == len(units):
        return text

    return "\n\n".join(selected)


def _format_chunk_block(chunk: Dict, include_doc_name: bool = True) -> str:
    """Format a chunk preserving document name and 1-based PDF page number."""
    pg = chunk.get("page_number") if chunk.get("page_number") is not None else chunk.get("page", 1)
    text = (chunk.get("chunk_text") or chunk.get("text") or "").strip()
    if not text:
        return ""
    if include_doc_name:
        fname = chunk.get("filename") or chunk.get("source") or "Document"
        return f"[Document: {fname} | PDF Page: {pg}]\n{text}"
    return f"[Page {pg}]\n{text}"


def _pack_chunks_into_batches(
    chunks: List[Dict],
    max_chunks_per_batch: int,
    max_batch_tokens: int,
    include_doc_name: bool = False,
) -> List[List[Dict]]:
    """
    Group ordered document chunks into batches bounded by both chunk count and
    estimated token budget so individual requests stay below provider TPM limits.
    """
    batches: List[List[Dict]] = []
    current_batch: List[Dict] = []
    current_tokens = 0

    for chunk in chunks:
        block = _format_chunk_block(chunk, include_doc_name=include_doc_name)
        if not block:
            continue
        chunk_tokens = estimate_tokens(block) + 8
        would_exceed_tokens = (
            current_batch and (current_tokens + chunk_tokens > max_batch_tokens)
        )
        would_exceed_count = len(current_batch) >= max_chunks_per_batch
        if would_exceed_tokens or would_exceed_count:
            batches.append(current_batch)
            current_batch = []
            current_tokens = 0

        current_batch.append(chunk)
        current_tokens += chunk_tokens

    if current_batch:
        batches.append(current_batch)
    return batches


class RAGPipeline:
    def __init__(
        self,
        storage_dir: str,
        model: Optional[str] = None,
        provider: Optional[str] = None,
    ):
        self.storage_dir = storage_dir
        self.retriever = Retriever(storage_dir)
        self.provider = (
            provider or os.getenv("LLM_PROVIDER") or settings.LLM_PROVIDER or "groq"
        ).strip().lower()
        self.model = (
            model or os.getenv("LLM_MODEL") or settings.LLM_MODEL
        ).strip()
        self.generator = None

    def _get_generator(self):
        if self.generator is None:
            self.generator = create_llm_generator(
                provider=self.provider,
                model=self.model,
            )
        return self.generator

    async def ask(
        self,
        question: str,
        top_k: int = 8,
        document_ids: Optional[Union[Set[str], List[str]]] = None,
        chat_history: Optional[List[Dict]] = None,
    ) -> Dict:
        """
        Answer a question about the selected document(s) with intent-awareness,
        broad multi-document content coverage, and page-level source attribution.
        """
        clean_question = question.strip()
        if not clean_question:
            raise ValueError("Question cannot be empty")

        if document_ids is not None and not document_ids:
            return {
                "answer": get_abstention_message(),
                "sources": [],
                "retrieved_chunks": 0,
            }

        intent, meta = detect_intent(clean_question)

        # 0. Exhaustive full-document analysis branch (TOC, all chapters/headings/lists/tables)
        if intent == QueryIntent.EXHAUSTIVE:
            doc_filter = set(str(d) for d in document_ids) if document_ids else None
            return await self._ask_exhaustive(
                clean_question=clean_question,
                document_ids=doc_filter,
                chat_history=chat_history,
            )

        # 1. Retrieve relevant document chunks using intent-aware strategy
        results = self.retriever.retrieve(
            query=clean_question,
            top_k=max(top_k, 8),
            document_ids=set(str(d) for d in document_ids) if document_ids else None,
        )

        logger.info(
            "RAG Query: '%s' | Intent: %s | Retrieved: %d chunks",
            clean_question,
            intent,
            len(results),
        )

        # 2. Check relevance / abstention
        if should_abstain(results, intent=intent):
            logger.info("Abstaining on query '%s' due to low relevance", clean_question)
            return {
                "answer": get_abstention_message(),
                "sources": [],
                "retrieved_chunks": 0,
            }

        # Filter out low-relevance trailing chunks so unrelated passages are not cited/highlighted
        results = _filter_relevant_results(results, intent=intent)

        # 3. Token-aware budget split between recent chat history and balanced multi-doc context
        max_input_tokens = max(1000, int(settings.LLM_MAX_INPUT_TOKENS))
        overhead_tokens = estimate_tokens(clean_question) + 420
        available_tokens = max(600, max_input_tokens - overhead_tokens)

        history_str = None
        history_tokens = 0
        if chat_history:
            history_budget = min(900, int(available_tokens * 0.22))
            history_str = format_chat_history(chat_history, max_tokens=history_budget)
            if history_str:
                history_tokens = estimate_tokens(history_str) + 20

        context_token_budget = max(500, available_tokens - history_tokens)
        max_chars = max(2000, int(settings.LLM_MAX_CONTEXT_CHARS))
        context = build_context(
            results,
            max_characters=max_chars,
            max_tokens=context_token_budget,
        )

        # 4. Build prompt
        prompt = build_prompt(
            question=clean_question,
            context=context,
            chat_history=history_str,
            intent=intent,
        )

        # 5. Generate answer using configured provider
        generator = self._get_generator()
        answer = await generator.generate(prompt)

        # 6. Collect sources actually used as context with complete location & focused highlight text
        sources = []
        seen_source_keys = set()
        seen_texts = set()
        for r in results:
            chunk_txt = (r.get("chunk_text") or r.get("text") or "").strip()
            if not chunk_txt:
                continue
            doc_id = str(r.get("document_id")) if r.get("document_id") is not None else None
            dedupe_text_key = (doc_id, chunk_txt.lower())
            if dedupe_text_key in seen_texts:
                continue
            seen_texts.add(dedupe_text_key)

            highlight_txt = (
                chunk_txt
                if intent in (QueryIntent.SUMMARY, QueryIntent.TOPICS)
                else _extract_relevant_passages(chunk_txt, clean_question, answer)
            )

            src = r.get("filename") or r.get("source") or "Document"
            pg = r.get("page_number") if r.get("page_number") is not None else r.get("page")
            cid = r.get("chunk_id")
            score = r.get("score")
            key = (doc_id, src, pg, cid)
            if key not in seen_source_keys:
                seen_source_keys.add(key)
                sources.append(
                    {
                        "document_id": doc_id,
                        "filename": src,
                        "source": src,
                        "page_number": pg,
                        "page": pg,
                        "chunk_id": cid,
                        "chunk_text": chunk_txt,
                        "highlight_text": highlight_txt,
                        "start_char": r.get("start_char"),
                        "end_char": r.get("end_char"),
                        "score": score,
                    }
                )

        return {
            "answer": answer,
            "sources": sources,
            "retrieved_chunks": len(results),
        }

    async def _ask_exhaustive(
        self,
        clean_question: str,
        document_ids: Optional[Set[str]] = None,
        chat_history: Optional[List[Dict]] = None,
    ) -> Dict:
        """
        Full-document ordered analysis for exhaustive queries (complete TOC,
        all chapters/subsections/headings, lists, tables, full PDF scans).
        Respects Groq free-tier token budgets via single-pass or packed map-reduce.
        """
        all_chunks = self.retriever.store.get_all_chunks(document_ids)
        if not all_chunks:
            return {
                "answer": get_abstention_message(),
                "sources": [],
                "retrieved_chunks": 0,
            }

        generator = self._get_generator()
        max_input_tokens = max(1200, int(settings.LLM_MAX_INPUT_TOKENS))
        overhead_tokens = estimate_tokens(clean_question) + 460
        available_tokens = max(600, max_input_tokens - overhead_tokens)

        history_str = None
        history_tokens = 0
        if chat_history:
            history_budget = min(700, int(available_tokens * 0.18))
            history_str = format_chat_history(chat_history, max_tokens=history_budget)
            if history_str:
                history_tokens = estimate_tokens(history_str) + 20

        body_budget = max(550, available_tokens - history_tokens)

        formatted_blocks = [
            _format_chunk_block(c, include_doc_name=True) for c in all_chunks
        ]
        formatted_blocks = [b for b in formatted_blocks if b]
        full_doc_text = "\n\n---\n\n".join(formatted_blocks)

        logger.info(
            "Exhaustive RAG analysis across %d ordered chunk(s) (~%d est. tokens)",
            len(all_chunks),
            estimate_tokens(full_doc_text),
        )

        # Fast path: 1 LLM call when full document fits cleanly within input token budget
        if estimate_tokens(full_doc_text) <= body_budget:
            prompt = build_exhaustive_single_pass_prompt(
                question=clean_question,
                document_text=full_doc_text,
                chat_history=history_str,
            )
            answer = await generator.generate(prompt)
        else:
            batches = _pack_chunks_into_batches(
                all_chunks,
                max_chunks_per_batch=100,
                max_batch_tokens=body_budget,
                include_doc_name=True,
            )
            logger.info(
                "Exhaustive map-reduce scanning %d batches within %d-token budget",
                len(batches),
                body_budget,
            )
            extractions: List[str] = []
            for batch in batches:
                pages_covered = sorted(
                    list(
                        {
                            int(
                                c.get("page_number")
                                if c.get("page_number") is not None
                                else (c.get("page") or 1)
                            )
                            for c in batch
                        }
                    )
                )
                doc_names = list(
                    dict.fromkeys(
                        (c.get("filename") or c.get("source") or "Document")
                        for c in batch
                    )
                )
                page_span = (
                    f"PDF Pages {pages_covered[0]}-{pages_covered[-1]}"
                    if len(pages_covered) > 1
                    else f"PDF Page {pages_covered[0]}"
                )
                doc_prefix = ", ".join(doc_names[:3])
                if len(doc_names) > 3:
                    doc_prefix += f" (+{len(doc_names) - 3} more)"
                batch_label = f"{doc_prefix} | {page_span}"

                batch_text = "\n\n---\n\n".join(
                    b
                    for b in (_format_chunk_block(c, include_doc_name=True) for c in batch)
                    if b
                )
                batch_prompt = build_exhaustive_batch_prompt(
                    question=clean_question,
                    batch_text=batch_text,
                    page_range_label=batch_label,
                )
                extracted = (await generator.generate(batch_prompt)).strip()
                if extracted and extracted.upper() != "NONE":
                    extractions.append(f"### {batch_label}\n{extracted}")

            if not extractions:
                answer = (
                    "I scanned the full document from the first page to the last page "
                    "and could not find matching entries for that request."
                )
            elif len(extractions) == 1:
                combined_extractions = extractions[0]
                synth_prompt = build_exhaustive_synthesis_prompt(
                    question=clean_question,
                    partial_extractions=combined_extractions,
                    chat_history=history_str,
                )
                answer = await generator.generate(synth_prompt)
            else:
                combined_extractions = "\n\n".join(extractions)
                if estimate_tokens(combined_extractions) > body_budget:
                    # Hierarchical reduce pass if many batches produced long extractions
                    reduce_groups: List[str] = []
                    cur_group: List[str] = []
                    cur_tokens = 0
                    for ext in extractions:
                        ext_tokens = estimate_tokens(ext) + 6
                        if cur_group and (cur_tokens + ext_tokens > body_budget):
                            group_prompt = build_exhaustive_synthesis_prompt(
                                question=clean_question,
                                partial_extractions="\n\n".join(cur_group),
                                chat_history=None,
                            )
                            reduce_groups.append(await generator.generate(group_prompt))
                            cur_group = []
                            cur_tokens = 0
                        cur_group.append(ext)
                        cur_tokens += ext_tokens
                    if cur_group:
                        group_prompt = build_exhaustive_synthesis_prompt(
                            question=clean_question,
                            partial_extractions="\n\n".join(cur_group),
                            chat_history=None,
                        )
                        reduce_groups.append(await generator.generate(group_prompt))
                    combined_extractions = "\n\n".join(reduce_groups)

                synth_prompt = build_exhaustive_synthesis_prompt(
                    question=clean_question,
                    partial_extractions=combined_extractions,
                    chat_history=history_str,
                )
                answer = await generator.generate(synth_prompt)

        # Build deduplicated page-level sources preserving multi-PDF & exact PDF page attribution
        sources = []
        seen_doc_pages = set()
        for c in all_chunks:
            chunk_txt = (c.get("chunk_text") or c.get("text") or "").strip()
            if not chunk_txt:
                continue
            doc_id = str(c.get("document_id")) if c.get("document_id") is not None else None
            fname = c.get("filename") or c.get("source") or "Document"
            pg = c.get("page_number") if c.get("page_number") is not None else c.get("page")
            page_key = (doc_id, fname, pg)
            if page_key in seen_doc_pages:
                continue
            seen_doc_pages.add(page_key)
            highlight_txt = _extract_relevant_passages(chunk_txt, clean_question, answer)
            sources.append(
                {
                    "document_id": doc_id,
                    "filename": fname,
                    "source": fname,
                    "page_number": pg,
                    "page": pg,
                    "chunk_id": c.get("chunk_id"),
                    "chunk_text": chunk_txt,
                    "highlight_text": highlight_txt,
                    "start_char": c.get("start_char"),
                    "end_char": c.get("end_char"),
                    "score": 0.95,
                }
            )

        return {
            "answer": answer,
            "sources": sources,
            "retrieved_chunks": len(all_chunks),
        }

    async def summarize_document(self, document_id: str) -> Dict:
        """
        Produce a comprehensive, structured summary of the entire selected document.
        Uses token-safe single-pass summarization for small documents and
        token-budgeted hierarchical map-reduce summarization for large documents.
        """
        store = VectorStore(self.storage_dir)
        chunks = store.get_document_chunks(str(document_id))

        if not chunks:
            raise ValueError(f"No indexed content found for document '{document_id}'.")

        generator = self._get_generator()
        doc_filename = chunks[0].get("source") or "Document"
        total_chunks = len(chunks)
        max_input_tokens = max(1200, int(settings.LLM_MAX_INPUT_TOKENS))
        prompt_overhead = 360
        max_body_tokens = max(800, max_input_tokens - prompt_overhead)

        logger.info("Summarizing document '%s' with %d chunks", doc_filename, total_chunks)

        combined_single_pass = "\n\n".join(
            f"[Page {c.get('page', 1)}]\n{c.get('text', '').strip()}"
            for c in chunks
            if c.get("text")
        )

        # APPROACH A: Single-pass summary when chunk count <= 12 AND fits token budget
        if (
            total_chunks <= 12
            and estimate_tokens(combined_single_pass) <= max_body_tokens
        ):
            prompt = f"""You are an expert document summarization assistant.

Summarize the entire document '{doc_filename}' using ONLY the content provided below.

INSTRUCTIONS:
1. Executive Overview: Provide a concise summary of the document's main purpose.
2. Key Topics & Structure: Outline all primary sections, chapters, or phases.
3. Important Concepts & Definitions: Explain the key ideas, terminology, and principles.
4. Key Findings & Recommendations: Highlight the main conclusions, steps, numbers, or outcomes.
5. Cite page numbers where topics originate (e.g., "[Page 2]").
6. Present the summary cleanly with markdown headings and bullet points.

DOCUMENT CONTENT:
{combined_single_pass}

SUMMARY:
"""
            summary = await generator.generate(prompt)

        # APPROACH B: Token-aware Hierarchical / Map-Reduce for large documents
        else:
            batches = _pack_chunks_into_batches(
                chunks,
                max_chunks_per_batch=10,
                max_batch_tokens=max_body_tokens,
            )
            section_summaries = []

            for batch in batches:
                pages_covered = sorted(list({c.get("page", 1) for c in batch}))
                page_label = (
                    f"Pages {pages_covered[0]}-{pages_covered[-1]}"
                    if len(pages_covered) > 1
                    else f"Page {pages_covered[0]}"
                )

                batch_text = "\n\n".join(
                    f"[Page {c.get('page', 1)}]\n{c.get('text', '').strip()}"
                    for c in batch
                    if c.get("text")
                )

                batch_prompt = f"""Summarize this section ({page_label}) of '{doc_filename}'.
Extract all major facts, definitions, findings, steps, and topic points.
Include page citations.

SECTION CONTENT:
{batch_text}

SECTION SUMMARY:
"""
                batch_summary = await generator.generate(batch_prompt)
                section_summaries.append(f"### {page_label}\n{batch_summary}")

            combined_sections = "\n\n".join(section_summaries)
            if estimate_tokens(combined_sections) > max_body_tokens:
                # Truncate section summaries proportionally only if cumulative summaries exceed single-request TPM
                max_section_chars = int(max_body_tokens * 3.5)
                combined_sections = combined_sections[:max_section_chars].rstrip() + "..."

            final_prompt = f"""You are an expert document analyst. Below are section summaries covering the entire document '{doc_filename}'.

Synthesize them into one comprehensive, unified document summary.

STRUCTURE:
# Executive Overview
Brief description of the document's core subject and goals.

# Main Topics & Chapter Breakdown
Summary of each primary topic covered across the sections, preserving page references.

# Key Concepts & Definitions
Important terms, definitions, and technical details.

# Major Findings, Statistics & Recommendations
Key conclusions, numbers, dates, outcomes, and actionable points.

SECTION SUMMARIES TO SYNTHESIZE:
{combined_sections}

FINAL DOCUMENT SUMMARY:
"""
            summary = await generator.generate(final_prompt)

        # Format sources with unique pages while preserving document_id & chunk_text
        sources = []
        seen_pages = set()
        for c in chunks:
            pg = c.get("page_number") if c.get("page_number") is not None else c.get("page")
            if pg not in seen_pages:
                seen_pages.add(pg)
                fname = c.get("filename") or c.get("source") or doc_filename
                doc_id_val = str(c.get("document_id") or document_id)
                sources.append(
                    {
                        "document_id": doc_id_val,
                        "filename": fname,
                        "source": fname,
                        "page_number": pg,
                        "page": pg,
                        "chunk_id": c.get("chunk_id"),
                        "chunk_text": (c.get("chunk_text") or c.get("text") or "").strip(),
                        "start_char": c.get("start_char"),
                        "end_char": c.get("end_char"),
                        "score": None,
                    }
                )

        return {
            "answer": summary,
            "sources": sources,
            "retrieved_chunks": total_chunks,
        }
