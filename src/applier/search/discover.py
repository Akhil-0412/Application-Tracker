"""Tavily discovery on ATS domains + a per-day CREDIT budget (<=30/day, free plan 1000/month).

Tavily credits (docs.tavily.com/documentation/api-credits): search basic=1, advanced=2; extract basic=1 per 5
successful URLs, advanced=2 per 5 (failures are free); map 1 per 10 pages (2 with instructions); crawl = map + extract;
research 4-250 (never used in the daily run). The usage file counts credits, not calls."""

import json
import os
import re
from datetime import date
from pathlib import Path

import requests

DOMAINS = ["boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.lever.co", "jobs.eu.lever.co",
           "jobs.ashbyhq.com", "apply.workable.com"]
ROLES = ["AI Engineer", "Machine Learning Engineer", "Data Scientist", "Applied Scientist", "MLOps", "NLP",
         "Computer Vision"]  # keyword roles for Reed/Adzuna (sources.py)
TITLES = ["Graduate Machine Learning Engineer", "Junior Data Scientist", "AI Engineer Graduate",
          "Machine Learning Intern 2027", "Associate Data Scientist", "Graduate AI Engineer",
          "Junior Machine Learning Engineer", "Applied Scientist Graduate", "Graduate Data Scientist",
          "Junior AI Engineer"]
LOCS = ["United Kingdom", "London", "UK"]
# Tavily has no -term/quoted-phrase operators (semantic search); the negatives are only a soft hint, the title prefilter is the real guard.
NEG = "-senior -staff -principal -manager"
# Per run (30 cap): ATS searches 3 + board searches 6 + LinkedIn 4 + board extract <=4 + LinkedIn advanced extract <=6 = <=23.
# ATS is 3, not 6: on 14 Dec, 6 ATS searches gave 57 URLs, 51 dropped by title, 1 fresh job.
DAILY_CREDITS, ATS_SEARCHES, BOARD_SEARCHES, EXTRACT_URLS = 30, 3, 6, 20
MAX_PER_RUN = max(ATS_SEARCHES, BOARD_SEARCHES)
USAGE_FILE = Path(__file__).resolve().parents[3] / ".cache" / "tavily_usage.json"


def build_queries(day: date | None = None, n: int = ATS_SEARCHES) -> list[str]:
    """Deterministic, role-first, rotates daily; up to 12 consecutive offsets cover all 10 titles."""
    d = (day or date.today()).toordinal()
    n = min(n, 12)
    return [f"{TITLES[(d + i) % len(TITLES)]} {LOCS[(d + i // 2) % len(LOCS)]} {NEG}" for i in range(n)]


_PREFIX = re.compile(r"^\s*job application for\s+", re.I)


def title_ok(title: str | None) -> bool:
    """Cheap pre-verification check on a Tavily result title; keeps the URL when the title is missing/unparseable."""
    from .gate import _ROLE, _SENIOR
    t = _PREFIX.sub("", title or "")
    t = re.split(r"\s+(?:at|@)\s+", t)[0].strip()
    return not t or (bool(_ROLE.search(t)) and not _SENIOR.search(t))


def used_today() -> int:
    try:
        u = json.loads(USAGE_FILE.read_text())
        return u["count"] if u.get("date") == date.today().isoformat() else 0
    except FileNotFoundError:
        return 0
    except Exception:
        return DAILY_CREDITS  # unreadable usage file: treat the cap as used rather than silently resetting it


def remaining() -> int:
    return DAILY_CREDITS - used_today()


def record(credits: int) -> None:
    USAGE_FILE.parent.mkdir(exist_ok=True)
    tmp = USAGE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"date": date.today().isoformat(), "count": used_today() + credits}))
    os.replace(tmp, USAGE_FILE)  # atomic: a crash cannot leave a half-written file


def post(path: str, payload: dict) -> dict:
    """Single Tavily seam (tests mock requests.post); raises on HTTP error."""
    r = requests.post(f"https://api.tavily.com/{path}", timeout=60,
                      headers={"Authorization": f"Bearer {os.getenv('TAVILY_API_KEY')}"}, json=payload)
    r.raise_for_status()
    return r.json()


def discover() -> tuple[dict[str, str], int]:
    """Return ({url: title}, credits_used). 1 credit per basic search; stops at the daily budget; errors skip that query."""
    if not os.getenv("TAVILY_API_KEY"):
        return {}, 0
    urls, credits = {}, 0
    for q in build_queries(n=ATS_SEARCHES):
        if remaining() <= 0:
            break
        credits += 1
        record(1)  # charged per attempt, so a crash cannot hide spend
        try:
            # time_range=week + no country: day+country returned 5 URLs from 12 queries (too sparse); freshness is checked via the ATS date.
            res = post("search", {"query": q, "time_range": "week", "max_results": 20, "include_domains": DOMAINS})
            for x in res.get("results", []):
                if x.get("url"):
                    urls.setdefault(x["url"], x.get("title") or "")
        except Exception as e:
            print(f"tavily error for '{q}': {type(e).__name__}")
    return urls, credits
