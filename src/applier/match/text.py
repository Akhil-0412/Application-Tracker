"""Resume text extraction, PII scrubbing and quote verification (no LLM here)."""

import re
from pathlib import Path

URL = re.compile(r"(https?://\S+|www\.\S+|\b[\w-]+\.(?:com|dev|io|me|ai|net|org|co\.uk)(?:/\S*)?)", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d ().-]{8,}\d)(?!\w)")
POSTCODE = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}\b", re.I)
STREET = re.compile(r"\b\d+[A-Za-z]?,? (?:[A-Z][a-z]+ ){1,3}(?i:street|st|road|rd|lane|ln|avenue|ave|close|drive|court|way|crescent)\b|^\s*(?i:flat|apt|unit)\b")


def extract_text(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        import pymupdf as fitz
        pages = []
        for page in fitz.open(path):
            w = page.rect.width
            blocks = [b for b in page.get_text("blocks") if b[6] == 0]
            # shortcut: column = left/right half by x0; a full-width header lands in the left column's top.
            blocks.sort(key=lambda b: (b[0] >= 0.5 * w and (b[2] - b[0]) < 0.7 * w, b[1], b[0]))
            pages.append("\n".join(b[4].strip() for b in blocks))
        return "\n".join(pages)
    if path.suffix.lower() == ".docx":
        import docx
        d = docx.Document(path)
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            parts += [c.text for r in t.rows for c in r.cells]
        return "\n".join(parts)
    return path.read_text(encoding="utf-8", errors="ignore")


def scrub(raw: str) -> str:
    """Remove name, email, phone, address and links. Run before any LLM call."""
    lines = [l for l in raw.splitlines() if l.strip()]
    skip = 1 if lines and re.fullmatch(r"\W*(curriculum vitae|resume|r\u00e9sum\u00e9|cv)\W*", lines[0], re.I) else 0
    lines = lines[skip:]
    name_tokens = re.findall(r"[^\W\d_]{2,}", re.split(r"[|,]", lines[0])[0]) if lines else []
    out = []
    for i, line in enumerate(lines):
        if i == 0:
            continue  # first line is the name
        had = bool(URL.search(line) or EMAIL.search(line) or PHONE.search(line))
        line = PHONE.sub("", EMAIL.sub("", URL.sub("", line)))
        if i < 8 and (POSTCODE.search(line) or STREET.search(line)):
            continue
        if had and len(re.sub(r"[\W_]", "", line)) < 25:
            continue  # contact-only line
        for t in name_tokens:
            line = re.sub(rf"(?<!\w){t}(?!\w)", "", line, flags=re.I)
        out.append(line.strip())
    return "\n".join(l for l in out if l)


STOP = {"a", "an", "the", "and", "or", "of", "in", "to", "with", "for", "i", "is", "on", "at", "as"}


def norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9%+#.]+", " ", s.lower())
    return re.sub(r"\s+", " ", re.sub(r"(?<![a-z0-9])\.|\.(?![a-z0-9])", " ", s)).strip()  # keep dots inside tokens (node.js), drop sentence dots


def quote_ok(quote: str, raw_text: str) -> bool:
    """A quote counts only if it is a real substring of the resume (normalised)."""
    q = norm(quote)
    if q in STOP or len(q.split()) > 40:
        return False
    return bool(q) and f" {q} " in f" {norm(raw_text)} "  # word-boundary match so "R" or "Go" cannot hit inside words


def ask_json(messages, exclude=()):
    """chat_json, but if a provider returns truncated/invalid JSON, retry on the next provider."""
    import json
    from .. import llm
    skipped = tuple(exclude)
    while True:
        try:
            res = llm.chat_json(messages, tier="smart", exclude=skipped)
            if not isinstance(res[0], dict):
                raise json.JSONDecodeError("not an object", "", 0)
            return res
        except json.JSONDecodeError:
            # chat_json hides which provider failed; probe order is fixed, so exclude by retrying with growing list
            nxt = next((n for n in ("gemini", "tokenrouter", "groq") if n not in skipped), None)
            if nxt is None or len(skipped) >= 2:
                raise
            skipped += (nxt,)
