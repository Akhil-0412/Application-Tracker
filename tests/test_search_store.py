import json
from datetime import date

import pytest

import src.applier.db as applier_db
from src.applier.models import Listing
from src.applier.search import discover, store
from src.db_client import DBClient


def lst(url, title="t"):
    return Listing(id="ignored", title=title, company="c", apply_url=url, source="lever", gate="pass", gate_reasons=["a"])


def test_normalise_and_id():
    base = store.make_id("https://jobs.lever.co/acme/abc")
    for u in ("HTTPS://Jobs.Lever.co/acme/abc/", "https://jobs.lever.co/acme/abc?utm_source=x#frag", " https://jobs.lever.co/acme/abc "):
        assert store.make_id(u) == base
    assert store.make_id("https://jobs.lever.co/acme/abd") != base
    assert store.normalize_url("https://Boards.greenhouse.io/acme?gh_jid=5&utm=1") == "https://boards.greenhouse.io/acme?gh_jid=5"
    assert store.make_id("https://x.com/j?gh_jid=5") != store.make_id("https://x.com/j?gh_jid=6")


@pytest.fixture
def tmpdb(tmp_path, monkeypatch):
    # DBClient's default path is bound at def time, so patch the class the applier db module uses.
    monkeypatch.setattr(applier_db, "DBClient", lambda: DBClient(tmp_path / "t.db"))
    return tmp_path / "t.db"


def test_save_dedupe(tmpdb):
    batch = [lst("https://jobs.lever.co/a/1"), lst("https://jobs.lever.co/a/1/?x=1"), lst("https://jobs.lever.co/a/2")]
    assert store.save(batch) == (2, 1)
    assert store.save(batch) == (0, 3)  # across runs
    assert store.known_ids() == {store.make_id("https://jobs.lever.co/a/1"), store.make_id("https://jobs.lever.co/a/2")}
    row = applier_db.connect().execute("SELECT gate_reasons, found_at, id FROM listings LIMIT 1").fetchone()
    assert json.loads(row[0]) == ["a"] and row[1] and len(row[2]) == 16


def test_query_budget_and_coverage():
    for d in range(date(2026, 12, 1).toordinal(), date(2026, 12, 15).toordinal()):
        qs = discover.build_queries(date.fromordinal(d), n=12)
        assert len(qs) <= 12 and qs == discover.build_queries(date.fromordinal(d), n=12)
        for t in discover.TITLES:
            assert any(q.startswith(t) for q in qs), (d, t)
        assert all(any(q.split(" -")[0].endswith(loc) for loc in discover.LOCS) for q in qs)
    assert len(discover.build_queries(n=50)) == 12 and len(discover.build_queries()) == discover.ATS_SEARCHES
    assert discover.build_queries(date(2026, 12, 1)) != discover.build_queries(date(2026, 12, 2))


@pytest.mark.parametrize("title,ok", [
    ("Job Application for Graduate Data Scientist at Acme", True),
    ("Job Application for Senior Data Scientist at Acme", False),
    ("Job Application for Account Executive at Data Corp", False),
    ("Machine Learning Intern 2027", True),
    ("Principal ML Engineer", False),
    ("Customer Success Manager", False),
    ("", True), (None, True),
])
def test_title_ok(title, ok):
    assert discover.title_ok(title) is ok


def test_discover_budget_and_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(discover, "USAGE_FILE", tmp_path / "u.json")
    monkeypatch.setenv("TAVILY_API_KEY", "k")
    posts = []

    class R:
        def __init__(s, bad): s.bad = bad
        def raise_for_status(s):
            if s.bad: raise RuntimeError("500")
        def json(s): return {"results": [{"url": "https://jobs.lever.co/a/1", "title": "T"}]}

    monkeypatch.setattr(discover.requests, "post", lambda *a, **k: posts.append(k) or R(len(posts) == 2))
    urls, credits = discover.discover()
    n = discover.ATS_SEARCHES
    assert credits == n and urls == {"https://jobs.lever.co/a/1": "T"}
    assert posts[0]["json"]["time_range"] == "week" and posts[0]["headers"]["Authorization"] == "Bearer k"
    assert "country" not in posts[0]["json"] and discover.used_today() == n
    discover.record(discover.DAILY_CREDITS - 2 * n + 1)  # n - 1 credits left: the run stops at the budget
    assert discover.discover()[1] == n - 1 and discover.used_today() == 30
    assert discover.discover()[1] == 0 and discover.remaining() == 0


def test_corrupt_usage_file_counts_as_cap_used(tmp_path, monkeypatch):
    from src.applier.search import discover as D
    f = tmp_path / "u.json"; f.write_text("{trunc")
    monkeypatch.setattr(D, "USAGE_FILE", f)
    assert D.remaining() <= 0
    f.write_text("{}"); f.unlink(); D.record(3); assert D.used_today() == 3
