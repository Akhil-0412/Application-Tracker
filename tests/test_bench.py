from src.applier.match import bench
from src.applier.models import JDProfile, MatchResult, ResumeProfile


def test_bench_matrix_offline(tmp_path, monkeypatch):
    cv = tmp_path / "cv_a.pdf"
    cv.write_bytes(b"x")
    jd = tmp_path / "j1" / "jd.md"
    jd.parent.mkdir()
    jd.write_text("Python required")
    lst = tmp_path / "jds.txt"
    lst.write_text(f"{jd}\n")
    prof = ResumeProfile(resume_id="cv_a", file_path="x", raw_text="Python", skills=[], experience=[], projects=[], education=[])
    monkeypatch.setattr(bench, "parse_resume", lambda p, c: prof)
    monkeypatch.setattr(bench, "parse_jd", lambda i, t, c: JDProfile(listing_id=i, must_haves=["Python"], nice_to_haves=[], seniority="junior"))
    monkeypatch.setattr(bench._judge, "judge", lambda j, r, d: MatchResult(
        listing_id=j.listing_id, resume_id=r.resume_id, score=80, evidence=[], missing=[], suggestions=[], chance="high", chance_reasons=[]))
    assert bench.jd_paths(str(lst)) == [jd]
    res = bench.run([cv], bench.jd_paths(str(lst)))
    assert res["scores"]["cv_a"][str(jd)]["score"] == 80 and res["mean"]["cv_a"] == 80


def test_bench_mean_skips_none_scores(tmp_path, monkeypatch):
    cv = tmp_path / "cv_a.pdf"
    cv.write_bytes(b"x")
    jds = []
    for n in ("j1", "j2"):
        d = tmp_path / n / "jd.md"
        d.parent.mkdir()
        d.write_text("Python")
        jds.append(d)
    prof = ResumeProfile(resume_id="cv_a", file_path="x", raw_text="Python", skills=[], experience=[], projects=[], education=[])
    monkeypatch.setattr(bench, "parse_resume", lambda p, c: prof)
    monkeypatch.setattr(bench, "parse_jd", lambda i, t, c: JDProfile(listing_id=i, must_haves=["Python"], nice_to_haves=[], seniority="junior"))
    sc = {"j1": 80, "j2": None}
    monkeypatch.setattr(bench._judge, "judge", lambda j, r, d: MatchResult(
        listing_id=j.listing_id, resume_id=r.resume_id, score=sc[j.listing_id.split(":")[1]], evidence=[], missing=[],
        suggestions=[], chance="high", chance_reasons=[]))
    assert bench.run([cv], jds)["mean"]["cv_a"] == 80
