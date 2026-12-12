"""JD parser: regex pre-pass (years, salary, sponsorship) + one LLM call into JDProfile."""

import hashlib
import json
import re

from ..models import JDProfile
from .text import ask_json

SYSTEM = """JD_PARSE. Split a job description into requirements. Return JSON:
{"must_haves": [str], "nice_to_haves": [str], "seniority": "intern|graduate|junior|associate|mid|senior",
"years_required": number|null, "sponsorship": "offered|not_offered|unknown", "salary": str|null,
"work_mode": "remote|hybrid|onsite"|null}
must_haves = explicitly required (essential, must, required). nice_to_haves = desirable/bonus/preferred.
Each item is one short atomic skill or qualification, max 12 words. Do not invent requirements. Hints from regex are given."""

# "N years" counts only when tied to an experience requirement; lower bound of ranges ("3-5 years" -> 3).
YEARS = re.compile(r"(\d+(?:\.\d+)?)\s*\+?\s*(?:(?:to|-|–)\s*\d+\s*)?years?(?:['’]s?)?(?!\w)", re.I)
YEARS_EXP = re.compile(r"\s*(?:of\s+)?(?:(?:relevant|commercial|professional|industry|hands-on|practical|proven|working|prior)\s+){0,3}(?:experience|exp)\b", re.I)
YEARS_MIN = re.compile(r"(?:minimum|min\.?|at least)\s+(?:of\s+)?$", re.I)
YEARS_BOILER = re.compile(r"(?:over|more than|nearly|almost|for|around|some)\s+$", re.I)  # "for over 20 years ..." is about the company
COMPANY_SENT = re.compile(r"\b(we|our|we've|we're|founded|established|since)\b", re.I)
YOU_SENT = re.compile(r"\b(you|candidate|looking for|seeking|require[sd]?|must|essential)\b", re.I)


def years_required(text: str) -> float | None:
    found = []
    for sent in re.split(r"[.\n;!?]+", text):
        for m in YEARS.finditer(sent):
            before = sent[:m.start()]
            if YEARS_BOILER.search(before):
                continue
            minimum = YEARS_MIN.search(before)
            if not (minimum or YEARS_EXP.match(sent, m.end())):
                continue
            if COMPANY_SENT.search(sent) and not YOU_SENT.search(sent) and not minimum:
                continue  # "we have 20 years of experience in fintech"
            found.append(float(m.group(1)))
    return min(found) if found else None


SALARY = re.compile(r"£\s?\d[\d,]*(?:\.\d+)?\s?[kK]?(?:\s?(?:-|–|to)\s?£?\s?\d[\d,]*\s?[kK]?)?", re.I)
NO_SPONSOR = re.compile(r"(no|not|unable to|cannot|can't|won't|do not|does not|don't)\W+(?:\w+\W+){0,3}?(sponsor|visa)|without (?:the need for )?(?:visa )?sponsorship|sponsorship\W+(?:\w+\W+){0,3}?(?:not|un)\w*", re.I)
SPONSOR = re.compile(r"(visa sponsorship (?:is )?(?:available|provided|offered)|we (?:can|will|do) sponsor|sponsorship (?:is )?(?:available|offered|provided))", re.I)
SENIORITY = {"intern", "graduate", "junior", "associate", "mid", "senior"}


def regex_pass(text: str) -> dict:
    sal = SALARY.search(text)
    spons = "unknown"
    if SPONSOR.search(text) and not re.search(r"(no|not|unable)\W+(?:\w+\W+){0,3}?sponsor", text, re.I):
        spons = "offered"
    elif NO_SPONSOR.search(text):
        spons = "not_offered"
    return {"years_required": years_required(text),
            "salary": sal.group(0).strip() if sal else None, "sponsorship": spons}


def parse_jd(listing_id: str, text: str, conn) -> JDProfile:
    digest = hashlib.sha256(text.encode()).hexdigest()
    row = conn.execute("SELECT data FROM jd_profiles WHERE listing_id=?", (listing_id,)).fetchone()
    if row and json.loads(row[0]).get("sha256") == digest:
        return JDProfile(**json.loads(row[0]))
    hints = regex_pass(text)
    parsed, _ = ask_json([{"role": "system", "content": SYSTEM},
                          {"role": "user", "content": f"Regex hints: {json.dumps(hints)}\n\nJOB DESCRIPTION:\n{text}"}])
    sen = str(parsed.get("seniority", "junior")).lower()
    sen = "graduate" if re.search(r"entry|trainee|apprentic|placement", sen) else sen
    yrs = hints["years_required"] if hints["years_required"] is not None else parsed.get("years_required")
    jd = JDProfile(
        listing_id=listing_id,
        must_haves=[str(x) for x in parsed.get("must_haves", [])],
        nice_to_haves=[str(x) for x in parsed.get("nice_to_haves", [])],
        seniority=sen if sen in SENIORITY else "junior",
        years_required=float(yrs) if isinstance(yrs, (int, float)) else None,
        sponsorship=hints["sponsorship"] if hints["sponsorship"] != "unknown" else (
            parsed.get("sponsorship") if parsed.get("sponsorship") in ("offered", "not_offered") else "unknown"),
        salary=hints["salary"] or parsed.get("salary"), work_mode=parsed.get("work_mode"))
    conn.execute("INSERT OR REPLACE INTO jd_profiles VALUES (?,?)",
                 (listing_id, json.dumps({**jd.model_dump(), "sha256": digest})))
    conn.commit()
    return jd
