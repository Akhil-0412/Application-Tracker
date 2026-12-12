"""Judge: score = 70*must_met/total + 30*nice_met/total. A requirement is met only with a verbatim resume quote."""

import json
import re

from ..models import Evidence, JDProfile, MatchResult, ResumeProfile
from .text import ask_json, quote_ok

SYSTEM = """JUDGE. You are a strict, honest recruiter checking a resume against numbered requirements.
For EACH requirement id return an item. met=true ONLY if the resume text itself shows it; then "quote" MUST be copied
verbatim (exact characters) from the resume, a short span. No quote or paraphrase => met=false. Do not give credit for related-but-different skills.
"core" = true if the requirement is a central technical skill of the role (not a degree, soft skill or location).
For unmet items: "gap" = "rephrase" if the resume has related EXISTING experience that could be worded to address it
(then give "suggestion" and "based_on", a verbatim resume quote that experience comes from), else "real"
(the candidate genuinely lacks it; leave suggestion empty). Never suggest adding skills or experience the resume lacks.
Return JSON: {"requirements": [{"id","met","quote","core","gap","suggestion","based_on"}]}"""

# Seniority cap needs a fit signal: user has 0-3 years.
MAX_YEARS = 3


def seniority_mismatch(jd: JDProfile) -> bool:
    if jd.seniority == "senior":
        return True
    if jd.years_required is not None and jd.years_required > MAX_YEARS:
        return True
    return jd.seniority == "mid" and jd.years_required is None


def _ratio(items: list[Evidence]) -> float:
    # shortcut: a JD with no requirements in a group gets neutral 0.5, not free marks.
    return sum(e.met for e in items) / len(items) if items else 0.5


def run_judge(jd: JDProfile, resume: ResumeProfile, exclude=()) -> tuple[dict, str]:
    reqs = [f"M{i+1}: {r}" for i, r in enumerate(jd.must_haves)] + [f"N{i+1}: {r}" for i, r in enumerate(jd.nice_to_haves)]
    user = "REQUIREMENTS:\n" + "\n".join(reqs) + "\n\nRESUME:\n" + resume.raw_text  # already scrubbed at parse time
    return ask_json([{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}], exclude=exclude)


def grade(jd: JDProfile, resume: ResumeProfile, out: dict) -> dict:
    """Turn one judge's raw JSON into verified evidence + capped score. Hallucinated quotes are dropped."""
    by_id = {}
    for x in out.get("requirements", []):
        if isinstance(x, dict):
            by_id.setdefault(str(x.get("id")).strip().upper(), x)  # first occurrence wins
    ev, core_missing, missing, suggestions = {"M": [], "N": []}, False, [], []
    for kind, items in (("M", jd.must_haves), ("N", jd.nice_to_haves)):
        for i, req in enumerate(items):
            x = by_id.get(f"{kind}{i+1}", {})
            quote = str(x.get("quote") or "")
            met = x.get("met") is True and quote_ok(quote, resume.raw_text)
            ev[kind].append(Evidence(requirement=req, met=met, quote=quote if met else ""))
            if met:
                continue
            missing.append(req)
            core_missing |= kind == "M" and (bool(x.get("core")) or not x)  # an unanswered must-have counts as core
            if x.get("gap") == "rephrase" and x.get("suggestion") and quote_ok(str(x.get("based_on") or ""), resume.raw_text):
                suggestions.append(f"{req}: {x['suggestion']} (from your resume: \"{x['based_on']}\")")
            else:
                suggestions.append(f"Real gap: '{req}' is not in this resume and cannot be rephrased away.")
    score = 70 * _ratio(ev["M"]) + 30 * _ratio(ev["N"])
    if core_missing:
        score = min(score, 75)
    if seniority_mismatch(jd):
        score = min(score, 60)
    return {"score": round(score), "evidence": ev["M"] + ev["N"], "missing": missing, "suggestions": suggestions}


def chance(jd: JDProfile, score: int, description: str = "") -> tuple[str, list[str]]:
    """Rules: seniority fit, years, sponsorship wording and score -> low/medium/high."""
    levels = ["low", "medium", "high"]
    lvl = 2 if score >= 80 else 1 if score >= 60 else 0
    why = [f"score {score}"]
    if seniority_mismatch(jd):
        lvl = 0
        why.append(f"seniority '{jd.seniority}' / {jd.years_required} yrs required vs 0-3 yrs experience")
    elif jd.seniority in ("intern", "graduate", "junior", "associate"):
        why.append(f"{jd.seniority}-level role matches target")
    if jd.years_required is not None and 2 < jd.years_required <= MAX_YEARS:
        lvl = min(lvl, 1)
        why.append(f"asks {jd.years_required:g} years, top of your range")
    if re.search(r"(permanent|indefinite|settled)\W+(?:right to work|residen\w+|status)|indefinite leave|british citizen|\bILR\b", description, re.I):
        lvl = 0
        why.append("requires permanent/settled right to work; Graduate Route visa ends Feb 2028")
    elif jd.sponsorship == "not_offered":
        why.append("no sponsorship, fine: Graduate Route visa gives right to work until Feb 2028")
    return levels[lvl], why


def judge(jd: JDProfile, resume: ResumeProfile, description: str = "") -> MatchResult:
    out1, p1 = run_judge(jd, resume)
    g = grade(jd, resume, out1)
    disagree = False
    if g["score"] >= 50:  # second opinion only matters when the first score is not already clearly low
        try:
            g2 = grade(jd, resume, run_judge(jd, resume, exclude=(p1,))[0])
            disagree = abs(g["score"] - g2["score"]) > 10
            if g2["score"] < g["score"]:
                g = g2
        except (RuntimeError, ValueError, AttributeError):
            pass  # no second provider available: keep single judge
    level, why = chance(jd, g["score"], description)
    if disagree:
        why.append("judges disagreed by >10 points; lower score used")
    return MatchResult(listing_id=jd.listing_id, resume_id=resume.resume_id, score=g["score"],
                       evidence=g["evidence"], missing=g["missing"], suggestions=g["suggestions"],
                       chance=level, chance_reasons=why, judges_disagree=disagree)
