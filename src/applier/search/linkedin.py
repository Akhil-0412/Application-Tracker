"""LinkedIn via Tavily only (read-only; we never fetch linkedin.com ourselves, never apply there).

Advanced-extract the PUBLIC guest search page (f_TPR=r86400 = past 24h) -> parse /jobs/view links with title+company from
the slug -> the run then extracts the posting pages like any board page (resolve direct ATS link, else manual apply)."""

import re
from datetime import date
from urllib.parse import quote

from . import discover as d

SEARCHES = 2  # advanced extract = 2 credits per call of 1 URL, so 4 credits per run
MAX_POSTINGS = 15
_VIEW = re.compile(r"https://(?:[a-z]{2,3}\.)?linkedin\.com/jobs/view/([a-z0-9%\-]+?)-(\d{6,})", re.I)


def search_urls(day: date | None = None, n: int = SEARCHES) -> list[str]:
    o = (day or date.today()).toordinal()
    return [f"https://uk.linkedin.com/jobs/search?keywords={quote(d.TITLES[(o + i) % len(d.TITLES)])}"
            f"&location=United%20Kingdom&f_TPR=r86400" for i in range(n)]


def parse(md: str) -> dict[str, dict]:
    """{canonical url: {title, company}} from a guest search page's markdown; slug is 'title-at-company-id'."""
    out = {}
    for m in _VIEW.finditer(md or ""):
        slug, jid = m.group(1), m.group(2)
        role, _, comp = slug.partition("-at-") if "-at-" in slug else (slug, "", "")
        out.setdefault(f"https://uk.linkedin.com/jobs/view/{slug}-{jid}",
                       {"title": role.replace("-", " ").title(), "company": comp.replace("-", " ").title()})
    return out


def search(known: set[str]) -> tuple[dict[str, dict], int]:
    """Return ({url: {title, company}}, credits): new, on-topic postings from the past 24h, capped."""
    from .store import make_id
    found, credits = {}, 0
    for u in search_urls():
        if d.remaining() < 2:
            break
        try:
            res = d.post("extract", {"urls": [u], "extract_depth": "advanced", "format": "markdown"})
        except Exception as e:
            print(f"tavily linkedin error: {type(e).__name__}")
            continue
        ok = res.get("results", [])
        credits += 2 * len(ok)  # shortcut: 2 per page (5-URL batches would be cheaper; we send 1 per call)
        d.record(2 * len(ok))
        for r in ok:
            for url, v in parse(r.get("raw_content")).items():
                if d.title_ok(v["title"]) and make_id(url) not in known:
                    found.setdefault(url, v)
    return dict(list(found.items())[:MAX_POSTINGS]), credits
