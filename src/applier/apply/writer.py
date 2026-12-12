"""Grounded answer writer: uses only fetched company facts (with source URLs) and the user's story bank."""

import json
import re
import urllib.request
from html import unescape
from pathlib import Path

from .. import llm
from ..db import connect

HERE = Path(__file__).parent
BANNED = ["passionate", "excited to", "leverage", "fast-paced", "dynamic", "synergy"]
DEFAULT_WORDS = 120


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower()).strip()


def fetch_text(url: str, limit: int = 8000) -> str:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (applier fact fetch)"})
        html = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore")
    except Exception:
        return ""
    html = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", html)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()[:limit]


def load_stories(path: Path | None = None) -> list[dict]:
    """Real stories.json only; the example file is placeholders and must never ground an answer."""
    p = path or HERE / "stories.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def word_limit(question: str) -> int:
    m = re.search(r"(\d+)\s*words?", question, re.I)
    return int(m.group(1)) if m else DEFAULT_WORDS


def company_facts(listing: dict) -> list[dict]:
    """Facts [{fact, quote, source_url}] extracted from the JD and the company site; quotes must be verbatim."""
    sources = [(listing["apply_url"], listing.get("description") or fetch_text(listing["apply_url"]))]
    slug = re.sub(r"[^a-z0-9]", "", listing["company"].lower())
    home = f"https://www.{slug}.com"
    text = fetch_text(home) if slug else ""
    if listing["company"].lower() in text.lower():  # guard against landing on an unrelated domain
        sources.append((home, text))
    facts = []
    for url, text in sources:
        if not text:
            continue
        data, _ = llm.chat_json([
            {"role": "system", "content": "Extract up to 5 concrete facts about the company (product, mission, customers, "
             'tech, team) from the text. Return JSON {"facts":[{"fact":"...","quote":"exact substring of the text"}]}. '
             "No marketing claims you cannot quote."},
            {"role": "user", "content": text[:6000]}], tier="fast")
        for f in data.get("facts", []):
            if f.get("quote") and _norm(f["quote"]) in _norm(text):  # verify grounding
                facts.append({"fact": f["fact"], "quote": f["quote"], "source_url": url})
    return facts


def _violations(answer: str, limit: int) -> list[str]:
    bad = [f"uses banned word '{w}'" for w in BANNED if w in answer.lower()]
    if len(answer.split()) > limit:
        bad.append(f"over {limit} words")
    return bad


def _unsupported(answer: str, facts: list[dict], stories: list[dict]) -> list[str]:
    data, _ = llm.chat_json([
        {"role": "system", "content": 'List every factual claim in ANSWER that is not stated in FACTS or STORIES. '
         'Return JSON {"unsupported":["claim", ...]}; empty list if all are supported.'},
        {"role": "user", "content": f"FACTS: {json.dumps(facts)}\nSTORIES: {json.dumps(stories)}\nANSWER: {answer}"}], tier="smart")
    return data.get("unsupported", [])


def write_answer(listing: dict, question: str, facts: list[dict], stories: list[dict]) -> str:
    """Draft, then reject clichés / over-length / unsupported claims (one retry). Returns "" rather than fabricate."""
    if not facts and not stories:
        return ""
    limit = word_limit(question)
    prompt = (f"Question: {question}\nCompany: {listing['company']}\nRole: {listing['title']}\n"
              f"FACTS (cite only these): {json.dumps(facts)}\nSTORIES (the only things you may say about the candidate): {json.dumps(stories)}\n"
              f"Write a plain, specific first-person answer in at most {limit} words. Use only the FACTS and STORIES. "
              f"Never use: {', '.join(BANNED)}. Do not invent experience, numbers or opinions about the company.")
    problems: list[str] = []
    for _ in range(2):
        msg = prompt + (f"\nFix these problems from your last draft: {problems}" if problems else "")
        answer, _ = llm.chat([{"role": "user", "content": msg}], tier="smart")
        problems = _violations(answer, limit)
        if not problems:
            problems = [f"unsupported claim: {c}" for c in _unsupported(answer, facts, stories)]
        if not problems:
            return answer.strip()
    return ""


_FACTS: dict[tuple[str, str], list[dict]] = {}  # (run_id, company) -> facts; one fetch per run, not per textarea


def draft_answer(listing_id: str, question: str, run_id: str = "") -> str:
    """Public writer entry point. No PII is sent to the LLM: only company text, the question and stories."""
    with connect() as conn:
        row = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    if not row:
        return ""
    listing = dict(row)
    key = (run_id, listing["company"].lower())
    if not run_id:
        facts = company_facts(listing)
    else:
        if len(_FACTS) > 50:
            _FACTS.clear()
        facts = _FACTS.get(key)
        if facts is None:
            facts = _FACTS[key] = company_facts(listing)
    return write_answer(listing, question, facts, load_stories())
