from datetime import date

from src.applier.models import Listing
from src.applier.search import boards, discover


def _L(title, company, url, ats=None):
    return Listing(id="x", title=title, company=company, apply_url=url, source="s", ats=ats)


def test_board_queries_batches_deterministic():
    q = boards.build_board_queries(date(2026, 12, 13))
    assert q == boards.build_board_queries(date(2026, 12, 13)) and len(q) <= 12
    assert {tuple(b) for _, b in q} == {tuple(b) for b in boards.BOARD_BATCHES}
    assert all(any(q_.startswith(t) for t in discover.TITLES) for q_, _ in q)
    assert sum(len(b) for b in boards.BOARD_BATCHES) == 15


def test_extract_batches_and_credits(tmp_path, monkeypatch):
    monkeypatch.setattr(discover, "USAGE_FILE", tmp_path / "u.json")
    calls = []

    def post(path, payload):
        calls.append((path, len(payload["urls"])))
        return {"results": [{"url": u, "raw_content": "x"} for u in payload["urls"]]}

    monkeypatch.setattr(discover, "post", post)
    out, credits = boards.extract([f"https://reed.co.uk/{i}" for i in range(45)])
    assert [n for _, n in calls] == [20, 20, 5] and len(out) == 45
    assert credits == 4 + 4 + 1 == discover.used_today()
    discover.record(30)  # budget gone: nothing is sent
    assert boards.extract(["https://reed.co.uk/z"]) == ({}, 0)


def test_search_boards_stops_at_budget_and_filters_titles(tmp_path, monkeypatch):
    monkeypatch.setattr(discover, "USAGE_FILE", tmp_path / "u.json")
    discover.record(27)
    sent = []
    monkeypatch.setattr(discover, "post", lambda p, pl: sent.append(pl) or {"results": [
        {"url": "https://reed.co.uk/1", "title": "Junior Data Scientist - Acme"},
        {"url": "https://reed.co.uk/2", "title": "Senior Data Scientist - Acme"}]})
    found, credits = boards.search_boards()
    assert credits == 3 == len(sent) and list(found) == ["https://reed.co.uk/1"]
    assert sent[0]["include_domains"] in boards.BOARD_BATCHES


def test_resolve_apply_link():
    page = "See [Apply on company site](https://boards.greenhouse.io/acme/jobs/123). Also https://reed.co.uk/jobs/9"
    assert boards.resolve_apply_link(page) == "https://boards.greenhouse.io/acme/jobs/123"
    assert boards.resolve_apply_link("Apply at https://acme.com/careers/5 or reed.co.uk") is None
    l = boards.board_listing("https://www.reed.co.uk/jobs/9", "Junior Data Scientist - Acme - London", "jd")
    assert (l.title, l.company, l.ats) == ("Junior Data Scientist", "Acme", "other")


def test_dedupe_prefers_ats():
    board = _L("Junior Data Scientist", "Acme Ltd", "https://reed.co.uk/1", "other")
    ats_l = _L("Junior Data Scientist", "ACME Ltd", "https://jobs.lever.co/acme/1", "lever")
    assert boards.dedupe([board, ats_l]) == [ats_l]
    assert boards.dedupe([ats_l, board]) == [ats_l]
    assert len(boards.dedupe([board, _L("Other Role", "Acme Ltd", "https://reed.co.uk/1", "other")])) == 1  # same url


def test_is_posting_drops_search_and_category_pages():
    lists = [
        ("https://uk.indeed.com/q-data-science-intern-l-renfrew-jobs.html", "Data Science Intern Job in Renfrew (with Salaries)"),
        ("https://www.totaljobs.com/jobs/ai-engineer/in-manchester", "Ai Engineer Jobs in Manchester"),
        ("https://www.linkedin.com/jobs/handshake-ai-fellowship-jobs-worldwide?f_C=1", "Handshake Ai Fellowship Jobs"),
        ("https://www.reed.co.uk/jobs/data-scientist-jobs-in-london", "Data Scientist"),
        ("https://www.glassdoor.co.uk/Job/london-ml-jobs-SRCH_IL.0,6.htm", "ML engineer"),
    ]
    posts = [
        ("https://www.glassdoor.co.uk/job-listing/ml-for-pdes-intern-zenithon-ai-JV_IC2671300.htm?jl=1", "Zenithon AI hiring ML for PDEs Intern Job in London"),
        ("https://www.reed.co.uk/jobs/graduate-data-scientist/51234567", "Graduate Data Scientist"),
        ("https://uk.indeed.com/viewjob?jk=abc123", "Junior ML Engineer - Acme"),
        ("https://www.totaljobs.com/job/ai-engineer/acme-job12345", "AI Engineer"),
    ]
    assert not any(boards.is_posting(u, t) for u, t in lists)
    assert all(boards.is_posting(u, t) for u, t in posts)
