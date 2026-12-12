"""ATS URL parsing + verification/enrichment through the public, unauthenticated ATS APIs."""

import html
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import requests

from ..models import Listing
from .store import make_id

_ashby_cache: dict[str, list] = {}  # org -> jobs, per run


def parse_url(url: str):
    """Return (ats, org, job_id) or None."""
    p = urlsplit(url)
    host, seg, q = p.netloc.lower(), [s for s in p.path.split("/") if s], parse_qs(p.query)
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io"):
        org = q["for"][0] if seg[:1] == ["embed"] and "for" in q else (seg[0] if seg else None)
        m = re.search(r"/jobs/(\d+)", p.path)
        jid = m.group(1) if m else (q.get("gh_jid") or q.get("token") or [None])[0]
        return ("greenhouse", org, jid) if org and jid else None
    if host in ("jobs.lever.co", "jobs.eu.lever.co") and len(seg) >= 2:
        return ("lever_eu" if "eu" in host else "lever", seg[0], seg[1])
    if host == "jobs.ashbyhq.com" and len(seg) >= 2:
        return ("ashby", seg[0], seg[1])
    if host == "apply.workable.com" and len(seg) >= 3 and seg[1] == "j":
        return ("workable", seg[0], seg[2])
    return None


def _get(url: str):
    """JSON or None (404/any error). Polite timeout; the single seam tests mock."""
    try:
        r = requests.get(url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


def text_of(s: str, escaped: bool = False) -> str:
    if escaped:
        s = html.unescape(s)
    s = re.sub(r"</(?:p|li|h\d|div)>|<br\s*/?>", "\n", s or "", flags=re.I)
    return re.sub(r"\n\s*\n+", "\n", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def iso(v) -> str | None:
    """ISO string or epoch-ms -> ISO UTC."""
    if not v:
        return None
    try:
        d = datetime.fromtimestamp(v / 1000, timezone.utc) if isinstance(v, (int, float)) \
            else datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return None  # a bad date must not abort the whole run
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).isoformat(timespec="seconds")


def is_fresh(l: Listing, hours: int = 48, now: datetime | None = None) -> bool:
    if not l.posted_at:
        return False
    return (now or datetime.now(timezone.utc)) - datetime.fromisoformat(l.posted_at) <= timedelta(hours=hours)


def enrich(url: str) -> Listing | None:
    parsed = parse_url(url)
    if not parsed:
        return None
    ats, org, jid = parsed
    f = {"greenhouse": _greenhouse, "lever": _lever, "lever_eu": _lever, "ashby": _ashby, "workable": _workable}[ats]
    try:
        d = f(org, jid, ats == "lever_eu")
    except Exception:  # unexpected JSON shape from one posting must not abort the batch
        return None
    if not d:
        return None
    return Listing(id=make_id(url), apply_url=url, source=ats.replace("_eu", ""), ats=ats.replace("_eu", ""), **d)


def _greenhouse(org, jid, _):
    j = _get(f"https://boards-api.greenhouse.io/v1/boards/{org}/jobs/{jid}")
    if not j:
        return None
    return dict(title=j["title"], company=j.get("company_name") or org, location=(j.get("location") or {}).get("name", ""),
                posted_at=iso(j.get("first_published") or j.get("updated_at")),
                description=text_of(j.get("content", ""), escaped=True))


def _lever(site, jid, eu):
    j = _get(f"https://api.{'eu.' if eu else ''}lever.co/v0/postings/{site}/{jid}")
    if not j:
        return None
    cat = j.get("categories") or {}
    parts = [j.get("descriptionPlain", "")] + [f"{x.get('text', '')}\n{text_of(x.get('content', ''))}" for x in j.get("lists", [])]
    parts.append(j.get("additionalPlain", ""))
    return dict(title=j["text"], company=site, location="; ".join(cat.get("allLocations") or [cat.get("location") or ""]),
                posted_at=iso(j.get("createdAt")), description="\n".join(p for p in parts if p))


def _ashby(org, jid, _):
    if org not in _ashby_cache:
        b = _get(f"https://api.ashbyhq.com/posting-api/job-board/{org}")
        _ashby_cache[org] = b.get("jobs", []) if b else []
    j = next((x for x in _ashby_cache[org] if x.get("id") == jid), None)
    if not j:
        return None
    locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations", [])]
    return dict(title=j["title"], company=org, location="; ".join(x for x in locs if x), posted_at=iso(j.get("publishedAt")),
                description=j.get("descriptionPlain") or text_of(j.get("descriptionHtml", "")))


def _workable(account, code, _):
    # shortcut: v1 single-job endpoint works unauthenticated; it has no company display name, so the slug is used.
    j = _get(f"https://apply.workable.com/api/v1/accounts/{account}/jobs/{code}")
    if not j or j.get("state", "published") != "published":
        return None
    loc = j.get("location") or {}
    where = ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)
    if j.get("remote"):
        where = f"Remote - {where}" if where else "Remote"
    desc = "\n".join(text_of(j.get(k) or "") for k in ("description", "requirements", "benefits"))
    return dict(title=j["title"], company=account, location=where, posted_at=iso(j.get("published")), description=desc.strip())
