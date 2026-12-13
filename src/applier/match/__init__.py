"""Match pipeline (team B): parse resumes, parse JD, judge, persist."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .. import db
from ..models import MatchResult, ResumeProfile
from .jd import parse_jd
from . import judge as _judge
from .resume import parse_resumes


WORKERS = 4


def score_listing(listing_id: str) -> list[MatchResult]:
    """Score every stored resume against one listing; best first. Persists jd_profiles and match_results."""
    conn = db.connect()
    row = conn.execute("SELECT description FROM listings WHERE id=?", (listing_id,)).fetchone()
    if not row:
        raise KeyError(f"listing {listing_id} not found")
    desc = row[0] or ""
    jd = parse_jd(listing_id, desc, conn)
    resumes = [ResumeProfile(**json.loads(r[0])) for r in conn.execute("SELECT data FROM resumes").fetchall()]
    # Judging is network-bound: run resumes concurrently, bounded to stay inside free-tier rate limits.
    with ThreadPoolExecutor(max_workers=min(WORKERS, max(1, len(resumes)))) as ex:
        results = sorted(ex.map(lambda r: _judge.judge(jd, r, desc), resumes), key=lambda m: -(m.score or 0))
    now = datetime.now(timezone.utc).isoformat()
    for m in results:
        if m.score is None:  # failed judge: keep any existing row so run.py retries
            continue
        conn.execute("INSERT OR REPLACE INTO match_results VALUES (?,?,?,?,?)",
                     (m.listing_id, m.resume_id, m.score, m.model_dump_json(), now))
    conn.commit()
    return results


__all__ = ["parse_resumes", "score_listing"]
