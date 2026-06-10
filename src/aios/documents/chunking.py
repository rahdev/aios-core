"""
Text chunking utilities for document processing pipelines.
"""


def chunk_by_tokens(text: str, max_tokens: int = 512, overlap: int = 50) -> list[str]:
    """
    Split text into overlapping word-based chunks.

    Approximates tokens as words (1 word ≈ 1.3 tokens for English).
    Use a proper tokenizer for exact token counts.
    """
    words = text.split()
    chunks = []
    step = max_tokens - overlap
    for i in range(0, len(words), step):
        chunk = " ".join(words[i : i + max_tokens])
        if chunk:
            chunks.append(chunk)
    return chunks


def chunk_by_paragraphs(text: str, max_chars: int = 2000) -> list[str]:
    """Split text on double-newlines, merging short paragraphs up to max_chars."""
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks = []
    current = ""
    for para in paragraphs:
        if current and len(current) + len(para) + 2 > max_chars:
            chunks.append(current)
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current:
        chunks.append(current)
    return chunks


def chunk_by_lines(text: str, lines_per_chunk: int = 50, overlap: int = 5) -> list[str]:
    """Split text into overlapping line-based chunks."""
    lines = text.splitlines()
    chunks = []
    step = lines_per_chunk - overlap
    for i in range(0, len(lines), step):
        chunk = "\n".join(lines[i : i + lines_per_chunk])
        if chunk.strip():
            chunks.append(chunk)
    return chunks
