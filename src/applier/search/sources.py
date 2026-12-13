"""Reed + Adzuna job APIs. Both return [] silently when keys are absent."""

import os
import re
from datetime import datetime, timezone

import requests

from ..models import Listing
from .ats import is_fresh, iso, text_of
from .discover import ROLES
from .store import make_id


def _json(url, **kw):
    try:
        r = requests.get(url, timeout=15, **kw)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


def _reed_date(s):
    """Reed uses dd/mm/yyyy (date only) in search and ISO-ish in details."""
    if s and re.fullmatch(r"\d\d/\d\d/\d{4}", s):
        return datetime.strptime(s, "%d/%m/%Y").replace(tzinfo=timezone.utc).isoformat(timespec="seconds")
    return iso(s)


def reed() -> list[Listing]:
    key = os.getenv("REED_API_KEY")
    if not key:
        return []
    auth, out = (key, ""), {}
    for role in ROLES:
        d = _json("https://www.reed.co.uk/api/1.0/search", auth=auth,
                  params={"keywords": role, "graduate": "true", "resultsToTake": 50})
        for r in (d or {}).get("results", []):
            out.setdefault(r["jobId"], r)
    res = []
    for jid, r in out.items():
        l = Listing(id=make_id(r["jobUrl"]), title=r["jobTitle"], company=r.get("employerName", ""),
                    location=r.get("locationName", ""), apply_url=r["jobUrl"], source="reed", ats="other",
                    posted_at=_reed_date(r.get("date")), description=text_of(r.get("jobDescription", "")))
        if not is_fresh(l):
            continue  # skip detail fetch for stale ones
        det = _json(f"https://www.reed.co.uk/api/1.0/jobs/{jid}", auth=auth)
        if det:
            l.description = text_of(det.get("jobDescription", "")) or l.description
            l.posted_at = _reed_date(det.get("datePosted")) or l.posted_at
        res.append(l)
    return res


def adzuna() -> list[Listing]:
    app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    if not (app_id and app_key):
        return []
    out = {}
    for role in ROLES:
        d = _json("https://api.adzuna.com/v1/api/jobs/gb/search/1",
                  params={"app_id": app_id, "app_key": app_key, "what": role, "max_days_old": 2,
                          "results_per_page": 50, "content-type": "application/json"})
        for r in (d or {}).get("results", []):
            out.setdefault(r["redirect_url"], Listing(
                id=make_id(r["redirect_url"]), title=r["title"], company=(r.get("company") or {}).get("display_name", ""),
                location=(r.get("location") or {}).get("display_name", ""), apply_url=r["redirect_url"],
                source="adzuna", ats="other", posted_at=iso(r.get("created")), description=text_of(r.get("description", ""))))
    return list(out.values())
