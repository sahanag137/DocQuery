"""
context_builder.py

Formats retrieved document chunks and optional conversation history
into a structured, deduplicated, token-budgeted context block for the LLM.
Preserves coverage across multiple documents without arbitrarily starving secondary PDFs.
"""

import math
from collections import OrderedDict
from typing import Dict, List, Optional


def estimate_tokens(text: str) -> int:
    """
    Conservative token count estimator (~3.5 chars/token for mixed prose & code).
    """
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 3.5))


def _interleave_by_document(results: List[Dict]) -> List[Dict]:
    """
    Round-robin interleave chunks across documents in order of highest rank,
    ensuring multi-PDF queries include top evidence from every contributing PDF
    before adding lower-ranked secondary chunks from a single document.
    """
    if len(results) <= 1:
        return results

    grouped: "OrderedDict[str, List[Dict]]" = OrderedDict()
    for item in results:
        doc_key = str(
            item.get("document_id")
            or item.get("filename")
            or item.get("source")
            or "Document"
        )
        grouped.setdefault(doc_key, []).append(item)

    if len(grouped) <= 1:
        return results

    interleaved: List[Dict] = []
    idx = 0
    while True:
        added_this_round = False
        for bucket in grouped.values():
            if idx < len(bucket):
                interleaved.append(bucket[idx])
                added_this_round = True
        if not added_this_round:
            break
        idx += 1
    return interleaved


def build_context(
    results: List[Dict],
    max_characters: int = 24000,
    max_tokens: Optional[int] = None,
) -> str:
    """
    Format retrieved chunks into a clean context string with source and page attribution.
    Deduplicates identical chunks and preserves cross-document balance under character
    and token budgets.
    """
    if max_characters <= 0 or not results:
        return ""
    if max_tokens is not None and max_tokens <= 0:
        return ""

    ordered_results = _interleave_by_document(results)

    context_blocks: List[str] = []
    total_length = 0
    total_tokens = 0
    seen_texts = set()

    for result in ordered_results:
        source = result.get("filename") or result.get("source") or "Document"
        page = (
            result.get("page_number")
            if result.get("page_number") is not None
            else result.get("page", 1)
        )
        text = result.get("chunk_text") or result.get("text") or ""

        if not isinstance(text, str):
            continue

        cleaned_text = text.strip()
        if not cleaned_text:
            continue

        # Deduplicate identical chunks within the same document without dropping
        # distinct documents that happen to share an opening header/boilerplate
        doc_key = str(result.get("document_id") or source)
        dedupe_key = (doc_key, cleaned_text.lower())
        if dedupe_key in seen_texts:
            continue
        seen_texts.add(dedupe_key)

        block = f"[Document: {source} | Page: {page}]\n{cleaned_text}"

        separator_length = len("\n\n---\n\n") if context_blocks else 0
        separator_tokens = 2 if context_blocks else 0

        remaining_chars = max_characters - total_length - separator_length
        if max_tokens is not None:
            remaining_tokens = max_tokens - total_tokens - separator_tokens
            remaining_chars = min(remaining_chars, int(remaining_tokens * 3.5))

        if remaining_chars <= 100:
            break

        if len(block) > remaining_chars:
            block = block[:remaining_chars].rstrip() + "..."

        block_tokens = estimate_tokens(block)
        context_blocks.append(block)
        total_length += separator_length + len(block)
        total_tokens += separator_tokens + block_tokens

        if total_length >= max_characters:
            break
        if max_tokens is not None and total_tokens >= max_tokens:
            break

    return "\n\n---\n\n".join(context_blocks)


def format_chat_history(
    messages: List[Dict],
    max_turns: int = 4,
    max_tokens: Optional[int] = None,
) -> str:
    """
    Format recent user/assistant conversation turns for conversational continuity,
    optionally capping to a token budget while keeping the most recent turns.
    """
    if not messages:
        return ""

    recent = messages[-max_turns * 2 :]
    entries: List[str] = []
    for msg in recent:
        role = "User" if msg.get("role") == "user" else "Assistant"
        content = (msg.get("content") or "").strip()
        if content:
            entries.append(f"{role}: {content}")

    if not entries:
        return ""

    if max_tokens is None:
        return "\n".join(entries)

    if max_tokens <= 0:
        return ""

    selected_reversed: List[str] = []
    used_tokens = 0
    for entry in reversed(entries):
        entry_tokens = estimate_tokens(entry)
        if used_tokens + entry_tokens <= max_tokens:
            selected_reversed.append(entry)
            used_tokens += entry_tokens
        elif not selected_reversed:
            # Keep truncated tail of latest message if single turn exceeds budget
            max_chars = max(120, int(max_tokens * 3.5))
            selected_reversed.append(entry[:max_chars].rstrip() + "...")
            break
        else:
            break

    return "\n".join(reversed(selected_reversed))
