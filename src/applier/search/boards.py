"""UK job boards through Tavily only (we never fetch these sites ourselves; read-only discovery, never auto-apply there).

search (basic, include_domains batches) -> extract board pages (<=20 URLs/call) -> find the employer's direct ATS link
in the page; an ATS link goes through ats.enrich, anything else is kept as ats="other" for manual apply (gate review)."""

import re
from datetime import date, datetime, timedelta, timezone

from ..models import Listing
from . import discover as d
from .ats import parse_url
from .store import make_id

BOARD_BATCHES = [
    ["reed.co.uk", "totaljobs.com", "cv-library.co.uk", "uk.indeed.com", "glassdoor.co.uk"],
    ["gradcracker.com", "prospects.ac.uk", "targetjobs.co.uk", "brightnetwork.co.uk", "jobs.ac.uk"],
    ["welcometothejungle.com", "wellfound.com", "workinstartups.com", "escapethecity.org", "linkedin.com/jobs"],
]
_URL = re.compile(r"https?://[^\s)\]>\"'<]+")
# Board search/category pages ("AI Engineer Jobs in Manchester") list many jobs; only single postings are worth extracting.
_LIST_URL = re.compile(r"/q-|-jobs(?:[-/?.]|$)|/jobs/?(?:\?|$)|SRCH_|/jobs/[^/]+/in-|/application-deadlines/", re.I)
_LIST_TITLE = re.compile(r"\bjobs\b|open roles|vacancies|with salaries|updated daily|\bdeadlines\b", re.I)


def is_posting(url: str, title: str) -> bool:
    return not (_LIST_URL.search(url) or _LIST_TITLE.search(title or ""))


def build_board_queries(day: date | None = None, n: int = d.BOARD_SEARCHES) -> list[tuple[str, list[str]]]:
    """(query, domain batch) pairs, deterministic, rotating titles/locations daily; batches round-robin."""
    o = (day or date.today()).toordinal()
    return [(f"{d.TITLES[(o + i) % len(d.TITLES)]} {d.LOCS[(o + i // 3) % len(d.LOCS)]}", BOARD_BATCHES[i % len(BOARD_BATCHES)])
            for i in range(min(n, 12))]


def search_boards() -> tuple[dict[str, dict], int]:
    """Return ({url: {title, content}}, credits). Basic depth (1 credit each)."""
    found, credits = {}, 0
    for q, doms in build_board_queries():
        if d.remaining() <= 0:
            break
        credits += 1
        d.record(1)
        try:
            res = d.post("search", {"query": q, "time_range": "week", "max_results": 10, "include_domains": doms})
            for x in res.get("results", []):
                if x.get("url") and d.title_ok(x.get("title")) and is_posting(x["url"], x.get("title")):
                    found.setdefault(x["url"], {"title": x.get("title") or "", "content": x.get("content") or ""})
        except Exception as e:
            print(f"tavily board error: {type(e).__name__}")
    return found, credits


def extract(urls: list[str], depth: str = "basic") -> tuple[dict[str, str], int]:
    """Tavily /extract in batches of <=20; per 5 successful URLs basic = 1 credit, advanced = 2. Returns ({url: text}, credits)."""
    out, credits, per5 = {}, 0, 2 if depth == "advanced" else 1
    for i in range(0, len(urls), 20):
        chunk = urls[i:i + 20]
        if d.remaining() < -(-len(chunk) // 5) * per5:  # worst-case cost must fit
            break
        try:
            res = d.post("extract", {"urls": chunk, "extract_depth": depth, "format": "markdown"})
        except Exception as e:
            print(f"tavily extract error: {type(e).__name__}")
            continue
        ok = res.get("results", [])
        c = -(-len(ok) // 5) * per5
        d.record(c)
        credits += c
        out.update({r["url"]: r.get("raw_content") or "" for r in ok if r.get("url")})
    return out, credits


_CLOSED = re.compile(r"job is ooo|it'?s not here|^\W*expired\b|\bexpired\s*\n|applications? (?:are |is )?closed|closed to applications|"
                     r"(?:(?:this|the) (?:job|role|position|vacancy|posting) (?:is )?|^\W*)no longer (?:accepting|available|open|taking)|position (?:has been |is )?filled|vacancy (?:has )?closed|"
                     r"page (?:not found|cannot be found)|404 not found|job (?:not found|has been removed)|this job is closed", re.I | re.M)


def is_closed(text: str) -> bool:
    """Dead/expired posting markers in an extracted page. shortcut: regex on the first+last 1500 chars, upgrade if false hits show up."""
    return bool(_CLOSED.search((text or "")[:1500] + "\n" + (text or "")[-1500:]))


def resolve_apply_link(text: str) -> str | None:
    """First direct ATS posting URL found in an extracted board page, else None."""
    for u in _URL.findall(text or ""):
        u = u.rstrip(".,;")
        try:
            if parse_url(u):
                return u
        except Exception:
            continue
    return None


def _company(title: str, host: str) -> str:
    parts = [p.strip() for p in re.split(r"\s+[-|–@]\s+|\s+at\s+", re.sub(r"^job application for\s+", "", title, flags=re.I)) if p.strip()]
    return parts[1] if len(parts) > 1 else host


# TargetJobs pages name the employer on the line after "## Locations" (their titles hold no company).
_ORG = re.compile(r"^## Locations\n+([^\n#\[|*:]{2,120})\n", re.M)  # no "**Location:** ..." lines
_REL = re.compile(r"\b(\d+)\s+(minute|hour|day|week|month)s?\s+ago\b", re.I)  # LinkedIn top card: "5 hours ago"
_ON = re.compile(r"\b(?:placed on|posted on|date posted|posted)\W{0,8}(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\s+(\d{4})", re.I)
_UNIT = {"minute": 60, "hour": 3600, "day": 86400, "week": 7 * 86400, "month": 30 * 86400}


def posted_at(text: str, now: datetime | None = None) -> str | None:
    """Posting time from page text ("5 hours ago", "Placed On: 10th December 2026"), else None. Only the top of the page,
    so related-job lists further down are not read."""
    head, now = (text or "")[:4000], now or datetime.now(timezone.utc)
    if m := _REL.search(head):
        return (now - timedelta(seconds=int(m.group(1)) * _UNIT[m.group(2).lower()])).isoformat(timespec="seconds")
    if m := _ON.search(head):
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try:
                return datetime.strptime(" ".join(m.groups()), fmt).replace(tzinfo=timezone.utc).isoformat(timespec="seconds")
            except ValueError:
                pass
    return None


def board_listing(url: str, title: str, text: str) -> Listing:
    host = re.sub(r"^www\.", "", url.split("/")[2]) if "//" in url else url
    role = re.split(r"\s+[-|–@]\s+|\s+at\s+", re.sub(r"^job application for\s+", "", title, flags=re.I))[0].strip() or title
    company = _company(title, host)
    if m := _ORG.search(text or ""):
        role, company = title.strip(), m.group(1).strip()
    return Listing(id=make_id(url), title=role, company=company, apply_url=url, source=host, ats="other",
                   posted_at=posted_at(text), description=text[:8000])


def _key(l: Listing) -> str:
    n = lambda s: re.sub(r"[^a-z0-9]", "", (s or "").lower())
    return n(l.company) + "|" + n(l.title)


def dedupe(listings: list[Listing]) -> list[Listing]:
    """By apply_url and normalised company+title; a direct ATS/company link beats a board link."""
    best: dict[str, Listing] = {}
    for l in listings:
        k = _key(l)
        cur = best.get(k)
        if cur is None or (cur.ats in (None, "other") and l.ats not in (None, "other")):
            best[k] = l
    seen, out = set(), []
    for l in best.values():
        if make_id(l.apply_url) not in seen:
            seen.add(make_id(l.apply_url))
            out.append(l)
    return out
