"""Rule-only gatekeeper: sponsorship, clearance, seniority, experience, UK location."""

import re

I = re.I
# Negation near "sponsor", unless it is "no sponsorship required/needed" or "do not require sponsorship".
_SPONSOR_NO = re.compile(r"\b(?:no|not|unable to|cannot|can't|won't|will not|do not|does not|don't|doesn't)\b([^.,;\n]{0,40}?)\bsponsor\w*(.{0,15})", I)
_SPONSOR_NO2 = re.compile(r"sponsorship\s+(?:is\s+)?(?:not(?!\s+(?:required|needed))|unavailable)", I)
_CITIZEN = re.compile(r"british citizens?\s+only|uk\s+(?:nationals?|citizens?)\s+only|must be a (?:british|uk) (?:citizen|national)", I)
_CLEARANCE = re.compile(r"(?i:security clearance)|\b(?:SC|DV|CTC)\b[ -]*(?:clearance|cleared|level)|\bSC\b/\bDV\b")
_SENIOR = re.compile(r"\b(?:senior|sr\.?|lead|principal|staff|manager|head|director|vp|architect)\b", I)
_YEARS = [re.compile(p, I) for p in (
    r"(?:minimum(?: of)?|at least)\s*(?:[3-9]|\d\d)\s*\+?\s*years",
    r"(?<![\d.-])(?:[3-9]|\d\d)\s*\+\s*years",
    r"(?<![\d.-])(?:[3-9]|1\d)\s*(?:-|to)\s*\d+\s*years",
    r"(?<![\d.-])[3-9]\s+years'?\s+(?:of\s+)?(?:\w+\s+){0,2}experience")]
_RTW = re.compile(r"right to work[^.\n]{0,40}(?:now and|and in the future|in the future)", I)
_UK = re.compile(r"\b(?:uk|u\.k\.|united kingdom|great britain|england|scotland|wales|northern ireland|london|manchester|"
                 r"birmingham|edinburgh|glasgow|leeds|bristol|cambridge|oxford|cardiff|belfast|sheffield|liverpool|"
                 r"newcastle|nottingham|brighton)\b", I)
_FOREIGN = re.compile(r"\b(?:(?-i:US|USA)|u\.s\.|united states|canada|germany|france|spain|italy|netherlands|ireland|poland|"
                      r"portugal|india|singapore|australia|europe|emea|eu|european union|apac|latam|new york|"
                      r"san francisco|berlin|paris|dublin|toronto|bangalore)\b|,\s*(?-i:(?!UK\b|GB\b)[A-Z]{2})\b", I)
_UK_STRONG = re.compile(r"\b(?:uk|u\.k\.|united kingdom|great britain|england|scotland|wales|northern ireland)\b", I)
_VAGUE = re.compile(r"^\W*(?:remote|hybrid|anywhere|multiple locations?|various|flexible|global|worldwide|n/?a)?\W*$", I)


_ROLE = re.compile(r"\b(?:ai|ml|nlp|llm|genai|data|machine[- ]learning|deep[- ]learning|artificial intelligence|computer vision|applied scientist|research(?:er)? (?:engineer|scientist)|mlops|intern(?:ship)?|graduate|analytics|scientist)\b", I)


def gate(l) -> tuple[str, list[str]]:
    text = f"{l.title}\n{l.description}"
    rej: list[str] = []
    rev: list[str] = []

    for m in _SPONSOR_NO.finditer(text):
        if not re.search(r"requir|need|necessar", m.group(1) + m.group(2), I):
            rej.append("no visa sponsorship"); break
    else:
        if _SPONSOR_NO2.search(text):
            rej.append("no visa sponsorship")
    if _CITIZEN.search(text):
        rej.append("citizens/nationals only")
    if _CLEARANCE.search(text):
        rej.append("security clearance required")
    if not _ROLE.search(l.title):
        rej.append("not an AI/ML/data role")
    if _SENIOR.search(l.title):
        rej.append("senior title")
    if any(p.search(text) for p in _YEARS):
        rej.append("3+ years experience required")
    if _RTW.search(text):
        rev.append("right to work now and in the future")

    loc = l.location or ""
    if _UK.search(loc) and not (_FOREIGN.search(loc) and not _UK_STRONG.search(loc)):  # "Cambridge, MA"
        pass
    elif _VAGUE.match(loc):
        if _UK.search(l.description or ""):
            pass
        elif _FOREIGN.search(f"{loc} {l.title} {(l.description or '')[:600]}") and re.search(r"remote", f"{loc} {l.title}", I):
            rej.append("non-UK remote")
        else:
            rev.append("location unclear")
    else:
        rej.append(f"non-UK location: {loc[:40]}")

    return ("reject", rej) if rej else ("review", rev) if rev else ("pass", [])
