"""User profile facts + question classification. Real details live in gitignored profile.json."""

import json
import re
from pathlib import Path

HERE = Path(__file__).parent

# Order matters: first match wins. Categories that always need human review live in ALWAYS_REVIEW.
_CATEGORY_RULES = [
    ("rtw", r"right to work|authori[sz]ed to work|legally (entitled|allowed|eligible)|eligible to work|permission to work|work in the (uk|united kingdom)"),
    ("sponsorship", r"sponsor|\bvisas?\b"),
    ("salary", r"salary|compensation|pay expectation|remuneration"),
    ("notice", r"notice period|start date|available to start|when can you start"),
    ("eeo", r"gender|\brace\b|ethnic|veteran|disabilit|sexual orientation|pronoun|religio|\bage\b|date of birth|hispanic"),
    ("why_company", r"\bwhy\b.*\b(us|company|role|join|work|apply|interested|this|our)\b|what (interests|attracts|excites|motivates)|motivat|cover letter"),
    ("identity", r"first name|last name|surname|family name|given name|full name|^name\b|e-?mail|phone|mobile|linkedin|github|website|portfolio|^(?:your |current )?city\b|(current|your|home) location|^location|address|postcode|country of|^country"),
]
ALWAYS_REVIEW = {"rtw", "sponsorship", "salary", "eeo"}


def load_profile() -> tuple[dict, bool]:
    """Return (profile, is_real). Falls back to the placeholder example."""
    real = HERE / "profile.json"
    path = real if real.exists() else HERE / "profile.example.json"
    return json.loads(path.read_text(encoding="utf-8")), real.exists()


def categorize(label: str) -> str:
    low = label.lower()
    for cat, pat in _CATEGORY_RULES:
        if re.search(pat, low):
            return cat
    return "custom"


def _identity_value(label: str, p: dict) -> str:
    low = label.lower()
    for pat, key in [(r"first|given", "first_name"), (r"last|surname|family", "last_name"),
                     (r"e-?mail", "email"), (r"phone|mobile", "phone"), (r"linkedin", "linkedin"),
                     (r"github", "github"), (r"website|portfolio|url", "website"),
                     (r"\bcity\b", "city"), (r"location|address|country|postcode", "location"),
                     (r"name", "full_name")]:
        if re.search(pat, low):
            return p.get(key, "")
    return ""


def _pick(options: list[str], pattern: str) -> str:
    return next((o for o in options if re.search(pattern, o, re.I)), "")


def profile_answer(category: str, label: str, qtype: str, options: list[str], p: dict) -> str:
    """Deterministic answer for a category, shaped to the field (option text for choice fields)."""
    choice = qtype in ("select", "radio")
    if category == "identity":
        return _identity_value(label, p)
    if category == "rtw":
        yes = p.get("authorised_to_work_uk", "Yes")
        return (_pick(options, rf"^{yes}\b") or yes) if choice else p.get("right_to_work", "")
    if category == "sponsorship":
        no = p.get("requires_sponsorship_now", "No")
        return (_pick(options, rf"^{no}\b") or no) if choice else p.get("right_to_work", "")
    if category == "notice":
        return p.get("notice_period", "")
    if category == "salary":
        return p.get("salary", "")
    if category == "eeo":
        pref = p.get("eeo", "Prefer not to say")
        return (_pick(options, r"prefer not|decline|do(n't| not) wish|not to (say|disclose)") or "") if choice else pref
    return ""
