"""
Document ingestion utilities — read text from common file formats.

Supports: .txt, .md, .json, .csv, .pdf (with pdfminer optional).
"""

import json
from pathlib import Path
from typing import Any


def ingest(path: Path) -> str:
    """
    Read document text from a file.

    Dispatches by extension. Returns plain UTF-8 text.
    """
    suffix = path.suffix.lower()
    if suffix in (".txt", ".md"):
        return path.read_text(encoding="utf-8")
    if suffix == ".json":
        return json.dumps(json.loads(path.read_text()), indent=2)
    if suffix == ".csv":
        return path.read_text(encoding="utf-8")
    if suffix == ".pdf":
        return _ingest_pdf(path)
    raise ValueError(f"Unsupported document format: {suffix}")


def _ingest_pdf(path: Path) -> str:
    """Extract text from PDF using pdfminer.six (optional dependency)."""
    try:
        from pdfminer.high_level import extract_text
        return extract_text(str(path))
    except ImportError as exc:
        raise ImportError(
            "PDF ingestion requires pdfminer.six: pip install pdfminer.six"
        ) from exc


def ingest_directory(directory: Path, extensions: list[str] | None = None) -> dict[str, str]:
    """
    Ingest all supported documents in a directory.

    Returns: {filename: text_content}
    """
    allowed = {f".{e.lstrip('.')}" for e in (extensions or ["txt", "md", "pdf", "json", "csv"])}
    results = {}
    for path in sorted(directory.iterdir()):
        if path.is_file() and path.suffix.lower() in allowed:
            try:
                results[path.name] = ingest(path)
            except Exception:
                pass
    return results
