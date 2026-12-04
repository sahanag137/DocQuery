"""
chunker.py

Context-aware chunking module for DocQuery.
Splits document pages into chunks along natural boundaries (paragraphs,
sentences, headings) with configurable size and overlap to preserve full context.
"""

import re
from typing import Dict, List, Optional, Tuple


def _find_split_point(text: str, start: int, max_end: int) -> int:
    """
    Find the most natural boundary to split text before max_end.
    Prefers:
    1. Paragraph break (double newline)
    2. Single newline
    3. Sentence boundary (. ! ? followed by space or newline)
    4. Semicolon or colon
    5. Space / word break
    Falls back to max_end if no boundary is found.
    """
    segment = text[start:max_end]
    min_reasonable_len = int((max_end - start) * 0.5)

    # 1. Paragraph boundary
    para_idx = segment.rfind("\n\n")
    if para_idx >= min_reasonable_len:
        return start + para_idx + 2

    # 2. Line boundary
    newline_idx = segment.rfind("\n")
    if newline_idx >= min_reasonable_len:
        return start + newline_idx + 1

    # 3. Sentence boundary (. ! ?)
    sentence_matches = list(re.finditer(r"[\.\!\?]\s+", segment))
    if sentence_matches:
        last_match = sentence_matches[-1]
        if last_match.end() >= min_reasonable_len:
            return start + last_match.end()

    # 4. Clause boundary (; :)
    clause_matches = list(re.finditer(r"[\;\:]\s+", segment))
    if clause_matches:
        last_match = clause_matches[-1]
        if last_match.end() >= min_reasonable_len:
            return start + last_match.end()

    # 5. Word boundary (space)
    space_idx = segment.rfind(" ")
    if space_idx >= min_reasonable_len:
        return start + space_idx + 1

    return max_end


def chunk_text_with_offsets(
    text: str,
    chunk_size: int = 1000,
    overlap: int = 150
) -> List[Tuple[str, int, int]]:
    """
    Split text into overlapping chunks and return (chunk_text, start_char, end_char)
    character offsets relative to the stripped page text.
    """
    text = text.strip()
    if not text:
        return []

    if len(text) <= chunk_size:
        return [(text, 0, len(text))]

    chunks: List[Tuple[str, int, int]] = []
    start = 0
    text_len = len(text)
    effective_overlap = min(overlap, max(0, chunk_size // 2))

    while start < text_len:
        max_end = min(start + chunk_size, text_len)

        if max_end < text_len:
            split_at = _find_split_point(text, start, max_end)
            raw_slice = text[start:split_at]
            chunk = raw_slice.strip()
            if chunk:
                leading_ws = len(raw_slice) - len(raw_slice.lstrip())
                trailing_ws = len(raw_slice) - len(raw_slice.rstrip())
                chunks.append((chunk, start + leading_ws, split_at - trailing_ws))

            # Advance start by (split_at - effective_overlap), ensuring forward progress
            next_start = max(split_at - effective_overlap, start + 1)
            start = next_start
        else:
            raw_slice = text[start:max_end]
            chunk = raw_slice.strip()
            if chunk:
                leading_ws = len(raw_slice) - len(raw_slice.lstrip())
                trailing_ws = len(raw_slice) - len(raw_slice.rstrip())
                chunks.append((chunk, start + leading_ws, max_end - trailing_ws))
            break

    return chunks


def chunk_text(
    text: str,
    chunk_size: int = 1000,
    overlap: int = 150
) -> List[str]:
    """Split a single block of text into overlapping chunks."""
    return [chunk for chunk, _, _ in chunk_text_with_offsets(text, chunk_size=chunk_size, overlap=overlap)]


def chunk_pages(
    pages: List[Dict],
    chunk_size: int = 1000,
    overlap: int = 150
) -> List[Dict]:
    """
    Chunk extracted pages while preserving page numbers, character offsets, and metadata.

    Input:
        pages: list of {"page": int, "text": str}
        chunk_size: target chunk size in characters
        overlap: character overlap between consecutive chunks

    Output:
        list of chunk dictionaries:
        {
            "text": str,
            "chunk_text": str,
            "page": int,
            "page_number": int,
            "chunk_id": int,
            "chunk_index": int,
            "start_char": int,
            "end_char": int,
            "char_count": int,
            "word_count": int
        }
    """
    chunks = []
    global_index = 0

    for page_data in pages:
        page_number = int(page_data.get("page", 1))
        page_text = page_data.get("text", "").strip()

        if not page_text:
            continue

        page_chunks = chunk_text_with_offsets(
            page_text,
            chunk_size=chunk_size,
            overlap=overlap
        )

        for chunk_content, start_char, end_char in page_chunks:
            chunks.append({
                "text": chunk_content,
                "chunk_text": chunk_content,
                "page": page_number,
                "page_number": page_number,
                "chunk_id": global_index,
                "chunk_index": global_index,
                "start_char": start_char,
                "end_char": end_char,
                "char_count": len(chunk_content),
                "word_count": len(chunk_content.split())
            })
            global_index += 1

    return chunks
