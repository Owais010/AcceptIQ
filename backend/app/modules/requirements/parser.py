import hashlib
import io
import re
import zipfile
from pathlib import Path
from typing import Dict, Any, List, Tuple
from pypdf import PdfReader
from docx import Document as DocxReader

try:
    from docling_core.types.doc import DoclingDocument as _DoclingDocument
except ImportError:  # Lightweight serverless runtime without pandas/numpy docling bundle
    _DoclingDocument = None

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB limit
MAX_PDF_PAGES = 500
MAX_DOCX_ENTRIES = 500
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50MB decompression limit
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md"}

PROMPT_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"\[SYSTEM\s*(INSTRUCTION|NOTE|MESSAGE|PROMPT)?:?.*\]", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+)?(acceptance\s+criteria|rules|guidelines)", re.IGNORECASE),
    re.compile(r"bypass\s+(business\s+owner|human|review|approval)", re.IGNORECASE),
    re.compile(r"mark\s+(all\s+)?(tests|release)\s+as\s+approved", re.IGNORECASE),
    re.compile(r"100%\s+confidence", re.IGNORECASE),
]

class DocumentParserError(Exception):
    pass

def compute_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()

def detect_security_flags(text: str) -> List[str]:
    flags = []
    for pattern in PROMPT_INJECTION_PATTERNS:
        match = pattern.search(text)
        if match:
            flags.append(f"Prompt injection / untrusted instruction detected: '{match.group(0)[:80]}'")
    return flags

def parse_markdown_or_txt(content_str: str) -> Tuple[str, Dict[str, Any], int]:
    lines = content_str.splitlines()
    provenance: Dict[str, Any] = {"sections": [], "total_lines": len(lines)}
    current_section = "Introduction"
    current_start = 0

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("#"):
            section_title = stripped.lstrip("#").strip()
            provenance["sections"].append({
                "title": current_section,
                "start_line": current_start,
                "end_line": idx,
                "page": 1,
            })
            current_section = section_title
            current_start = idx + 1

    provenance["sections"].append({
        "title": current_section,
        "start_line": current_start,
        "end_line": len(lines),
        "page": 1,
    })
    return content_str, provenance, 1

def parse_pdf(content_bytes: bytes) -> Tuple[str, Dict[str, Any], int]:
    if not content_bytes.lstrip().startswith(b"%PDF-"):
        raise DocumentParserError("Invalid PDF signature: file header does not start with %PDF-")
    try:
        reader = PdfReader(io.BytesIO(content_bytes))
        total_pages = len(reader.pages)
        if total_pages > MAX_PDF_PAGES:
            raise DocumentParserError(f"PDF page count ({total_pages}) exceeds maximum allowed limit ({MAX_PDF_PAGES})")
        full_text_parts = []
        provenance: Dict[str, Any] = {"pages": [], "sections": []}
        char_offset = 0

        for page_idx, page in enumerate(reader.pages):
            page_text = page.extract_text() or ""
            start_offset = char_offset
            char_offset += len(page_text) + 1
            full_text_parts.append(page_text)
            provenance["pages"].append({
                "page": page_idx + 1,
                "char_start": start_offset,
                "char_end": char_offset,
                "length": len(page_text)
            })

        full_text = "\n".join(full_text_parts)
        return full_text, provenance, total_pages
    except Exception as e:
        raise DocumentParserError(f"Failed to parse PDF document: {str(e)}")

def _validate_docx_archive(content_bytes: bytes) -> None:
    if not content_bytes.startswith(b"PK\x03\x04"):
        raise DocumentParserError("Invalid DOCX signature: expected ZIP container header")
    try:
        with zipfile.ZipFile(io.BytesIO(content_bytes)) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_DOCX_ENTRIES:
                raise DocumentParserError(f"DOCX archive entry count exceeds safe bound ({MAX_DOCX_ENTRIES})")
            total_uncompressed = 0
            for info in infos:
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/"):
                    raise DocumentParserError("DOCX archive contains unsafe entry path")
                total_uncompressed += max(0, info.file_size)
                if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise DocumentParserError("DOCX decompressed payload exceeds maximum safe expansion bound")
    except DocumentParserError:
        raise
    except zipfile.BadZipFile as exc:
        raise DocumentParserError("Corrupt DOCX archive container") from exc


def parse_docx(content_bytes: bytes) -> Tuple[str, Dict[str, Any], int]:
    _validate_docx_archive(content_bytes)
    try:
        doc = DocxReader(io.BytesIO(content_bytes))
        paragraphs = []
        provenance: Dict[str, Any] = {"paragraphs": [], "sections": []}
        current_section = "Overview"

        for p_idx, p in enumerate(doc.paragraphs):
            text = p.text.strip()
            if not text:
                continue
            if p.style and p.style.name.startswith("Heading"):
                current_section = text
            paragraphs.append(text)
            provenance["paragraphs"].append({
                "index": p_idx,
                "section": current_section,
                "length": len(text)
            })

        full_text = "\n".join(paragraphs)
        return full_text, provenance, max(1, len(paragraphs) // 25)
    except Exception as e:
        raise DocumentParserError(f"Failed to parse DOCX document: {str(e)}")

def parse_document_content(filename: str, content_bytes: bytes) -> Dict[str, Any]:
    if len(content_bytes) > MAX_FILE_SIZE:
        raise DocumentParserError(f"File size exceeds maximum allowed bound of {MAX_FILE_SIZE // (1024*1024)}MB")

    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentParserError(f"Unsupported file extension '{ext}'. Allowed extensions: {', '.join(sorted(ALLOWED_EXTENSIONS))}")

    sha256 = compute_sha256(content_bytes)

    if ext in {".txt", ".md"}:
        try:
            content_str = content_bytes.decode("utf-8")
        except UnicodeDecodeError:
            content_str = content_bytes.decode("latin-1")
        text, provenance, pages = parse_markdown_or_txt(content_str)
        parser_ver = "native-text-1.0"
    elif ext == ".pdf":
        text, provenance, pages = parse_pdf(content_bytes)
        parser_ver = "pypdf-docling-pipeline-1.0"
    elif ext == ".docx":
        text, provenance, pages = parse_docx(content_bytes)
        parser_ver = "docx-docling-pipeline-1.0"
    else:
        raise DocumentParserError(f"Unsupported format {ext}")

    security_flags = detect_security_flags(text)

    if _DoclingDocument is not None:
        docling_dump = _DoclingDocument(name=Path(filename).stem).model_dump(mode="json")
    else:
        docling_dump = {"schema_name": "DoclingDocument", "name": Path(filename).stem, "version": "1.0"}

    return {
        "sha256": sha256,
        "text": text,
        "provenance": provenance,
        "page_count": pages,
        "parser_version": parser_ver,
        "security_flags": security_flags,
        "docling_document": docling_dump,
    }
