"""Judge: score = 70*must_met/total + 30*nice_met/total. A requirement is met only with a verbatim resume quote.
Two judges: scores are averaged (not min); a judge scoring 0 while the other does not is a glitch and ignored."""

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


def answers(out: dict) -> dict:
    """Map "M1"/"N2" -> item, tolerating "m1", "M 1", "M1:", "M01" (first occurrence wins)."""
    items = out.get("requirements") or out.get("results") or []
    by_id = {}
    for x in items if isinstance(items, list) else []:
        m = re.match(r"\s*([MN])\W*0*(\d+)", str(x.get("id")), re.I) if isinstance(x, dict) else None
        if m:
            by_id.setdefault(f"{m[1].upper()}{m[2]}", x)
    return by_id


def complete(jd: JDProfile, out: dict) -> bool:
    """A judge answer that covers under 80% of the requirements is malformed, not a verdict (it would score ~0)."""
    total = len(jd.must_haves) + len(jd.nice_to_haves)
    ids = {f"M{i+1}" for i in range(len(jd.must_haves))} | {f"N{i+1}" for i in range(len(jd.nice_to_haves))}
    return total == 0 or len(ids & answers(out).keys()) >= 0.8 * total


def run_judge(jd: JDProfile, resume: ResumeProfile, exclude=(), tier="fast") -> tuple[dict, str]:
    reqs = [f"M{i+1}: {r}" for i, r in enumerate(jd.must_haves)] + [f"N{i+1}: {r}" for i, r in enumerate(jd.nice_to_haves)]
    user = "REQUIREMENTS:\n" + "\n".join(reqs) + "\n\nRESUME:\n" + resume.raw_text  # already scrubbed at parse time
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
    skipped = tuple(exclude)
    while True:  # a malformed answer counts as a provider failure: try another provider (ask_json raises when none are left)
        out, name = ask_json(msgs, exclude=skipped, tier=tier)
        if complete(jd, out):
            return out, name
        skipped += (name,)


def grade(jd: JDProfile, resume: ResumeProfile, out: dict) -> dict:
    """Turn one judge's raw JSON into verified evidence + capped score. Hallucinated quotes are dropped."""
    by_id = answers(out)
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
    if jd.low_confidence:
        score = min(score, 50)  # the JD gave no real requirements to check against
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
    try:
        out1, p1 = run_judge(jd, resume)
    except RuntimeError:  # no provider gave a usable answer: score is None (failure), never 0
        return MatchResult(listing_id=jd.listing_id, resume_id=resume.resume_id, score=None, evidence=[], missing=[],
                           suggestions=[], chance="low", chance_reasons=["judging failed (no usable LLM answer); retry"])
    g = grade(jd, resume, out1)
    disagree, score = False, g["score"]
    # A seniority cap already forces "low", so skip the second judge there.
    if not seniority_mismatch(jd):
        try:
            g2 = grade(jd, resume, run_judge(jd, resume, exclude=(p1,), tier="smart")[0])  # malformed answers raise inside run_judge
            s1, s2 = g["score"], g2["score"]
            disagree = abs(s1 - s2) > 10
            if s1 == 0 and s2 == 0:
                score = 0
            elif s1 == 0 or s2 == 0:  # a lone 0 is a quote-match glitch, not a verdict
                score = max(s1, s2)
            else:
                score = round((s1 + s2) / 2)
            if s2 > s1:
                g = g2  # show the evidence of the judge whose score is closer to the final (higher one)
        except (RuntimeError, ValueError, AttributeError):
            if score == 0:  # a lone 0 is unconfirmed: failure, not a verdict
                return MatchResult(listing_id=jd.listing_id, resume_id=resume.resume_id, score=None, evidence=[], missing=[],
                                   suggestions=[], chance="low", chance_reasons=["judging failed (second judge unavailable after a 0); retry"])
    level, why = chance(jd, score, description)
    if jd.low_confidence:
        why.append("low confidence: the posting lists no clear requirements, so the score is indicative only")
    if disagree:
        why.append("judges disagreed by >10 points; scores averaged")
    return MatchResult(listing_id=jd.listing_id, resume_id=resume.resume_id, score=score,
                       evidence=g["evidence"], missing=g["missing"], suggestions=g["suggestions"],
                       chance=level, chance_reasons=why, judges_disagree=disagree)
