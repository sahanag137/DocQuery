"""
highlighter.py

PyMuPDF-powered PDF text matching and highlight annotation generator for DocQuery.
Locates ONLY the exact retrieved RAG chunk / passage on its original PDF page,
validates every bounding rectangle so full-page or unrelated highlights never occur,
tags generated annotations so refreshes replace them cleanly without touching user
annotations, and reports honest match status.
"""

from pathlib import Path
import re
import time
from typing import Dict, List, Optional, Tuple
import unicodedata
import uuid

import pymupdf


HIGHLIGHT_ANNOT_TITLE = "DocQueryHighlight"

# Bounded in-memory cache of recently generated highlighted PDFs keyed by highlight_id.
# Every entry is strictly scoped to (user_id, document_id).
_HIGHLIGHT_CACHE: Dict[str, Dict] = {}
_CACHE_MAX_ENTRIES = 50
_CACHE_TTL_SECONDS = 1800  # 30 minutes


def store_highlighted_pdf(user_id: int, document_id: str, pdf_bytes: bytes) -> str:
    """Store generated highlighted PDF bytes in a bounded, user-scoped memory cache."""
    now = time.time()
    expired = [
        k for k, v in _HIGHLIGHT_CACHE.items()
        if now - v["created_at"] > _CACHE_TTL_SECONDS
    ]
    for k in expired:
        _HIGHLIGHT_CACHE.pop(k, None)

    while len(_HIGHLIGHT_CACHE) >= _CACHE_MAX_ENTRIES:
        oldest_key = min(_HIGHLIGHT_CACHE.items(), key=lambda item: item[1]["created_at"])[0]
        _HIGHLIGHT_CACHE.pop(oldest_key, None)

    highlight_id = uuid.uuid4().hex[:16]
    _HIGHLIGHT_CACHE[highlight_id] = {
        "user_id": int(user_id),
        "document_id": str(document_id),
        "pdf_bytes": pdf_bytes,
        "created_at": now,
    }
    return highlight_id


def get_cached_highlighted_pdf(
    highlight_id: str,
    user_id: int,
    document_id: str,
) -> Optional[bytes]:
    """Retrieve cached highlighted PDF bytes only if user_id and document_id match."""
    entry = _HIGHLIGHT_CACHE.get(highlight_id)
    if not entry:
        return None
    if time.time() - entry["created_at"] > _CACHE_TTL_SECONDS:
        _HIGHLIGHT_CACHE.pop(highlight_id, None)
        return None
    if entry["user_id"] != int(user_id) or entry["document_id"] != str(document_id):
        return None
    return entry["pdf_bytes"]


def _normalize_text(text: str) -> str:
    """Normalize whitespace and unicode for resilient PDF text search."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u00ad", "")  # soft hyphen
    text = re.sub(r"-\s*\n\s*", "", text)  # de-hyphenate line wraps
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _is_valid_highlight_rect(rect: pymupdf.Rect, page_rect: pymupdf.Rect) -> bool:
    """
    Validate a candidate highlight rectangle to ensure it tightly wraps text
    and never matches a full-page or oversized boundary box.
    """
    if rect.is_empty or rect.get_area() <= 0:
        return False

    page_w = page_rect.width
    page_h = page_rect.height
    page_area = page_rect.get_area()
    if page_w <= 0 or page_h <= 0 or page_area <= 0:
        return False

    # Reject full-page or near-page-boundary rectangles
    if rect.width >= page_w * 0.96 and rect.height >= page_h * 0.25:
        return False

    # Individual line rectangles from PyMuPDF search_for should never span >18% of page height
    if rect.height > page_h * 0.18:
        return False

    # Reject any single rectangle covering >12% of the entire page area
    if rect.get_area() > page_area * 0.12:
        return False

    return True


def _filter_valid_rects(rects: List[pymupdf.Rect], page_rect: pymupdf.Rect) -> List[pymupdf.Rect]:
    """Keep only tight, valid line-level highlight rectangles."""
    return [r for r in rects if _is_valid_highlight_rect(r, page_rect)]


def _rect_iou(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
    """Compute intersection-over-union between two PyMuPDF rectangles."""
    inter = a & b
    if inter.is_empty:
        return 0.0
    inter_area = inter.get_area()
    union_area = a.get_area() + b.get_area() - inter_area
    if union_area <= 0:
        return 0.0
    return inter_area / union_area


def _dedupe_rects(rects: List[pymupdf.Rect], iou_threshold: float = 0.65) -> List[pymupdf.Rect]:
    """Filter overlapping rectangles to avoid stacking redundant highlight annotations."""
    unique: List[pymupdf.Rect] = []
    for r in rects:
        if r.is_empty or r.get_area() <= 0:
            continue
        if any(_rect_iou(r, existing) >= iou_threshold for existing in unique):
            continue
        unique.append(r)
    return unique


def _cluster_contiguous_hits(
    segment_hits: List[List[pymupdf.Rect]],
    page_height: float,
) -> List[pymupdf.Rect]:
    """
    Given per-segment lists of matched Rects (some segments may match multiple
    locations on a page), select the single tightest vertical cluster of hits
    matching the chunk's contiguous reading order so unrelated paragraphs are ignored.
    """
    non_empty = [hits for hits in segment_hits if hits]
    if not non_empty:
        return []

    # Collect every hit's center y to pick the densest contiguous y-band
    if len(non_empty) == 1:
        # Single segment matched: if it appeared in multiple spots, prefer the first occurrence
        # only if all rects belong together (close in y), else take the first contiguous group
        hits = sorted(non_empty[0], key=lambda r: (r.y0, r.x0))
        cluster = [hits[0]]
        for r in hits[1:]:
            if abs(r.y0 - cluster[-1].y1) <= max(36.0, page_height * 0.06):
                cluster.append(r)
            else:
                break
        return cluster

    # Multiple segments matched: pick anchor y from segment with fewest occurrences (ideally unique)
    anchor_list = min(non_empty, key=len)
    anchor_y = sum(r.y0 for r in anchor_list) / len(anchor_list)
    max_band_radius = max(160.0, page_height * 0.35)

    # Expand iteratively around the cluster median
    selected: List[pymupdf.Rect] = []
    for hits in non_empty:
        best_hit = min(hits, key=lambda r: abs(r.y0 - anchor_y))
        if abs(best_hit.y0 - anchor_y) <= max_band_radius:
            # Also include wrapped lines of that exact occurrence
            selected.append(best_hit)
            for extra in hits:
                if extra is not best_hit and abs(extra.y0 - best_hit.y0) <= 32.0:
                    selected.append(extra)

    return selected


def _extract_primary_segments(chunk_text: str) -> List[str]:
    """Extract ordered line and sentence segments (>= 22 chars) for Tier 2 matching."""
    norm = _normalize_text(chunk_text)
    if not norm:
        return []

    segments: List[str] = []
    seen = set()

    def _add(seg: str):
        s = seg.strip()
        if s and s not in seen:
            seen.add(s)
            segments.append(s)

    for raw_line in chunk_text.splitlines():
        line = _normalize_text(raw_line)
        if len(line) >= 22:
            _add(line)

    for sent in re.split(r"(?<=[\.\!\?\;\:])\s+", norm):
        if len(sent.strip()) >= 22:
            _add(sent)

    if not segments and len(norm) >= 3:
        _add(norm)

    return segments


def _extract_word_windows(chunk_text: str) -> List[str]:
    """Fallback sliding 8-word windows (>= 28 chars) used only if primary segments fail."""
    norm = _normalize_text(chunk_text)
    words = norm.split()
    if len(words) < 6:
        return [norm] if len(norm) >= 3 else []

    win_size = min(8, len(words))
    stride = max(3, win_size // 2)
    windows: List[str] = []
    seen = set()

    for i in range(0, len(words) - win_size + 1, stride):
        phrase = " ".join(words[i : i + win_size])
        if len(phrase) >= 28 and phrase not in seen:
            seen.add(phrase)
            windows.append(phrase)

    tail = " ".join(words[-win_size:])
    if len(tail) >= 28 and tail not in seen:
        windows.append(tail)

    return windows


def _clear_docquery_annotations(page: pymupdf.Page) -> None:
    """
    Remove any previously generated DocQuery highlight annotations on this page
    without touching user-created or original PDF annotations.
    """
    for annot in list(page.annots() or []):
        info = annot.info or {}
        if info.get("title") == HIGHLIGHT_ANNOT_TITLE:
            page.delete_annot(annot)


def _add_yellow_highlight(
    page: pymupdf.Page,
    rects: List[pymupdf.Rect],
    is_active: bool = True,
) -> int:
    """
    Create tight, line-level yellow PyMuPDF highlight annotations so each
    bounding rect wraps only the matched text line and never spans unrelated gaps.
    """
    if not rects:
        return 0
    color = (1.0, 0.90, 0.15) if is_active else (1.0, 0.95, 0.48)
    opacity = 0.48 if is_active else 0.35

    created = 0
    for r in rects:
        annot = page.add_highlight_annot(r)
        annot.set_colors(stroke=color)
        annot.set_opacity(opacity)
        annot.set_info(
            title=HIGHLIGHT_ANNOT_TITLE,
            subject="DocQuery RAG Evidence",
        )
        annot.update()
        created += 1
    return created


def _exceeds_reasonable_coverage(
    rects: List[pymupdf.Rect],
    page_rect: pymupdf.Rect,
    search_text_len: int,
    page_text_len: int,
) -> bool:
    """
    Guard against runaway highlighting: if the retrieved passage is a fraction of the
    page text, refuse to highlight nearly the whole page.
    """
    page_area = page_rect.get_area()
    if page_area <= 0 or not rects:
        return False
    covered_area = sum(r.get_area() for r in rects)
    if covered_area > page_area * 0.85:
        return True
    if page_text_len > 0 and search_text_len < page_text_len * 0.65:
        if covered_area > page_area * 0.65:
            return True
    return False


def highlight_pdf_targets(
    file_path: Path,
    targets: List[Dict],
) -> Tuple[bytes, int, List[Dict]]:
    """
    Open a PDF with PyMuPDF, locate ONLY the requested retrieved chunk/passage on
    its target page, add tight yellow highlight annotations, and return
    (pdf_bytes, total_pages, results).
    """
    doc = pymupdf.open(str(file_path))
    try:
        total_pages = len(doc)
        results: List[Dict] = []

        # Clear any old DocQuery annotations cleanly while keeping original annotations
        for p in doc:
            _clear_docquery_annotations(p)

        page_placed_rects: Dict[int, List[pymupdf.Rect]] = {}
        seen_targets = set()

        for target in targets:
            chunk_id = target.get("chunk_id")
            page_num = int(target.get("page_number") or 1)
            raw_chunk = (target.get("chunk_text") or "").strip()
            raw_highlight = (target.get("highlight_text") or "").strip()
            search_text = raw_highlight or raw_chunk
            is_active = bool(target.get("is_active", False))

            if page_num < 1 or page_num > total_pages:
                results.append({
                    "chunk_id": chunk_id,
                    "page_number": page_num,
                    "matched": False,
                    "match_type": "invalid_page",
                    "highlight_count": 0,
                    "is_scanned": False,
                    "reason": f"Page {page_num} is outside document range (1-{total_pages}).",
                })
                continue

            page = doc[page_num - 1]
            page_text = page.get_text("text").strip()
            page_words = page.get_text("words")

            if not page_text and not page_words:
                results.append({
                    "chunk_id": chunk_id,
                    "page_number": page_num,
                    "matched": False,
                    "match_type": "scanned",
                    "highlight_count": 0,
                    "is_scanned": True,
                    "reason": "This page appears to be scanned and has no searchable text layer.",
                })
                continue

            if not search_text:
                results.append({
                    "chunk_id": chunk_id,
                    "page_number": page_num,
                    "matched": False,
                    "match_type": "none",
                    "highlight_count": 0,
                    "is_scanned": False,
                    "reason": "No source chunk text was available to match.",
                })
                continue

            norm_search = _normalize_text(search_text)
            target_dedupe_key = (page_num, norm_search[:160].lower())
            if target_dedupe_key in seen_targets:
                # Duplicate chunk/text target; avoid redundant highlights
                results.append({
                    "chunk_id": chunk_id,
                    "page_number": page_num,
                    "matched": True,
                    "match_type": "exact",
                    "highlight_count": 1,
                    "is_scanned": False,
                    "reason": f"Source text already highlighted on page {page_num}.",
                })
                continue
            seen_targets.add(target_dedupe_key)

            already_on_page = page_placed_rects.setdefault(page_num, [])

            # Tier 1: Direct exact / normalized match (or paragraph-by-paragraph exact match)
            direct_rects: List[pymupdf.Rect] = []
            for candidate in (search_text, norm_search):
                if not candidate:
                    continue
                found = _filter_valid_rects(page.search_for(candidate), page.rect)
                if found:
                    direct_rects = found
                    break

            if not direct_rects and "\n\n" in search_text:
                para_hits: List[List[pymupdf.Rect]] = []
                for para in [p.strip() for p in re.split(r"\n\s*\n+", search_text) if p.strip()]:
                    hits = _filter_valid_rects(
                        page.search_for(para) or page.search_for(_normalize_text(para)),
                        page.rect,
                    )
                    if hits:
                        para_hits.append(hits)
                if para_hits:
                    direct_rects = _cluster_contiguous_hits(para_hits, page.rect.height)

            if direct_rects and not _exceeds_reasonable_coverage(
                _dedupe_rects(direct_rects), page.rect, len(norm_search), len(page_text)
            ):
                deduped = _dedupe_rects(direct_rects)
                fresh_rects = [
                    r for r in deduped
                    if not any(_rect_iou(r, prev) >= 0.70 for prev in already_on_page)
                ]
                if fresh_rects:
                    _add_yellow_highlight(page, fresh_rects, is_active=is_active)
                    already_on_page.extend(fresh_rects)

                results.append({
                    "chunk_id": chunk_id,
                    "page_number": page_num,
                    "matched": True,
                    "match_type": "exact",
                    "highlight_count": len(deduped),
                    "is_scanned": False,
                    "reason": f"Exact source text highlighted on page {page_num}.",
                })
                continue

            # Tier 2: Ordered line/sentence segments with spatial clustering
            primary_segments = _extract_primary_segments(search_text)
            segment_hits: List[List[pymupdf.Rect]] = []
            matched_chars = 0

            for seg in primary_segments:
                found = _filter_valid_rects(page.search_for(seg), page.rect)
                if found:
                    segment_hits.append(found)
                    matched_chars += len(seg)

            # Only try 8-word windows if primary lines/sentences found nothing
            if not segment_hits:
                for win in _extract_word_windows(search_text):
                    found = _filter_valid_rects(page.search_for(win), page.rect)
                    if found:
                        segment_hits.append(found)
                        matched_chars += len(win)

            clustered = _dedupe_rects(
                _cluster_contiguous_hits(segment_hits, page.rect.height)
            )
            if clustered and not _exceeds_reasonable_coverage(
                clustered, page.rect, len(norm_search), len(page_text)
            ):
                fresh_rects = [
                    r for r in clustered
                    if not any(_rect_iou(r, prev) >= 0.70 for prev in already_on_page)
                ]
                if fresh_rects:
                    _add_yellow_highlight(page, fresh_rects, is_active=is_active)
                    already_on_page.extend(fresh_rects)

                coverage = matched_chars / max(len(norm_search), 1)
                match_type = "exact" if coverage >= 0.70 else "partial"
                reason = (
                    f"Source text highlighted on page {page_num}."
                    if match_type == "exact"
                    else f"Partial text segment highlighted on page {page_num}; full evidence shown below."
                )
                results.append({
                    "chunk_id": chunk_id,
                    "page_number": page_num,
                    "matched": True,
                    "match_type": match_type,
                    "highlight_count": len(clustered),
                    "is_scanned": False,
                    "reason": reason,
                })
                continue

            # Tier 3: Unmatched — never highlight the whole page or claim a false positive
            results.append({
                "chunk_id": chunk_id,
                "page_number": page_num,
                "matched": False,
                "match_type": "none",
                "highlight_count": 0,
                "is_scanned": False,
                "reason": "Exact text could not be matched on this PDF page; showing retrieved text evidence.",
            })

        pdf_bytes = doc.tobytes(deflate=True)
        return pdf_bytes, total_pages, results
    finally:
        doc.close()
