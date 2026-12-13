"""Shared data contract for the applier. Every agent reads and writes these shapes."""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class Listing(BaseModel):
    """A job found by the search agent (owner: A)."""
    id: str                                  # stable hash of apply_url
    title: str
    company: str
    location: str = ""
    apply_url: str                           # most direct apply link (ATS or company site)
    source: str                              # tavily | greenhouse | lever | ashby | reed | adzuna | serpapi ...
    ats: Optional[str] = None                # greenhouse | lever | ashby | workable | workday | other
    posted_at: Optional[str] = None          # ISO time from the ATS/source, not crawl time
    description: str = ""                    # full JD text
    gate: Literal["pass", "review", "reject"] = "review"
    gate_reasons: list[str] = Field(default_factory=list)


class JDProfile(BaseModel):
    """Structured job description (owner: B)."""
    listing_id: str
    must_haves: list[str]
    nice_to_haves: list[str]
    seniority: str                           # intern | graduate | junior | associate | mid | senior
    years_required: Optional[float] = None
    sponsorship: Literal["offered", "not_offered", "unknown"] = "unknown"
    salary: Optional[str] = None
    work_mode: Optional[str] = None          # remote | hybrid | onsite
    low_confidence: bool = False             # JD stated no real requirements: score is indicative only
    context: list[str] = []                  # soft skills / degree class / generic traits: shown, never scored


class ResumeProfile(BaseModel):
    """A parsed resume variant (owner: B). PII stays local; never sent to an LLM."""
    resume_id: str                           # file stem, e.g. "ml_engineer_v2"
    file_path: str
    skills: list[str]
    experience: list[dict]                   # {title, company, start, end, bullets[]}
    projects: list[dict]
    education: list[dict]
    raw_text: str                            # SCRUBBED text (no name/contact); the original file stays on disk


class Evidence(BaseModel):
    requirement: str
    met: bool
    quote: str = ""                          # verbatim resume text; empty means not met


class MatchResult(BaseModel):
    """Judge output for one listing x resume (owner: B)."""
    listing_id: str
    resume_id: str
    score: Optional[int] = None              # 0-100, calibrated; 80 = apply threshold; None = judging failed (not a 0)
    evidence: list[Evidence]
    missing: list[str]
    suggestions: list[str]                   # honest rephrasing only, never invented experience
    chance: Literal["low", "medium", "high"]
    chance_reasons: list[str]
    judges_disagree: bool = False


class FormQuestion(BaseModel):
    """A question met by the applier during a dry run (owner: C)."""
    run_id: str
    page: int
    label: str
    type: Literal["text", "textarea", "select", "radio", "checkbox", "file", "date"]
    options: list[str] = Field(default_factory=list)
    required: bool = False
    category: Literal["identity", "rtw", "sponsorship", "notice", "salary", "why_company", "eeo", "custom"] = "custom"
    assumed_answer: str = ""
    source: Literal["profile", "memory", "llm", "default"] = "default"
    confidence: float = 0.0
    needs_review: bool = True


def answer_keys(items: list[dict]) -> list[str]:
    """Key each question for the answers dict: its label, or "label [p<page>#<n>]" when the label repeats.
    Used by the applier (submit) and the dashboard, so both sides agree."""
    total = {}
    for q in items:
        total[q["label"]] = total.get(q["label"], 0) + 1
    seen, keys = {}, []
    for q in items:
        seen[q["label"]] = seen.get(q["label"], 0) + 1
        keys.append(q["label"] if total[q["label"]] == 1 else f"{q['label']} [p{q['page']}#{seen[q['label']]}]")
    return keys
