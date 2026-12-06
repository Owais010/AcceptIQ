import re
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field
from app.modules.requirements.ai import CriterionExtractionItem

class DocumentChunk(BaseModel):
    index: int = Field(description="Zero-based chunk index")
    total: int = Field(description="Total chunks in document")
    heading: str = Field(description="Section or chapter heading context")
    text: str = Field(description="Chunk content for AI processing")
    start_char: int = Field(description="Start character offset in full document")
    end_char: int = Field(description="End character offset in full document")


def chunk_document_source_aware(
    document_text: str,
    max_chunk_chars: int = 10000,
    overlap_chars: int = 300
) -> List[DocumentChunk]:
    """
    Source-aware document chunking that preserves section hierarchy,
    chapter context, and character offsets for large BRDs.
    """
    text = document_text.strip()
    if not text:
        return []

    # If document fits within single chunk limit, return as single chunk
    if len(text) <= max_chunk_chars:
        return [
            DocumentChunk(
                index=0,
                total=1,
                heading="Complete Document",
                text=text,
                start_char=0,
                end_char=len(text)
            )
        ]

    # Split into sections based on Markdown headings (## or ###)
    heading_pattern = re.compile(r'^(#{1,4}\s+[^\n]+)', re.MULTILINE)
    matches = list(heading_pattern.finditer(text))

    if not matches:
        # Fallback to paragraph-based chunking with overlap
        paragraphs = text.split("\n\n")
        raw_chunks = []
        cur_para_list = []
        cur_len = 0
        cur_start = 0

        for p in paragraphs:
            p_len = len(p) + 2
            if cur_len + p_len > max_chunk_chars and cur_para_list:
                chunk_str = "\n\n".join(cur_para_list)
                raw_chunks.append((chunk_str, cur_start, cur_start + len(chunk_str), "Document Section"))
                # Overlap
                cur_start = cur_start + len(chunk_str)
                cur_para_list = [p]
                cur_len = p_len
            else:
                cur_para_list.append(p)
                cur_len += p_len

        if cur_para_list:
            chunk_str = "\n\n".join(cur_para_list)
            raw_chunks.append((chunk_str, cur_start, cur_start + len(chunk_str), "Document Section"))

        total = len(raw_chunks)
        return [
            DocumentChunk(
                index=i,
                total=total,
                heading=f"Section {i+1} of {total}",
                text=rc[0],
                start_char=rc[1],
                end_char=rc[2]
            )
            for i, rc in enumerate(raw_chunks)
        ]

    # Structured heading-based segmentation
    sections = []
    for idx, match in enumerate(matches):
        h_title = match.group(1).lstrip("#").strip()
        start = match.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        sections.append({
            "title": h_title,
            "text": text[start:end].strip(),
            "start": start,
            "end": end
        })

    # Group sections into balanced chunks
    chunks: List[DocumentChunk] = []
    current_sections = []
    current_length = 0
    current_start = 0

    for sec in sections:
        sec_len = len(sec["text"])
        if current_length + sec_len > max_chunk_chars and current_sections:
            chunk_text = "\n\n".join(s["text"] for s in current_sections)
            first_title = current_sections[0]["title"]
            last_title = current_sections[-1]["title"]
            h_label = first_title if first_title == last_title else f"{first_title} to {last_title}"
            chunk_end = current_sections[-1]["end"]

            chunks.append(DocumentChunk(
                index=len(chunks),
                total=0,  # updated later
                heading=h_label,
                text=chunk_text,
                start_char=current_sections[0]["start"],
                end_char=chunk_end
            ))
            current_sections = [sec]
            current_length = sec_len
        else:
            current_sections.append(sec)
            current_length += sec_len

    if current_sections:
        chunk_text = "\n\n".join(s["text"] for s in current_sections)
        first_title = current_sections[0]["title"]
        last_title = current_sections[-1]["title"]
        h_label = first_title if first_title == last_title else f"{first_title} to {last_title}"
        chunks.append(DocumentChunk(
            index=len(chunks),
            total=0,
            heading=h_label,
            text=chunk_text,
            start_char=current_sections[0]["start"],
            end_char=current_sections[-1]["end"]
        ))

    # Update total count
    for c in chunks:
        c.total = len(chunks)

    return chunks


def validate_and_ground_criterion(
    item: Any,
    document_text: str,
    chunk_heading: str = ""
) -> Any:
    """
    Validates that a criterion is genuinely grounded in the source document:
    1. Verifies or restores verbatim source excerpt from document text.
    2. Ensures numerical quantities (boundaries, percentages, currencies) match source.
    3. Preserves mandatory vs optional classification.
    """
    is_dict = isinstance(item, dict)
    if is_dict:
        excerpt = str(item.get("source_excerpt") or "").strip()
        criterion_text = str(item.get("criterion_text") or "")
        title = str(item.get("title") or "")
        is_mandatory = item.get("is_mandatory", True)
    else:
        excerpt = item.source_excerpt.strip()
        criterion_text = item.criterion_text
        title = item.title
        is_mandatory = item.is_mandatory

    # 1. Verbatim Substring Validation
    if excerpt and excerpt in document_text:
        validated_excerpt = excerpt
    else:
        # Fuzzy / sentence search: locate closest sentence containing the criterion text keywords
        sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', document_text) if len(s.strip()) > 20]
        keywords = set(re.findall(r'\b[A-Za-z]{4,}\b', criterion_text.lower()))
        best_sentence = ""
        best_overlap = 0

        for s in sentences:
            s_words = set(re.findall(r'\b[A-Za-z]{4,}\b', s.lower()))
            overlap = len(keywords.intersection(s_words))
            if overlap > best_overlap:
                best_overlap = overlap
                best_sentence = s

        if best_sentence and best_overlap >= 3:
            validated_excerpt = best_sentence
        elif title in document_text:
            validated_excerpt = title
        else:
            # Fallback to heading or first sentence in document
            validated_excerpt = chunk_heading if chunk_heading in document_text else document_text[:120]

    # Retain the proposed text and surface differences to the reviewer. Appending
    # an isolated number cannot repair a reversed comparator or a missing unit.
    boundary_note = None
    quantities = re.compile(r"(?<![\w-])\d[\d,]*(?:\.\d+)?%?(?![\w-])")
    normalize = lambda value: {n.replace(",", "") for n in quantities.findall(value)}
    missing = normalize(validated_excerpt) - normalize(criterion_text)
    if missing:
        boundary_note = "Review numerical values present in the source quotation: " + ", ".join(sorted(missing))

    # 3. Mandatory Classification Fidelity
    src_loc = str(item.get("source_location") if is_dict else getattr(item, "source_location", ""))
    before_excerpt = document_text[:document_text.find(validated_excerpt)] if validated_excerpt else ""
    headings = re.findall(r"^#{1,6}\s+([^\n]+)", before_excerpt, re.MULTILINE)
    heading = headings[-1].strip() if headings else ""
    check_lower = (heading + " " + validated_excerpt).lower()
    source_location = heading or chunk_heading or src_loc or "Source Document"
    if any(m in check_lower for m in ["(optional)", "[optional]", "optional:", "optional requirement", "optional)"]):
        is_mandatory = False
    elif any(m in check_lower for m in ["(mandatory)", "[mandatory]", "must", "shall", "strictly required", "mandatory)"]):
        is_mandatory = True

    if is_dict:
        item["source_excerpt"] = validated_excerpt[:300]
        item["source_location"] = source_location
        if boundary_note and item.get("ambiguity", "clear") == "clear":
            item.update(ambiguity="ambiguous", missing_details=boundary_note)
        item["criterion_text"] = criterion_text
        item["is_mandatory"] = is_mandatory
        return item
    else:
        item.source_location = source_location
        if boundary_note and item.ambiguity == "clear":
            item.ambiguity = "ambiguous"
            item.missing_details = boundary_note
        item.source_excerpt = validated_excerpt[:300]
        item.criterion_text = criterion_text
        item.is_mandatory = is_mandatory
        return item


def stitch_and_deduplicate(
    chunk_results: List[List[Any]],
    document_text: str = ""
) -> List[Any]:
    """
    Consolidates criteria from multi-chunk extractions into an ordered,
    deduplicated list with consistent keys.
    """
    all_items: List[Any] = []
    seen_titles = set()
    seen_excerpts = set()

    for chunk_list in chunk_results:
        for item in chunk_list:
            if isinstance(item, dict):
                norm_title = str(item.get("title", "")).strip().lower()
                norm_excerpt = str(item.get("source_excerpt", "")).strip().lower()
                key = item.get("key", "")
            else:
                norm_title = item.title.strip().lower()
                norm_excerpt = item.source_excerpt.strip().lower()
                key = item.key

            if norm_title in seen_titles or (norm_excerpt and norm_excerpt in seen_excerpts):
                continue

            seen_titles.add(norm_title)
            if norm_excerpt:
                seen_excerpts.add(norm_excerpt)
            all_items.append(item)

    # Check if items already have standardized custom keys (e.g. BR-01, BR-02)
    has_custom_keys = any(
        re.match(r'^[A-Z]{2,}-\d+', it.get("key", "") if isinstance(it, dict) else it.key) and
        not (it.get("key", "") if isinstance(it, dict) else it.key).startswith("AC-")
        for it in all_items
    )
    if not has_custom_keys:
        for idx, it in enumerate(all_items, start=1):
            if isinstance(it, dict):
                it["key"] = f"AC-{idx:02d}"
            else:
                it.key = f"AC-{idx:02d}"

    return all_items
