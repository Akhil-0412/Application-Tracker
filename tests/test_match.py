import json
import re
import sqlite3
from pathlib import Path

import pytest

from src.applier import db, llm
from src.applier.match import parse_resumes, score_listing
from src.applier.match import judge as J
from src.applier.match.jd import parse_jd, regex_pass
from src.applier.match.text import extract_text, quote_ok, scrub
from src.applier.models import JDProfile, MatchResult
from tests.fixtures import calibration as C

FIX = Path(__file__).parent / "fixtures"
GOLD = {p["text"]: p for p in C.build()}
REQ_RX = {m[0]: m[1] for p in C.PAIRS for m in p[4] + p[5]}
REQ_CORE = {m[0]: m[2] for p in C.PAIRS for m in p[4]}
CALLS = []


def fake_chat_json(messages, tier="fast", exclude=()):
    """Offline stand-in for the LLM. Honest keyword judge: quotes only text that exists in the resume."""
    sys_, user = messages[0]["content"], messages[1]["content"]
    CALLS.append(sys_.split(".")[0])
    prov = "tokenrouter" if "gemini" in exclude else "gemini"
    if sys_.startswith("RESUME_PARSE"):
        return {"skills": ["Python"], "experience": [], "projects": [], "education": []}, prov
    if sys_.startswith("JD_PARSE"):
        g = GOLD[user.split("JOB DESCRIPTION:\n", 1)[1]]
        return {"must_haves": [m[0] for m in g["must"]], "nice_to_haves": [n[0] for n in g["nice"]],
                "seniority": g["seniority"], "years_required": g["years"], "sponsorship": "unknown"}, prov
    resume = user.split("RESUME:\n", 1)[1]
    items = []
    for line in user.split("\n\nRESUME:")[0].splitlines()[1:]:
        rid, req = line.split(": ", 1)
        m = re.search(REQ_RX[req], resume)
        items.append({"id": rid, "met": bool(m), "quote": m.group(0) if m else "", "core": REQ_CORE.get(req, False),
                      "gap": None if m else "real", "suggestion": "", "based_on": ""})
    return {"requirements": items}, prov


@pytest.fixture(autouse=True)
def env(monkeypatch):
    conn = sqlite3.connect(":memory:")
    for s in db.SCHEMA:
        conn.execute(s)
    monkeypatch.setattr(db, "connect", lambda: conn)
    monkeypatch.setattr(llm, "chat_json", fake_chat_json)
    CALLS.clear()
    return conn


def _profiles(folder=FIX):
    return {r.resume_id: r for r in parse_resumes(folder)}


def test_scrub_removes_pii_keeps_raw():
    for f, pii in (("ml_engineer.docx", ["Priya", "Raman", "@example.com", "07700", "Mill Lane", "S10 2TN", "linkedin", "github"]),
                   ("data_scientist.pdf", ["Daniel", "Okafor", "@example.com", "07700", "Park Road", "LS6 1AB", "linkedin"])):
        raw = extract_text(FIX / f)
        clean = scrub(raw)
        assert all(p not in clean for p in pii), (f, clean[:300])
        assert "Python" in clean and pii[0] in raw


def test_pdf_two_column_reading_order():
    t = extract_text(FIX / "data_scientist.pdf")
    assert t.index("EXPERIENCE") < t.index("Harbour Logistics") < t.index("EDUCATION") < t.index("SKILLS")


def test_parse_resumes_cached_by_hash(env):
    _profiles()
    assert CALLS.count("RESUME_PARSE") == 2
    p = _profiles()
    assert CALLS.count("RESUME_PARSE") == 2 and set(p) == {"ml_engineer", "data_scientist"}
    assert "Priya" not in p["ml_engineer"].raw_text  # scrubbed text only is stored
    # PII never reaches the LLM prompt
    assert env.execute("SELECT count(*) FROM resumes").fetchone()[0] == 2


def test_pii_not_sent_to_llm(monkeypatch):
    sent = []
    monkeypatch.setattr(llm, "chat_json", lambda m, **k: (sent.append(m[1]["content"]) or ({}, "x")))
    parse_resumes(FIX)
    assert sent and not any(re.search(r"Priya|Okafor|@example|07700", s) for s in sent)


def test_regex_pass():
    assert regex_pass("Min 2 years of commercial experience. £30,000 - £36,000")["years_required"] == 2
    assert regex_pass("We are unable to offer visa sponsorship")["sponsorship"] == "not_offered"
    assert regex_pass("Visa sponsorship is available")["sponsorship"] == "offered"
    assert regex_pass("£45k-£55k")["salary"].startswith("£45k")
    assert regex_pass("Great team")["sponsorship"] == "unknown"


def test_years_only_from_experience_requirements():
    from src.applier.match.jd import years_required as y
    assert y("3-5 years' experience in Python") == 3
    assert y("At least 4 years in a similar role") == 4
    assert y("With over 20 years in fintech, we build tools") is None
    assert y("5 years Python experience") == 5 and y("3.5 years of experience") == 3.5
    assert y("more than 5 years of experience required") == 5 and y("We need 4 years of experience") == 4
    assert y("We have 20 years of experience in fintech. You need 2+ years of experience with ML") == 2


def _jd(must, nice, **kw):
    return JDProfile(listing_id="L", must_haves=must, nice_to_haves=nice, seniority=kw.pop("seniority", "junior"), **kw)


def test_hallucinated_quote_dropped_and_scored_zero():
    r = _profiles()["ml_engineer"]
    out = {"requirements": [{"id": "M1", "met": True, "quote": "Led Kubernetes migration for 40 services", "core": True},
                            {"id": "M2", "met": True, "quote": "PyTorch", "core": True}]}
    g = J.grade(_jd(["Kubernetes", "PyTorch"], []), r, out)
    assert [e.met for e in g["evidence"]] == [False, True]
    assert g["score"] == 50 * 0 + round(70 * 0.5 + 30 * 0.5)  # empty nice group is neutral 0.5 -> 35+15
    assert not quote_ok("Led Kubernetes migration", r.raw_text)


def test_core_cap_and_seniority_cap():
    r = _profiles()["ml_engineer"]
    ok = {"id": "M1", "met": True, "quote": "Python", "core": True}
    miss = {"id": "M2", "met": False, "quote": "", "core": True, "gap": "real"}
    nice = {"id": "N1", "met": True, "quote": "Docker"}
    out = {"requirements": [ok, miss, {"id": "M3", "met": True, "quote": "SQL"}, {"id": "M4", "met": True, "quote": "Git"}, nice]}
    jd = _jd(["a", "b", "c", "d"], ["e"])
    assert J.grade(jd, r, out)["score"] == 75  # 52.5+30=82 capped at 75
    all_ok = {"requirements": [{"id": f"M{i}", "met": True, "quote": "Python"} for i in (1, 2)]}
    assert J.grade(_jd(["a", "b"], [], seniority="senior", years_required=6), r, all_ok)["score"] == 60


def test_suggestions_grounded_and_real_gap_flagged():
    r = _profiles()["ml_engineer"]
    out = {"requirements": [
        {"id": "M1", "met": False, "gap": "rephrase", "suggestion": "Lead with the SageMaker deployment", "based_on": "deployed on AWS SageMaker", "core": False},
        {"id": "M2", "met": False, "gap": "rephrase", "suggestion": "Mention Kubernetes", "based_on": "ran Kubernetes clusters", "core": False},
        {"id": "M3", "met": False, "gap": "real", "core": False}]}
    s = J.grade(_jd(["MLOps", "K8s", "Spark"], []), r, out)["suggestions"]
    assert "deployed on AWS SageMaker" in s[0]
    assert s[1].startswith("Real gap") and s[2].startswith("Real gap")


def test_judges_disagree_averages(monkeypatch):
    r = _profiles()["ml_engineer"]
    jd = _jd(["Python", "Docker"], [])

    def fake(messages, tier="fast", exclude=()):
        if exclude:
            return {"requirements": [{"id": "M1", "met": True, "quote": "Python", "core": True},
                                     {"id": "M2", "met": False, "core": True, "gap": "real"}]}, "tokenrouter"
        return {"requirements": [{"id": "M1", "met": True, "quote": "Python"}, {"id": "M2", "met": True, "quote": "Docker"}]}, "gemini"
    monkeypatch.setattr(llm, "chat_json", fake)
    m = J.judge(jd, r)
    assert m.judges_disagree and "disagreed" in " ".join(m.chance_reasons)
    assert m.score == round((85 + 50) / 2)  # 70*1+30*.5=85 vs 70*.5+30*.5=50: mean, not min


def test_second_judge_failure_keeps_first(monkeypatch):
    r = _profiles()["ml_engineer"]

    def fake(messages, tier="fast", exclude=()):
        if exclude:
            raise RuntimeError("All LLM providers failed")
        return {"requirements": [{"id": "M1", "met": True, "quote": "Python"}]}, "gemini"
    monkeypatch.setattr(llm, "chat_json", fake)
    assert not J.judge(_jd(["Python"], []), r).judges_disagree


def test_chance_rules():
    assert J.chance(_jd([], [], seniority="junior"), 85)[0] == "high"
    assert J.chance(_jd([], [], seniority="senior", years_required=6), 90)[0] == "low"
    assert J.chance(_jd([], [], years_required=3), 90)[0] == "medium"
    assert J.chance(_jd([], []), 70)[0] == "medium" and J.chance(_jd([], []), 40)[0] == "low"
    assert J.chance(_jd([], [], sponsorship="not_offered"), 85)[0] == "high"
    assert J.chance(_jd([], []), 90, "Must hold indefinite right to work in the UK")[0] == "low"


def _run_pairs(pairs=None):
    profiles = _profiles()
    rows = []
    for p in C.build():
        if pairs and p["id"] not in pairs:
            continue
        conn = db.connect()
        jd = parse_jd(p["id"], p["text"], conn)
        m = J.judge(jd, profiles[p["resume"]], p["text"])
        rows.append((p, m))
    return rows


def test_calibration():
    rows = _run_pairs()
    assert len(rows) >= 20
    print("\n id     resume          band     score chance  disagree")
    for p, m in rows:
        print(f" {p['id']:6} {p['resume']:15} {p['band']:8} {m.score:5} {m.chance:7} {m.judges_disagree}")
        raw = _profiles()[p["resume"]].raw_text
        assert all(quote_ok(e.quote, raw) for e in m.evidence if e.met)          # no fabricated quote
        assert all(e.quote == "" for e in m.evidence if not e.met)
        {"misfit": lambda s: s < 60, "fit": lambda s: s >= 80, "partial": lambda s: 50 <= s < 80}[p["band"]](m.score) or pytest.fail(f"{p['id']} {m.score}")
        if p["id"] in C.EXPECT_CHANCE:
            assert m.chance == C.EXPECT_CHANCE[p["id"]], p["id"]
    sc = sorted(m.score for _, m in rows)
    print("scores:", sc)


def test_score_listing_end_to_end(env):
    parse_resumes(FIX)
    p = C.build()[0]
    env.execute("CREATE TABLE IF NOT EXISTS listings (id TEXT PRIMARY KEY, description TEXT)") if False else None
    env.execute("INSERT INTO listings (id, title, company, apply_url, description) VALUES (?,?,?,?,?)",
                (p["id"], "t", "c", "http://x", p["text"]))
    res = score_listing(p["id"])
    assert [r.resume_id for r in res][0] == "ml_engineer" and res[0].score > res[1].score
    assert env.execute("SELECT count(*) FROM match_results").fetchone()[0] == 2
    assert env.execute("SELECT count(*) FROM jd_profiles").fetchone()[0] == 1


@pytest.mark.live
def test_live_providers(monkeypatch):
    from dotenv import dotenv_values
    import os
    monkeypatch.undo()  # real llm, real keys
    for k, v in dotenv_values(Path(__file__).parent.parent / ".env").items():
        if k.endswith("_KEY") or k.endswith("API_KEY"):
            os.environ[k] = v or ""
    conn = sqlite3.connect(":memory:")
    for s in db.SCHEMA:
        conn.execute(s)
    monkeypatch.setattr(db, "connect", lambda: conn)
    profiles = _profiles()
    for pid in ("ml-01", "ml-08", "ml-10", "ds-01", "ds-08", "ml-05"):
        p = next(x for x in C.build() if x["id"] == pid)
        jd = parse_jd(p["id"], p["text"], conn)
        m = J.judge(jd, profiles[p["resume"]], p["text"])
        print(pid, p["band"], m.score, m.chance, m.judges_disagree)
        assert all(quote_ok(e.quote, profiles[p["resume"]].raw_text) for e in m.evidence if e.met)
        if p["band"] == "misfit":
            assert m.score < 60
        if p["band"] == "fit":
            assert m.score >= 75  # tolerant: real models vary in how they split requirements


def test_scrub_tricky_headers():
    out = scrub("Curriculum Vitae\nWei Li | ML\nweili.dev | 12 Oak Rd | flat 3B\nDelivered 3 models that drive revenue\nBuilt by Li")
    assert "Wei" not in out and "weili" not in out and "Oak" not in out and "flat" not in out
    assert "drive revenue" in out


# ---- regressions: judge glitches (empty must-haves, bogus "mid", malformed judge => 0) ----
def _jd_llm(monkeypatch, replies):
    replies = list(replies)
    monkeypatch.setattr(llm, "chat_json", lambda m, tier="fast", exclude=(): (replies.pop(0) if len(replies) > 1 else replies[0], "gemini"))


def test_jd_without_must_haves_retries_then_flags_low_confidence(env, monkeypatch):
    # Quantinuum-style internship: only interests, no requirements section
    only_nice = {"must_haves": [], "nice_to_haves": ["Interest in quantum software", "Interest in machine learning"], "seniority": "intern"}
    _jd_llm(monkeypatch, [only_nice, only_nice])
    jd = parse_jd("Q1", "Join our 2027 intake. Focus: quantum software, machine learning.", env)
    assert len(jd.must_haves) >= 1 and jd.low_confidence
    _jd_llm(monkeypatch, [only_nice, {**only_nice, "must_haves": ["Interest in quantum"]}])
    jd2 = parse_jd("Q2", "Join our 2027 intake (a different text).", env)
    assert jd2.must_haves == ["Interest in quantum"] and not jd2.low_confidence


def test_low_confidence_jd_never_scores_zero_and_is_capped(env):
    jd = JDProfile(listing_id="Q", must_haves=["Interest in ML"], nice_to_haves=[], seniority="intern", low_confidence=True)
    res = _profiles()["ml_engineer"]
    g = J.grade(jd, res, {"requirements": [{"id": "M1", "met": False}]})
    assert 0 <= g["score"] <= 50


def test_mid_without_years_becomes_junior(env, monkeypatch):
    _jd_llm(monkeypatch, [{"must_haves": ["Python"], "nice_to_haves": [], "seniority": "mid", "years_required": None}])
    jd = parse_jd("D1", "Generative AI Engineer. Strong Python. Perfect for experienced engineers and those just starting out.", env)
    assert jd.seniority == "junior" and not J.seniority_mismatch(jd)
    _jd_llm(monkeypatch, [{"must_haves": ["Python"], "nice_to_haves": [], "seniority": "mid", "years_required": None}])
    assert parse_jd("D2", "Mid-level engineer wanted. Python.", env).seniority == "mid"


def test_stale_cached_jd_profile_is_reparsed(env, monkeypatch):
    env.execute("INSERT INTO jd_profiles VALUES (?,?)", ("S1", json.dumps(
        {"listing_id": "S1", "must_haves": [], "nice_to_haves": [], "seniority": "mid", "sha256": __import__("hashlib").sha256(b"txt").hexdigest()})))
    _jd_llm(monkeypatch, [{"must_haves": ["Python"], "nice_to_haves": [], "seniority": "junior"}])
    assert parse_jd("S1", "txt", env).must_haves == ["Python"]


def test_judge_id_formats_and_malformed_answer(env, monkeypatch):
    jd = JDProfile(listing_id="L", must_haves=["Python", "SQL"], nice_to_haves=["Docker"], seniority="junior")
    res = _profiles()["ml_engineer"]
    out = {"requirements": [{"id": "m 1", "met": True, "quote": "Python"}, {"id": "M02:", "met": True, "quote": "SQL"},
                            {"id": "n1", "met": False}]}
    assert J.complete(jd, out) and J.grade(jd, res, out)["score"] >= 70
    bad = {"requirements": [{"id": "x"}]}
    assert not J.complete(jd, bad)
    # run_judge falls through a malformed provider to the next one instead of returning an all-unmet verdict
    seq = [(bad, "gemini"), (out, "groq")]
    monkeypatch.setattr(J, "ask_json", lambda msgs, exclude=(), tier="smart": seq.pop(0))
    got, name = J.run_judge(jd, res)
    assert name == "groq" and got is out


def test_second_judge_skipped_when_outcome_cannot_change(env):
    low = JDProfile(listing_id="L", must_haves=["Kubernetes"], nice_to_haves=[], seniority="senior")
    J.judge(low, _profiles()["ml_engineer"]); n = len([c for c in CALLS if c.startswith("JUDGE")])
    assert n == 1  # seniority cap forces "low" -> one judge only


def test_quote_with_ellipsis_checks_each_fragment():
    raw = "Built a RAG pipeline using FAISS and an LLM to answer questions over 4000 documents"
    assert quote_ok("Built a RAG pipeline ... over 4000 documents", raw)
    assert not quote_ok("Built a RAG pipeline ... over 9000 documents", raw)


def test_score_listing_judges_resumes_concurrently(env, monkeypatch):
    import threading, time
    from src.applier import match
    env.execute("INSERT INTO listings (id,description) VALUES ('C1','x')")
    env.execute("INSERT INTO jd_profiles VALUES (?,?)", ("C1", json.dumps({"listing_id": "C1", "must_haves": ["Python"], "nice_to_haves": [], "seniority": "junior", "v": 3, "sha256": __import__("hashlib").sha256(b"x").hexdigest()})))
    for i in range(4):
        env.execute("INSERT INTO resumes VALUES (?,?,?,?)", (f"r{i}", "p", json.dumps({"resume_id": f"r{i}", "file_path": "p", "skills": [], "experience": [], "projects": [], "education": [], "raw_text": "Python dev"}), "t"))
    seen, lock = set(), threading.Lock()
    def slow(jd, r, d=""):
        with lock: seen.add(threading.get_ident())
        time.sleep(0.2)
        return J.MatchResult(listing_id="C1", resume_id=r.resume_id, score=int(r.resume_id[1:]), evidence=[], missing=[], suggestions=[], chance="low", chance_reasons=[])
    monkeypatch.setattr(J, "judge", slow)
    t = time.time(); out = match.score_listing("C1")
    assert time.time() - t < 0.6 and len(seen) > 1 and [m.resume_id for m in out] == ["r3", "r2", "r1", "r0"]


def test_years_hyphenated_experience_and_judge_failure_is_contained(env, monkeypatch):
    from src.applier.match.jd import years_required
    assert years_required("5+ years of hands-on experience in ML") == 5
    assert years_required("20+ years in fintech, we love data") is None
    jd = JDProfile(listing_id="L", must_haves=["Python"], nice_to_haves=[], seniority="junior")
    monkeypatch.setattr(J, "ask_json", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("all failed")))
    m = J.judge(jd, _profiles()["ml_engineer"])
    assert m.score is None and "judging failed" in m.chance_reasons[0]


def test_lone_zero_from_one_judge_is_ignored(monkeypatch):
    r = _profiles()["ml_engineer"]

    def fake(messages, tier="fast", exclude=()):
        if exclude:  # second judge glitches: nothing quoted
            return {"requirements": [{"id": "M1", "met": False}, {"id": "M2", "met": False}, {"id": "N1", "met": False}]}, "b"
        return {"requirements": [{"id": "M1", "met": True, "quote": "Python"}, {"id": "M2", "met": True, "quote": "Docker"}, {"id": "N1", "met": True, "quote": "SQL"}]}, "a"
    monkeypatch.setattr(llm, "chat_json", fake)
    assert J.judge(_jd(["Python", "Docker"], ["SQL"]), r).score == 100


def test_soft_requirements_and_degree_class_become_context():
    from src.applier.match.jd import split_soft
    keep, soft = split_soft(["Python", "Strong communication skills", "2:1 degree or above", "Passion for AI",
                             "Attention to detail", "PyTorch", "First-class honours"])
    assert keep == ["Python", "PyTorch"] and len(soft) == 5


def _two_judges(monkeypatch, second):
    def fake(messages, tier="fast", exclude=()):
        if exclude:
            if second is None:
                raise RuntimeError("All LLM providers failed")
            return second, "tokenrouter"
        return {"requirements": [{"id": "M1", "met": False}, {"id": "N1", "met": False}]}, "gemini"  # first judge scores 0
    monkeypatch.setattr(llm, "chat_json", fake)


def test_zero_then_second_judge_error_is_none(monkeypatch):
    _two_judges(monkeypatch, None)
    assert J.judge(_jd(["Python"], ["Docker"]), _profiles()["ml_engineer"]).score is None


def test_both_judges_zero_is_zero(monkeypatch):
    _two_judges(monkeypatch, {"requirements": [{"id": "M1", "met": False}, {"id": "N1", "met": False}]})
    assert J.judge(_jd(["Python"], ["Docker"]), _profiles()["ml_engineer"]).score == 0


def test_none_score_does_not_overwrite_existing_row(env, monkeypatch):
    parse_resumes(FIX)
    p = C.build()[0]
    env.execute("INSERT INTO listings (id, title, company, apply_url, description) VALUES (?,?,?,?,?)",
                (p["id"], "t", "c", "http://x", p["text"]))
    score_listing(p["id"])
    before = env.execute("SELECT resume_id, score FROM match_results ORDER BY resume_id").fetchall()
    monkeypatch.setattr(J, "judge", lambda jd, r, d="": MatchResult(
        listing_id=jd.listing_id, resume_id=r.resume_id, score=None, evidence=[], missing=[], suggestions=[],
        chance="low", chance_reasons=["judging failed"]))
    score_listing(p["id"])
    assert env.execute("SELECT resume_id, score FROM match_results ORDER BY resume_id").fetchall() == before


def test_scrub_removes_whole_email_on_a_mixed_line():
    out = scrub("Jo Smith\n| jo.smith42@gmail.com | London, United Kingdom\nBuilt RAG pipelines in Python")
    assert "jo.smith42" not in out and "@" not in out and "RAG" in out
