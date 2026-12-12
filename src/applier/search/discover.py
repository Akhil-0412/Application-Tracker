"""Tavily discovery on ATS domains + a per-day search budget (<=25/day, free plan 1000/month)."""

import json
import os
from datetime import date
from pathlib import Path

import requests

DOMAINS = ["boards.greenhouse.io", "job-boards.greenhouse.io", "jobs.lever.co", "jobs.eu.lever.co",
           "jobs.ashbyhq.com", "apply.workable.com"]
ROLES = ["AI Engineer", "Machine Learning Engineer", "Data Scientist", "Applied Scientist", "MLOps", "NLP",
         "Computer Vision"]
LEVELS = ["graduate", "junior", "associate", "intern", "entry level"]
LOCS = ["UK", "London", "remote UK"]
MAX_PER_RUN, DAILY_LIMIT = 12, 25
USAGE_FILE = Path(__file__).resolve().parents[3] / ".cache" / "tavily_usage.json"


def build_queries(day: date | None = None, n: int = MAX_PER_RUN) -> list[str]:
    """Deterministic, rotates daily; n<=12 consecutive roles-offsets so all 7 roles are covered when n>=7."""
    d = (day or date.today()).toordinal()
    n = min(n, MAX_PER_RUN)
    return [f"{LEVELS[(d + i) % 5]} {ROLES[(d + i) % 7]} {LOCS[(d + i // 2) % 3]}" for i in range(n)]


def used_today() -> int:
    try:
        u = json.loads(USAGE_FILE.read_text())
        return u["count"] if u.get("date") == date.today().isoformat() else 0
    except Exception:
        return 0


def _record(calls: int) -> None:
    USAGE_FILE.parent.mkdir(exist_ok=True)
    USAGE_FILE.write_text(json.dumps({"date": date.today().isoformat(), "count": used_today() + calls}))


def discover() -> tuple[list[str], int]:
    """Return (urls, tavily_calls_used). Stops at the daily budget; HTTP errors skip that query."""
    key = os.getenv("TAVILY_API_KEY")
    budget = min(MAX_PER_RUN, DAILY_LIMIT - used_today())
    if not key or budget <= 0:
        return [], 0
    urls, calls = [], 0
    for q in build_queries(n=budget):
        calls += 1
        try:
            r = requests.post("https://api.tavily.com/search", timeout=30,
                              headers={"Authorization": f"Bearer {key}"},
                              json={"query": q, "time_range": "day", "max_results": 20, "include_domains": DOMAINS})
            r.raise_for_status()
            urls += [x["url"] for x in r.json().get("results", []) if x.get("url")]
        except Exception as e:
            print(f"tavily error for '{q}': {type(e).__name__}")
    _record(calls)
    return list(dict.fromkeys(urls)), calls
