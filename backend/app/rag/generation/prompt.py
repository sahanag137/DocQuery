"""
prompt.py

Prompt construction module for DocQuery.
Provides specialized system and user prompts for different question types:
- Detailed Q&A with page citations
- Document summarization and section breakdowns
- Comparative and conceptual analysis
- Follow-up conversation continuity
"""

from typing import Optional


def build_prompt(
    question: str,
    context: str,
    chat_history: Optional[str] = None,
    intent: Optional[str] = None
) -> str:
    """
    Construct an optimized prompt for the LLM based on context, query intent,
    and prior conversation history.
    """
    history_section = ""
    if chat_history and chat_history.strip():
        history_section = f"""
PREVIOUS CONVERSATION CONTEXT:
{chat_history.strip()}
"""

    return f"""You are an advanced AI document assistant for DocQuery.

Your task is to understand and answer the user's question accurately and comprehensively using ONLY the provided document context.

CORE INSTRUCTIONS:
1. Answer using ONLY the information provided in the DOCUMENT CONTEXT below.
2. Structure your answer clearly with concise paragraphs, headings, or bullet points where appropriate.
3. When referencing facts, concepts, or statements from the document, cite the relevant page numbers whenever available (e.g., "(Page 3)").
4. If the question asks for a summary, explain the overarching topics, key concepts, findings, and conclusions present in the context.
5. If the question asks to compare concepts, clearly contrast their definitions, advantages, disadvantages, and relationships based on the text.
6. If the question refers to a specific page or section, prioritize the information from that part of the document.
7. If the answer cannot be determined or is not addressed in the provided document context, state honestly that the document does not contain sufficient information for that question. Do not speculate or invent facts.
{history_section}
DOCUMENT CONTEXT:
<context>
{context}
</context>

USER QUESTION:
{question}

ANSWER:
""".strip()


def build_exhaustive_single_pass_prompt(
    question: str,
    document_text: str,
    chat_history: Optional[str] = None,
) -> str:
    """
    Construct a full-document analysis prompt when all pages fit in one request.
    Enforces exact wording, numbering, PDF-vs-printed page distinction, and no fabrication.
    """
    history_section = ""
    if chat_history and chat_history.strip():
        history_section = f"\nPREVIOUS CONVERSATION CONTEXT:\n{chat_history.strip()}\n"

    return f"""You are performing an EXHAUSTIVE full-document analysis for DocQuery.

Analyse ALL supplied document content from beginning to end in exact document order.

STRICT RULES:
1. Inspect every page and section supplied below; do NOT stop after an incomplete printed Table of Contents or partial subset.
2. Extract exact headings, subheadings, chapter/section numbers, tables, or enumerated items preserving the document's exact wording and numbering.
3. Explicitly distinguish the 1-based PDF page number (shown in `[PDF Page: N]`) from any printed page number inside the page text (e.g., `PDF Page 6 (Report Page 1)`).
4. Never invent missing headings, subsections, or page numbers. If any entry is ambiguous or incomplete, mark it clearly as unverified.
5. Preserve exact reading order across all documents and pages.
{history_section}
FULL DOCUMENT CONTENT:
<document_content>
{document_text}
</document_content>

USER REQUEST:
{question}

COMPLETE RESPONSE:
""".strip()


def build_exhaustive_batch_prompt(
    question: str,
    batch_text: str,
    page_range_label: str,
) -> str:
    """
    Extract relevant headings, sections, tables, or items from one contiguous
    batch of pages while preserving exact wording and PDF/printed page labels.
    """
    return f"""You are scanning ONE ordered section batch ({page_range_label}) of a document to help answer a full-document request.

USER REQUEST:
{question}

INSTRUCTIONS FOR THIS BATCH ONLY:
1. Extract every matching chapter heading, section/subsection heading, numbered item, list, table entry, or structural point present in this batch in exact document order.
2. Preserve exact wording and numbering verbatim (do NOT paraphrase or normalize away numbers).
3. For each extracted item, record the exact PDF page number from `[PDF Page: N]`, and ALSO record any printed page number shown in the text (e.g., `22 | P a g e` -> `PDF Page N (Printed Page M)`).
4. Never invent anything not explicitly present in this batch.
5. If this batch contains front-matter (e.g., Certificate, Acknowledgement, Declaration, printed TOC) relevant to the request, list it with its exact PDF page number.
6. If nothing in this batch matches the request, output only `NONE`.
7. Keep output concise, structured, and strictly grounded.

BATCH CONTENT ({page_range_label}):
<batch>
{batch_text}
</batch>

BATCH EXTRACTIONS:
""".strip()


def build_exhaustive_synthesis_prompt(
    question: str,
    partial_extractions: str,
    chat_history: Optional[str] = None,
) -> str:
    """
    Combine ordered batch extractions across the entire document into one clean,
    verified final answer without fabricating entries.
    """
    history_section = ""
    if chat_history and chat_history.strip():
        history_section = f"\nPREVIOUS CONVERSATION CONTEXT:\n{chat_history.strip()}\n"

    return f"""You are assembling the final complete response for a full-document request in DocQuery.

Below are chronological extractions gathered sequentially from ALL pages of the uploaded document(s), from first page to last page.

STRICT SYNTHESIS RULES:
1. Preserve document reading order from first page to last page across every batch; do NOT stop early after a printed Table of Contents page.
2. Preserve exact headings, exact wording, and numbering verbatim.
3. Explicitly label each item's 1-based PDF page number (e.g., `PDF Page 6`) and any printed report page number if noted (e.g., `Report Page 1`). If a printed TOC conflicts with the actual body pages, preserve the body chapter/section headings and actual PDF pages and note discrepancies clearly.
4. Never invent missing chapters, subsections, or page numbers. Mark anything unclear or incomplete as `[unverified]`.
5. Format cleanly (numbered/indented outline or structured list) so the entire document structure is easy to read.
{history_section}
ORDERED BATCH EXTRACTIONS:
<extractions>
{partial_extractions}
</extractions>

USER REQUEST:
{question}

FINAL COMPLETE RESPONSE:
""".strip()
