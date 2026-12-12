"""Answer memory: exact normalised match, then token-Jaccard similarity. Only confirmed answers are stored."""

import json
import re
from datetime import datetime, timezone

from ..db import connect

THRESHOLD = 0.8
_STOP = {"the", "a", "an", "of", "to", "in", "is", "are", "you", "your", "do", "for", "and", "or", "please"}
# Identity lives in the profile; why_company is per-company and must never be reused.
_NOT_STORED = {"identity", "why_company"}


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()


def _tokens(text: str) -> set[str]:
    return {t for t in norm(text).split() if t not in _STOP}


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def lookup(question: str, category: str) -> tuple[str, float] | None:
    """Return (answer, similarity) or None. similarity 1.0 means exact."""
    if category == "why_company":
        return None
    q, qt = norm(question), _tokens(question)
    with connect() as conn:
        rows = conn.execute("SELECT question, answer, embedding FROM answer_memory ORDER BY confirmed_at DESC").fetchall()
    best = None
    for r in rows:
        if norm(r["question"]) == q:
            return r["answer"], 1.0
        sim = _jaccard(qt, set(json.loads(r["embedding"] or "[]")))
        if sim >= THRESHOLD and (best is None or sim > best[1]):
            best = (r["answer"], sim)
    return best


def store(question: str, category: str, answer: str, company: str = "") -> bool:
    if category in _NOT_STORED or not answer.strip():
        return False
    with connect() as conn:
        conn.execute("DELETE FROM answer_memory WHERE question = ? AND COALESCE(company,'') = ?", (question, company))
        conn.execute(
            "INSERT INTO answer_memory (question, category, answer, company, embedding, confirmed_at) VALUES (?,?,?,?,?,?)",
            (question, category, answer, company, json.dumps(sorted(_tokens(question))),
             datetime.now(timezone.utc).isoformat()))
        conn.commit()
    return True
