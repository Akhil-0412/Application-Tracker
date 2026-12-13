import pytest

from src.applier.models import Listing
from src.applier.search.gate import gate


def L(desc="", title="Graduate ML Engineer", loc="London, UK"):
    return Listing(id="x", title=title, company="c", location=loc, apply_url="https://x", source="s", description=desc)


@pytest.mark.parametrize("desc", [
    "Unfortunately we are unable to offer visa sponsorship.",
    "We do not sponsor visas for this role.",
    "Sponsorship is not available.",
    "Candidates must have the right to work; we cannot sponsor.",
    "No sponsorship is offered.",
    "Open to British citizens only.",
    "UK nationals only due to contract.",
    "Must hold SC clearance.",
    "Active security clearance required.",
    "Minimum 3 years of experience in ML.",
    "5+ years of Python experience.",
    "You have at least 4 years in data science.",
    "3-5 years of commercial experience.",
    "5+ years of experience required.",
    "Minimum of 3 years' experience in ML.",
    "3-5 years of experience.",
])
def test_reject(desc):
    assert gate(L(desc))[0] == "reject", desc


@pytest.mark.parametrize("desc", [
    "We will sponsor visas for the right candidate.",
    "Visa sponsorship available.",
    "No sponsorship required - you must already have the right to work.",
    "Candidates who do not require sponsorship are welcome.",
    "0-3 years of experience, graduates welcome.",
    "1-2 years experience with PyTorch.",
    "Join a team of 30+ engineers; our 5 offices ...",
    "We have 20+ years in fintech.",
    "20+ years in fintech, trusted by thousands.",
])
def test_false_positive_guards(desc):
    assert gate(L(desc)) == ("pass", [])


@pytest.mark.parametrize("title", ["Senior ML Engineer", "Sr. Data Scientist", "Lead AI Engineer", "Principal Scientist",
                                   "Head of Data", "Staff Engineer", "ML Architect", "Engineering Manager"])
def test_senior_titles(title):
    assert gate(L(title=title))[0] == "reject"


def test_title_not_overmatched():
    assert gate(L(title="Graduate Leader Programme AI"))[0] == "pass"


def test_review_rtw():
    g, r = gate(L("You must have the right to work in the UK now and in the future."))
    assert g == "review" and r


@pytest.mark.parametrize("loc,desc,want", [
    ("London, UK", "", "pass"),
    ("Manchester", "", "pass"),
    ("Remote - UK", "", "pass"),
    ("Remote", "Our team is based across the United Kingdom.", "pass"),
    ("Remote", "Hiring anywhere in the world.", "review"),
    ("", "", "review"),
    ("Remote - US", "", "reject"),
    ("Remote - Europe", "", "reject"),
    ("San Francisco, CA", "", "reject"),
    ("Remote", "Remote US only, Americas timezone. United States", "reject"),
])
def test_location(loc, desc, want):
    assert gate(L(desc, loc=loc))[0] == want, (loc, desc)


def test_non_ml_title_rejected():
    from src.applier.models import Listing
    from src.applier.search.gate import gate
    g, r = gate(Listing(id="x", title="Accountant (6 Month Fixed Term Contract)", company="c", location="London, UK",
                        apply_url="https://jobs.lever.co/c/1", source="tavily", description="Join us in London."))
    assert g == "reject" and "not an AI/ML/data role" in r


@pytest.mark.parametrize("title", [
    "Research Engineer, Machine Learning", "Applied Scientist Intern", "Computer Vision Engineer", "NLP Engineer",
    "MLOps Engineer", "Software Engineer, ML", "Artificial Intelligence Engineer", "Machine-Learning Engineer"])
def test_role_title_kept(title):
    assert gate(L("", title=title))[0] == "pass", title


@pytest.mark.parametrize("desc,loc,want", [
    ("Visa sponsorship is not required to apply.", "London, UK", "pass"),
    ("Don't hesitate to apply, we sponsor visas.", "London, UK", "pass"),
    ("Active Security Clearance required.", "London, UK", "reject"),
    ("Join us to build things, we love data.", "Remote", "review"),  # "us"/", we" are not foreign markers
    ("Role based in the field.", "Cambridge, MA", "reject"),
    ("", "Hybrid London", "pass"),
    ("", "Remote - UK", "pass"),
])
def test_gate_false_positives(desc, loc, want):
    assert gate(L(desc, loc=loc))[0] == want, (desc, loc)
