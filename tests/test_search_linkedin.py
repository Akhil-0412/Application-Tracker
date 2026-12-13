from datetime import datetime, timedelta, timezone

from src.applier.models import Listing
from src.applier.search import boards, linkedin
from src.applier.search.gate import gate

MD = """[Graduate ML Engineer](https://uk.linkedin.com/jobs/view/graduate-machine-learning-engineer-at-acme-ai-4012345?position=1&trk=x)
[Senior Data Scientist](https://uk.linkedin.com/jobs/view/senior-data-scientist-at-bigco-4012346?trk=y)
[Barista](https://uk.linkedin.com/jobs/view/barista-at-cafe-4012347)
[dup](https://uk.linkedin.com/jobs/view/graduate-machine-learning-engineer-at-acme-ai-4012345)"""


def test_parse():
    r = linkedin.parse(MD)
    assert r["https://uk.linkedin.com/jobs/view/graduate-machine-learning-engineer-at-acme-ai-4012345"] == {
        "title": "Graduate Machine Learning Engineer", "company": "Acme Ai"}
    assert len(r) == 3


def test_search_filters_titles_and_known(monkeypatch):
    monkeypatch.setattr(linkedin.d, "remaining", lambda: 30)
    monkeypatch.setattr(linkedin.d, "record", lambda c: None)
    monkeypatch.setattr(linkedin.d, "post", lambda p, pl: {"results": [{"raw_content": MD}]})
    found, credits = linkedin.search(set())
    assert list(found) == ["https://uk.linkedin.com/jobs/view/graduate-machine-learning-engineer-at-acme-ai-4012345"]
    assert credits == 4  # 2 searches x 2 credits
    assert linkedin.search({boards.make_id(u) for u in found})[0] == {}


def test_search_urls_past_24h():
    assert all("f_TPR=r86400" in u for u in linkedin.search_urls())


def test_is_closed():
    for t in ["Job is OOO ... it's not here", "Expired\nApplications closed: 13/10/2026", "This position has been filled",
              "No longer accepting applications", "Page not found"]:
        assert boards.is_closed(t), t
    assert not boards.is_closed("Graduate ML Engineer. Apply now. We are hiring.")


def test_old_ats_posting_gated_review():
    from src.applier.search import ats
    old = Listing(id="x", title="Graduate AI Engineer", company="c", location="London, UK", apply_url="u", ats="lever", source="lever",
                  posted_at=(datetime.now(timezone.utc) - timedelta(hours=40)).isoformat(), description="Python")
    assert gate(old)[0] == "pass" and not ats.is_fresh(old, 24) and ats.is_fresh(old, 168)
