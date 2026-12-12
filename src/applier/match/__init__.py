"""Match pipeline (team B): parse resumes, parse JD, judge, persist."""

import json
from datetime import datetime, timezone

from .. import db
from ..models import MatchResult, ResumeProfile
from .jd import parse_jd
from . import judge as _judge
from .resume import parse_resumes


def score_listing(listing_id: str) -> list[MatchResult]:
    """Score every stored resume against one listing; best first. Persists jd_profiles and match_results."""
    conn = db.connect()
    row = conn.execute("SELECT description FROM listings WHERE id=?", (listing_id,)).fetchone()
    if not row:
        raise KeyError(f"listing {listing_id} not found")
    desc = row[0] or ""
    jd = parse_jd(listing_id, desc, conn)
    resumes = [ResumeProfile(**json.loads(r[0])) for r in conn.execute("SELECT data FROM resumes").fetchall()]
    results = sorted((_judge.judge(jd, r, desc) for r in resumes), key=lambda m: -m.score)
    now = datetime.now(timezone.utc).isoformat()
    for m in results:
        conn.execute("INSERT OR REPLACE INTO match_results VALUES (?,?,?,?,?)",
                     (m.listing_id, m.resume_id, m.score, m.model_dump_json(), now))
    conn.commit()
    return results


__all__ = ["parse_resumes", "score_listing"]
