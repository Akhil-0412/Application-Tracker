"""Persist listings to the shared `listings` table, deduped by normalised apply_url."""

import hashlib
import json
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit

from ..db import connect
from ..models import Listing


def normalize_url(url: str) -> str:
    """Lowercase host, drop fragment/trailing slash/query (keep gh_jid, the only id on some URLs)."""
    p = urlsplit(url.strip())
    keep = [(k, v) for k, v in parse_qsl(p.query) if k == "gh_jid"]
    return f"{p.scheme.lower()}://{p.netloc.lower()}{p.path.rstrip('/')}" + (f"?{urlencode(keep)}" if keep else "")


def make_id(url: str) -> str:
    return hashlib.sha1(normalize_url(url).encode()).hexdigest()[:16]


def known_ids() -> set[str]:
    conn = connect()
    try:
        return {r[0] for r in conn.execute("SELECT id FROM listings").fetchall()}
    finally:
        getattr(conn, "close", lambda: None)()


def save(listings: list[Listing]) -> tuple[int, int]:
    """Insert listings; return (new, dup). Dups inside the batch count too."""
    new = dup = 0
    seen: set[str] = set()
    conn = connect()
    try:
        for l in listings:
            lid = make_id(l.apply_url)
            if lid in seen or conn.execute("SELECT 1 FROM listings WHERE id=?", (lid,)).fetchone():
                dup += 1
                continue
            seen.add(lid)
            conn.execute(
                "INSERT OR IGNORE INTO listings (id,title,company,location,apply_url,source,ats,posted_at,"
                "description,gate,gate_reasons,found_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (lid, l.title, l.company, l.location, normalize_url(l.apply_url), l.source, l.ats, l.posted_at,
                 l.description, l.gate, json.dumps(l.gate_reasons),
                 datetime.now(timezone.utc).isoformat(timespec="seconds")))
            new += 1
        conn.commit()
    finally:
        getattr(conn, "close", lambda: None)()
    return new, dup
