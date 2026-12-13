"""JD parser: regex pre-pass (years, salary, sponsorship) + one LLM call into JDProfile."""

import hashlib
import json
import re

from ..models import JDProfile
from .text import ask_json

SYSTEM = """JD_PARSE. Split a job description into requirements. Return JSON:
{"must_haves": [str], "nice_to_haves": [str], "seniority": "intern|graduate|junior|associate|mid|senior",
"years_required": number|null, "sponsorship": "offered|not_offered|unknown", "salary": str|null,
"work_mode": "remote|hybrid|onsite"|null, "context": [str]}
must_haves = explicitly required (essential, must, required). nice_to_haves = desirable/bonus/preferred.
Each item is one short atomic skill or qualification, max 12 words. Do not invent requirements. Put soft skills (communication, teamwork, attention to detail), degree class (2:1, first) and generic traits (passion, curiosity, motivation) in "context", NOT in must_haves or nice_to_haves: a resume cannot evidence them by quote. Hints from regex are given.
If the text has no explicit requirements section, list as must_haves the skills, degree or interests the role clearly asks for or targets (e.g. "ideally you will have ...", the focus areas); never return an empty must_haves.
seniority: "mid" ONLY if the text asks for mid-level or years of experience; a role with no stated experience requirement, or that welcomes people just starting out, is "junior" (or "graduate"/"intern" when stated)."""
JD_VERSION = 3  # bump to re-parse cached profiles after a parser fix

# "N years" counts only when tied to an experience requirement; lower bound of ranges ("3-5 years" -> 3).
YEARS = re.compile(r"(\d+(?:\.\d+)?)\s*\+?\s*(?:(?:to|-|–)\s*\d+\s*)?years?(?:['’]s?)?(?!\w)", re.I)
YEARS_EXP = re.compile(r"\s*(?:of\s+)?(?:[\w-]+\s+){0,4}?(?:experience|exp)\b", re.I)
YEARS_MIN = re.compile(r"(?:minimum|min\.?|at least)\s+(?:of\s+)?$", re.I)
YEARS_BOILER = re.compile(r"(?:for|nearly|almost|around|some)\s+$", re.I)  # "for over 20 years ..." is about the company
COMPANY_SENT = re.compile(r"\b(we|our|we've|we're|founded|established|since)\b", re.I)
YOU_SENT = re.compile(r"\b(you|candidate|looking for|seeking|require[sd]?|must|essential|need|expect|want)\b", re.I)


def years_required(text: str) -> float | None:
    found = []
    for sent in re.split(r"(?<!\d)\.|\.(?!\d)|[\n;!?]", text):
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


MID_WORDS = re.compile(r"mid[- ](?:level|senior)|intermediate|\bmid\b", re.I)


# Backstop for the parser prompt: soft/generic items and degree class can't be evidenced by a verbatim quote.
SOFT = re.compile(r"communicat|team ?work|team player|attention to detail|passion|enthusias|self[- ]motivat|curious|curiosity|proactive"
                  r"|interpersonal|work independently|fast[- ]paced|growth mindset|problem[- ]solving"
                  r"|(?:degree|honours|class)\W.{0,30}(?:\b2[:.][12]\b|first[- ]class|upper[- ]second|\b1st\b)"
                  r"|(?:\b2[:.][12]\b|first[- ]class|upper[- ]second|\b1st\b).{0,30}(?:degree|honours|class)", re.I)


def split_soft(items: list[str]) -> tuple[list[str], list[str]]:
    return [x for x in items if not SOFT.search(x)], [x for x in items if SOFT.search(x)]


def _as_list(x):
    return x if isinstance(x, list) else []


def _ask(text: str, hints: dict, extra: str = "") -> dict:
    parsed, _ = ask_json([{"role": "system", "content": SYSTEM},
                          {"role": "user", "content": f"Regex hints: {json.dumps(hints)}\n{extra}\nJOB DESCRIPTION:\n{text}"}],
                         tier="fast")  # extraction, not judgement: the fast tier is enough
    return parsed


def parse_jd(listing_id: str, text: str, conn) -> JDProfile:
    digest = hashlib.sha256(text.encode()).hexdigest()
    row = conn.execute("SELECT data FROM jd_profiles WHERE listing_id=?", (listing_id,)).fetchone()
    if row:
        cached = json.loads(row[0])
        if cached.get("sha256") == digest and cached.get("v") == JD_VERSION:
            return JDProfile(**{k: v for k, v in cached.items() if k in JDProfile.model_fields})
    hints = regex_pass(text)
    parsed = _ask(text, hints)
    if not any(str(x).strip() for x in _as_list(parsed.get("must_haves"))):  # glitch: JD without a requirements section
        parsed = _ask(text, hints, "Your previous answer had no must_haves. Infer them from what the role targets; at least one.") or parsed
    sen = str(parsed.get("seniority", "junior")).lower()
    sen = "graduate" if re.search(r"entry|trainee|apprentic|placement", sen) else sen
    yrs = hints["years_required"] if hints["years_required"] is not None else parsed.get("years_required")
    musts = [str(x) for x in _as_list(parsed.get("must_haves")) if str(x).strip()]
    nices = [str(x) for x in _as_list(parsed.get("nice_to_haves")) if str(x).strip()]
    musts, soft_m = split_soft(musts)
    nices, soft_n = split_soft(nices)
    context = soft_m + soft_n + [str(x) for x in _as_list(parsed.get("context")) if str(x).strip()]
    low = not musts
    if low:  # JD truly states no requirements: promote the stated interests, flag it, never score it 0
        musts, nices = nices[:3] or ["Relevant background for the role described"], nices[3:]
    if sen == "mid" and yrs is None and not MID_WORDS.search(text):
        sen = "junior"  # "mid" without a years requirement or mid-level wording is a guess, not evidence
    jd = JDProfile(
        listing_id=listing_id, low_confidence=low,
        must_haves=musts, context=context,
        nice_to_haves=nices,
        seniority=sen if sen in SENIORITY else "junior",
        years_required=float(yrs) if isinstance(yrs, (int, float)) else None,
        sponsorship=hints["sponsorship"] if hints["sponsorship"] != "unknown" else (
            parsed.get("sponsorship") if parsed.get("sponsorship") in ("offered", "not_offered") else "unknown"),
        salary=hints["salary"] or parsed.get("salary"), work_mode=parsed.get("work_mode"))
    conn.execute("INSERT OR REPLACE INTO jd_profiles VALUES (?,?)",
                 (listing_id, json.dumps({**jd.model_dump(), "sha256": digest, "v": JD_VERSION})))
    conn.commit()
    return jd
