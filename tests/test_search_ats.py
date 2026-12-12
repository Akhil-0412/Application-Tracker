from datetime import datetime, timedelta, timezone

import pytest

from src.applier.search import ats


@pytest.mark.parametrize("url,want", [
    ("https://boards.greenhouse.io/stripe/jobs/8332467", ("greenhouse", "stripe", "8332467")),
    ("https://job-boards.greenhouse.io/anthropic/jobs/123?utm=x", ("greenhouse", "anthropic", "123")),
    ("https://job-boards.greenhouse.io/embed/job_app?for=acme&token=999", ("greenhouse", "acme", "999")),
    ("https://boards.greenhouse.io/acme?gh_jid=555", ("greenhouse", "acme", "555")),
    ("https://jobs.lever.co/leverdemo/ad208490-4052-4f91-a57e-433f2d1e484b", ("lever", "leverdemo", "ad208490-4052-4f91-a57e-433f2d1e484b")),
    ("https://jobs.eu.lever.co/acme/abc-123/apply", ("lever_eu", "acme", "abc-123")),
    ("https://jobs.ashbyhq.com/ashby/7458d4e9-da2e", ("ashby", "ashby", "7458d4e9-da2e")),
    ("https://apply.workable.com/huggingface/j/2F83B48969/", ("workable", "huggingface", "2F83B48969")),
    ("https://www.linkedin.com/jobs/view/1", None),
    ("https://apply.workable.com/huggingface/", None),
])
def test_parse_url(url, want):
    assert ats.parse_url(url) == want


@pytest.fixture(autouse=True)
def _clear():
    ats._ashby_cache.clear()


def mock(monkeypatch, table):
    monkeypatch.setattr(ats, "_get", lambda u: table.get(u))


def test_greenhouse(monkeypatch):
    mock(monkeypatch, {"https://boards-api.greenhouse.io/v1/boards/acme/jobs/1": {
        "title": "Graduate ML Engineer", "company_name": "Acme", "location": {"name": "London, UK"},
        "first_published": "2026-12-11T10:00:00-05:00", "updated_at": "2026-12-12T01:00:00-05:00",
        "content": "&lt;p&gt;Build &amp;amp; ship models&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;/ul&gt;"}})
    l = ats.enrich("https://boards.greenhouse.io/acme/jobs/1")
    assert (l.title, l.company, l.location, l.ats) == ("Graduate ML Engineer", "Acme", "London, UK", "greenhouse")
    assert l.posted_at == "2026-12-11T15:00:00+00:00"
    assert "Build & ship models" in l.description and "<" not in l.description


def test_lever_and_eu(monkeypatch):
    j = {"text": "Junior Data Scientist", "createdAt": 1796000000000, "descriptionPlain": "Intro",
         "categories": {"location": "London", "allLocations": ["London", "Remote UK"]},
         "lists": [{"text": "Requirements", "content": "<li>SQL</li>"}], "additionalPlain": "Bye"}
    mock(monkeypatch, {"https://api.lever.co/v0/postings/acme/u1": j, "https://api.eu.lever.co/v0/postings/acme/u2": j})
    l = ats.enrich("https://jobs.lever.co/acme/u1")
    assert l.location == "London; Remote UK" and "SQL" in l.description and l.posted_at.endswith("+00:00")
    assert ats.enrich("https://jobs.eu.lever.co/acme/u2").source == "lever"
    assert ats.enrich("https://jobs.lever.co/acme/missing") is None  # 404


def test_ashby_cached_per_org(monkeypatch):
    calls = []
    board = {"jobs": [{"id": "a1", "title": "AI Engineer", "location": "London", "secondaryLocations": [{"location": "Remote"}],
                       "publishedAt": "2026-12-11T09:00:00.000+00:00", "descriptionPlain": "Do AI"},
                      {"id": "a2", "title": "Other", "publishedAt": "2026-12-01T09:00:00+00:00", "descriptionHtml": "<p>x</p>"}]}
    monkeypatch.setattr(ats, "_get", lambda u: calls.append(u) or board)
    l = ats.enrich("https://jobs.ashbyhq.com/acme/a1")
    assert l.title == "AI Engineer" and l.location == "London; Remote" and l.posted_at == "2026-12-11T09:00:00+00:00"
    assert ats.enrich("https://jobs.ashbyhq.com/acme/a2").description == "x"
    assert ats.enrich("https://jobs.ashbyhq.com/acme/zzz") is None
    assert len(calls) == 1


def test_workable(monkeypatch):
    mock(monkeypatch, {"https://apply.workable.com/api/v1/accounts/acme/jobs/AB12": {
        "title": "NLP Intern", "state": "published", "remote": True, "location": {"city": "London", "country": "United Kingdom"},
        "published": "2026-12-11T00:00:00.000Z", "description": "<p>Hello</p>", "requirements": "<p>Python</p>"}})
    l = ats.enrich("https://apply.workable.com/acme/j/AB12/")
    assert l.location == "Remote - London, United Kingdom" and "Python" in l.description and l.ats == "workable"
    assert ats.enrich("https://apply.workable.com/acme/j/NOPE/") is None


def test_stale_dropped(monkeypatch):
    mock(monkeypatch, {"https://api.lever.co/v0/postings/acme/old": {"text": "x", "createdAt": 1000000000000}})
    old = ats.enrich("https://jobs.lever.co/acme/old")
    now = datetime.now(timezone.utc)
    assert not ats.is_fresh(old)
    old.posted_at = (now - timedelta(hours=47)).isoformat()
    assert ats.is_fresh(old)
    old.posted_at = (now - timedelta(hours=49)).isoformat()
    assert not ats.is_fresh(old)
    old.posted_at = None
    assert not ats.is_fresh(old)


def test_bad_date_and_bad_json_do_not_raise(monkeypatch):
    assert ats.iso("not-a-date") is None
    monkeypatch.setattr(ats, "_get", lambda url: ["unexpected", "list"])
    assert ats.enrich("https://boards.greenhouse.io/acme/jobs/1") is None
