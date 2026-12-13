"""Regression tests for the parsing/correlation bugs seen in errors.md.

Fixtures are reconstructed from the subjects in errors.md; nothing here
touches Gmail, Sheets, Turso or an LLM.
"""

from datetime import datetime

import pytest

from src.phrase_classifier import PhraseClassifier
from src.db_client import DBClient
from src.thread_store import ThreadStore
from src.correlation_engine import CorrelationEngine
from src.status_tracker import StatusTracker
from src.ai_classifier import ClassificationResult


# (from, subject, body, expected company, expected role)
CASES = [
    ("no-reply@myworkday.com", "Thank you for your application | Lendable",
     "Hi Akhileshwar, Thank you for applying for the Data Analyst (Operations Analytics) role. "
     "We will be in touch about what happens next.",
     "Lendable", "Data Analyst (Operations Analytics)"),
    ("notifications@ashbyhq.com", "Thank you for applying to Captur",
     "Thank you for applying for the ML Intern role. If you have any questions, just reply to this email.",
     "Captur", "ML Intern"),
    ("no-reply@greenhouse.io", "Thank you for your application to Flatiron Health!",
     "Your application for the Operations Analyst opportunity has been received. "
     "We will get back to you within two weeks.",
     "Flatiron Health", "Operations Analyst"),
    ("no-reply@hire.lever.co", "An update on your bet365 application",
     "Thanks for your interest in the Software Developer role at bet365 and for the time you invested. "
     "Unfortunately we will not be progressing.",
     "bet365", "Software Developer"),
    ("no-reply@myworkday.com", "Visa - Application Update",
     "Thank you for your interest in the Graduate Software Engineer position. "
     "Unfortunately we have decided not to proceed.",
     "Visa", "Graduate Software Engineer"),
    ("no-reply@successfactors.eu",
     "Thank you for your application SOCOTEC UK & Ireland, AI Analyst Summer Internship",
     "Dear Akhileshwar, Thank you for applying. Your application has been successfully submitted.",
     "SOCOTEC UK & Ireland", "AI Analyst Summer Internship"),
    ("no-reply@ashbyhq.com", "We have received your application!",
     "Hi Akhileshwar, thanks for applying to the Junior Automation Developer role at 4Cassociates. "
     "We will be in touch shortly.",
     "4Cassociates", "Junior Automation Developer"),
    ("no-reply@greenhouse.io", "Your application for QA Analyst at Diligent Corporation",
     "Thank you for your application.",
     "Diligent Corporation", "QA Analyst"),
    ("no-reply@workable.com", "Thank you for your job application!",
     "Thank you for applying for the Software Engineer role at Kraken. "
     "We have received your application and will review it shortly.",
     "Kraken", "Software Engineer"),
    ("no-reply@ashbyhq.com", "Application Confirmation",
     "Thank you for applying for the AI Engineer role at Resolutiion. "
     "If there are any updates we will let you know.",
     "Resolutiion", "AI Engineer"),
]


@pytest.mark.parametrize("sender,subject,body,company,role", CASES, ids=[c[4] for c in CASES])
def test_phrase_classifier_extracts_clean_company_and_role(sender, subject, body, company, role):
    result = PhraseClassifier().classify({"from": sender, "subject": subject, "body": body})
    assert (result.company, result.role) == (company, role)


# ─── Row/thread alignment through the tracker ────────────────────────────────

@pytest.fixture
def tracker(tmp_path):
    db = DBClient(db_path=tmp_path / "t.db")
    store = ThreadStore(db)
    engine = CorrelationEngine(db_client=db, thread_store=store, ai_classifier=None)
    return StatusTracker(db_client=db, correlation_engine=engine, thread_store=store), db


def _process(tracker, company, role, status, subject, body, thread_id, reason,
             sender="no-reply@greenhouse.io"):
    email = {
        "thread_id": thread_id, "subject": subject, "body": body,
        "from": sender, "sender_email": sender, "sender_domain": "Greenhouse",
        "date": datetime(2026, 6, 25, 12, 0),
    }
    result = ClassificationResult(company=company, role=role, status=status,
                                  confidence=0.8, reasoning="", source="phrases")
    return tracker.process_classification(
        result=result, email_date=email["date"], email_subject=subject,
        detection_reason=reason, email=email,
    )


def _row(db, company):
    return next(a for a in db.get_all_applications() if a["company"] == company)


def test_vague_newsletter_does_not_hijack_row_via_substring(tracker):
    """'rac' inside 'tracking'/'contract' must not correlate to the RAC row."""
    tracker, db = tracker
    _process(tracker, "RAC", "Pricing Analyst", "Applied",
             "RAC - Your application for Pricing Analyst", "Thanks for applying.",
             "thread-rac", "Score=1, matched: thank you for your application")

    _process(tracker, "Unknown Company", "Unknown Position", "Applied",
             "Your June Dream Job is waiting",
             "Start tracking new contract roles that match your profile.",
             "thread-newsletter", "Score=1, matched: application received")

    rac = _row(db, "RAC")
    assert rac["email_subject"] == "RAC - Your application for Pricing Analyst"
    assert rac["thread_id"] == "thread-rac"


def test_updated_row_keeps_subject_thread_and_reason_from_same_email(tracker):
    tracker, db = tracker
    _process(tracker, "Visa", "Graduate Software Engineer", "Applied",
             "Thanks for applying to Visa", "...", "thread-1",
             "Score=1, matched: thank you for applying")
    _process(tracker, "Visa", "Graduate Software Engineer", "Rejected",
             "Visa - Application Update", "...", "thread-2",
             "Score=2, matched: unfortunately, decided not to proceed")

    visa = _row(db, "Visa")
    assert (visa["email_subject"], visa["thread_id"], visa["detection_reason"]) == (
        "Visa - Application Update", "thread-2",
        "Score=2, matched: unfortunately, decided not to proceed",
    )


def test_follow_up_in_same_thread_correlates_to_row_created_this_run(tracker):
    tracker, db = tracker
    # An earlier vague email makes ThreadStore load its cache from the DB.
    _process(tracker, "Unknown Company", "Unknown Position", "Applied",
             "Hello", "Nothing useful here.", "thread-x", "Score=1")

    _process(tracker, "Lendable", "Data Analyst", "Applied",
             "Thank you for your application | Lendable", "Thanks for applying.",
             "thread-lendable", "Score=1, matched: thanks for applying")
    _process(tracker, "Unknown Company", "Unknown Position", "Rejected",
             "Re: your application", "Unfortunately we will not be progressing.",
             "thread-lendable", "Score=1, matched: unfortunately")

    assert _row(db, "Lendable")["status"] == "Rejected"


# ─── LLM output post-processing (no API call: _build_result is pure) ─────────

@pytest.mark.parametrize("llm_company", ["this email", "bet365 and", "us within", "Us", "about what"])
def test_ai_result_rejects_prose_company_and_falls_back_to_subject(llm_company):
    from src.ai_classifier import AIClassifier
    email = {
        "from": "no-reply@hire.lever.co", "sender_domain": "Lever",
        "subject": "An update on your bet365 application",
        "body": "Thanks for your interest in the Software Developer role at bet365 and for the time you invested.",
    }
    result = AIClassifier()._build_result(
        {"company": llm_company, "role": "", "status": "Rejected"}, email, "test-model")
    assert (result.company, result.role) == ("bet365", "Software Developer")


# ─── Review-fix regressions ──────────────────────────────────────────────────

def test_empty_detection_reason_does_not_wipe_stored_reason(tracker):
    tracker, db = tracker
    _process(tracker, "Visa", "Graduate Software Engineer", "Applied",
             "Thanks for applying to Visa", "...", "thread-1", "Score=1, matched: thanks")
    _process(tracker, "Visa", "Graduate Software Engineer", "Rejected",
             "Visa - Application Update", "...", "thread-2", "")
    assert _row(db, "Visa")["detection_reason"] == "Score=1, matched: thanks"


def _scan(company, email):
    engine = CorrelationEngine(db_client=None, thread_store=None, ai_classifier=None)
    return engine._match_by_fuzzy_company_scan(
        {"subject": "", "body": "", "from": "", **email},
        [{"id": 1, "company": company, "role": "R"}])


def test_short_generic_company_does_not_match_body_text():
    assert _scan("Us", {"body": "Please contact us for details."}) is None
    assert _scan("Rac", {"body": "Please contact us for details."}) is None


def test_short_company_still_matches_in_subject():
    assert _scan("RAC", {"subject": "RAC - Your application"}) is not None


def test_company_with_trailing_punctuation_matches():
    assert _scan("Acme Inc.", {"body": "Thanks for applying to Acme Inc. today"}) is not None
    assert _scan("C++", {"subject": "Your C++ application"}) is not None


def test_garbage_company_whitespace_and_trailing_words():
    from src.ai_classifier import AIClassifier
    c = AIClassifier()
    assert c._is_garbage_company("   ") is True
    assert c._is_garbage_company("bet365 and") is True
    assert c._is_garbage_company("Hire Us") is False
    assert c._is_garbage_company("Ocado Team") is False


def test_camelcase_role_words_are_kept():
    pc = PhraseClassifier()
    assert pc._trim_role("Senior iOS Developer") == "Senior iOS Developer"
    assert pc._extract_role("", "Thanks for applying for the Senior iOS Developer role.") == "Senior iOS Developer"


def test_ai_role_fallback_reuses_single_phrase_classifier():
    from src.ai_classifier import AIClassifier
    c = AIClassifier()
    first = c._phrases
    assert c._extract_role_from_body("Thank you for applying for the ML Intern role.", "") == "ML Intern"
    assert c._phrases is first


# ─── Offer detection (LEC AI offer was never marked Offer) ───────────────────

LEC_OFFER = {
    "from": "LEC AI <talent@lecai.ai>", "sender_email": "talent@lecai.ai",
    "subject": "Your offer, AI Engineering Intern at LEC AI",
    "snippet": "", "thread_id": "thread-lec-offer",
    "body": "Hi Akhileshwar, Great news. We would like to offer you the AI Engineering Intern "
            "role at LEC AI. The team really enjoyed meeting you. To get your contract ready, "
            "could you send us your full legal name and earliest start date? Welcome aboard.",
}


def test_phrase_classifier_detects_offer_email():
    assert PhraseClassifier().classify(LEC_OFFER).status == "Offer"


def test_rejection_with_offer_wording_stays_rejected():
    email = {**LEC_OFFER, "subject": "Update", "body": "Unfortunately we are unable to offer you the role."}
    assert PhraseClassifier().classify(email).status == "Rejected"


def test_offer_upgrades_existing_interview_row(tracker):
    tracker, db = tracker
    _process(tracker, "LEC AI", "AI Engineering Intern", "Interview",
             "Congratulations, you completed the interview process", "...", "thread-lec-int",
             "Score=1, matched: congratulations", sender="talent@lecai.ai")
    _process(tracker, "LEC AI", "AI Engineering Intern", "Offer",
             LEC_OFFER["subject"], LEC_OFFER["body"], "thread-lec-offer",
             "Score=1, matched: would like to offer you", sender="talent@lecai.ai")
    assert _row(db, "LEC AI")["status"] == "Offer"


def test_junk_filter_keeps_offer_without_congratulations():
    from src.gmail_client import GmailClient
    keep, _ = GmailClient._check_email(None, "talent@lecai.ai", "Your offer, AI Engineering Intern at LEC AI",
                                       "We would like to offer you the role.", "t-1")
    assert keep
