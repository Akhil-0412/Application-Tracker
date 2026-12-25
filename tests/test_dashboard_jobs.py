import json
import time
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

import pytest

from src.applier.db import SCHEMA
from dashboard import app as dash

NOW = datetime.now(timezone.utc)
MATCH = {"listing_id": "L1", "resume_id": "ml_v1", "score": 85, "chance": "high",
         "chance_reasons": ["Strong Python"], "missing": ["Kubernetes"], "suggestions": ["Mention PyTorch"],
         "evidence": [{"requirement": "Python", "met": True, "quote": "Built Python pipelines"},
                      {"requirement": "Kubernetes", "met": False, "quote": ""}]}
QS = [{"run_id": "R1", "page": 1, "label": "Salary expectation", "type": "text", "options": [],
       "required": True, "category": "salary", "assumed_answer": "30000", "source": "default",
       "confidence": 0.2, "needs_review": True}]


@pytest.fixture
def client(tmp_path, monkeypatch):
    path = tmp_path / "t.db"

    def conn():
        c = sqlite3.connect(path)
        c.row_factory = sqlite3.Row
        for s in SCHEMA:
            c.execute(s)
        return c

    c = conn()
    jd = "About us\n\nWe do <script>alert(1)</script> things.\n\nRequirements\n\nPython"
    rows = [("L1", "ML Engineer", "Acme", "pass", (NOW - timedelta(hours=3)).isoformat(), jd),
            ("L2", "Rejected Role", "Badco", "reject", NOW.isoformat(), "x")]
    for id_, t, co, gate, posted, d in rows:
        c.execute("INSERT INTO listings (id,title,company,location,apply_url,source,posted_at,description,gate,gate_reasons)"
                  " VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (id_, t, co, "London", f"https://x.test/{id_}", "lever", posted, d, gate, json.dumps(["needs sponsorship"])))
    c.execute("INSERT INTO match_results VALUES (?,?,?,?,?)", ("L1", "ml_v1", 85, json.dumps(MATCH), "now"))
    c.execute("INSERT INTO apply_runs VALUES (?,?,?,?,?,?,?)", ("R1", "L1", "ml_v1", "needs_user", json.dumps({"message": "captcha: solve it", "items": QS}), "now", None))
    c.commit()
    c.close()
    monkeypatch.setattr(dash, "_conn", conn)
    dash.invalidate_cache()
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    return dash.app.test_client()


def test_tabs_default_to_strong_and_hide_reject(client):
    html = client.get("/jobs").get_data(as_text=True)
    assert "ML Engineer" in html and "Acme" in html and "3h ago" in html and "85%" in html and "x.test" in html
    assert "Rejected Role" not in html
    assert "Rejected Role" in client.get("/jobs?tab=rejected").get_data(as_text=True)


def test_score_tabs_sort_and_site_filter(client):
    for id_, title, posted, url in (("L3", "Unscored Role", NOW.isoformat(), "https://x.test/L3"),
                                    ("L4", "Low Role", (NOW - timedelta(days=2)).isoformat(), "https://uk.linkedin.com/jobs/view/low-4"),
                                    ("L5", "Mid Role", (NOW - timedelta(days=3)).isoformat(), "https://targetjobs.co.uk/jobs/mid-5")):
        dash._write("INSERT INTO listings (id,title,company,location,apply_url,source,ats,posted_at,description,gate,gate_reasons)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)", (id_, title, "Co", "London", url, "s", "other", posted, "d", "review", "[]"))
    dash._write("INSERT INTO match_results VALUES (?,?,?,?,?)", ("L4", "r_low", 40, json.dumps({"chance": "low"}), "now"))
    dash._write("INSERT INTO match_results VALUES (?,?,?,?,?)", ("L4", "r_best", 65, json.dumps({"chance": "med"}), "now"))
    dash._write("INSERT INTO match_results VALUES (?,?,?,?,?)", ("L5", "r", 70, json.dumps({}), "now"))
    dash.invalidate_cache()
    strong = client.get("/jobs").get_data(as_text=True)
    assert "ML Engineer" in strong and "Low Role" not in strong and "score-bar--good" in strong
    below = client.get("/jobs?tab=below").get_data(as_text=True)
    assert below.index("Mid Role") < below.index("Low Role") and "65%" in below and "40%" not in below
    assert "LinkedIn" in below and "TargetJobs" in below and "2d ago" in below and "ML Engineer" not in below
    only = client.get("/jobs?tab=below&site=LinkedIn").get_data(as_text=True)
    assert "Low Role" in only and "Mid Role" not in only
    assert "Unscored Role" in client.get("/jobs?tab=unscored").get_data(as_text=True)
    d = client.get("/jobs/L1").get_data(as_text=True)
    assert "85%" in d


def test_age_groups(client):
    for id_, hours in (("A0", 0.5), ("A4", 2), ("A8", 6), ("A12", 10), ("A24", 20), ("ANone", None)):
        posted = (NOW - timedelta(hours=hours)).isoformat() if hours is not None else None
        dash._write("INSERT INTO listings (id,title,company,location,apply_url,source,posted_at,description,gate,gate_reasons)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)", (id_, f"Role {id_}", "Co", "London", f"https://x.test/{id_}", "s", posted, "d", "review", "[]"))
    dash.invalidate_cache()
    html = client.get("/jobs?tab=unscored").get_data(as_text=True)
    order = ["Under 1 hour", "Role A0", "1–4 hours", "Role A4", "4–8 hours", "Role A8",
             "8–12 hours", "Role A12", "12–24 hours", "Role A24", "Date unknown", "Role ANone"]
    idx = [html.index(x) for x in order]
    assert idx == sorted(idx)
    assert "Over 1 day" not in html  # empty groups are hidden
    assert dash._age_group((NOW - timedelta(days=2)).isoformat()) == "Over 1 day"
    assert dash._age_group((NOW - timedelta(minutes=59)).isoformat()) == "Under 1 hour"


def test_empty_state(client, monkeypatch):
    monkeypatch.setattr(dash, "_batch", lambda *a, **k: [[], []])
    assert "python -m src.applier.search.run" in client.get("/jobs").get_data(as_text=True)


def test_detail_renders_and_escapes(client):
    r = client.get("/jobs/L1")
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;alert(1)" in html
    assert "Requirements" in html and "Built Python pipelines" in html and "Kubernetes" in html
    assert "Always review" in html and "I have reviewed every answer" in html
    assert client.get("/jobs/nope").status_code == 404


def test_auth(client, monkeypatch):
    monkeypatch.setenv("DASHBOARD_PASSWORD", "pw")
    assert client.get("/jobs").status_code == 401
    assert client.post("/api/jobs/L1/score").status_code == 401
    r = client.get("/jobs")
    assert "WWW-Authenticate" not in r.headers and 'type="password"' in r.text and "username" not in r.text.lower() and "ML Engineer" not in r.text
    r = client.post("/login", data={"password": "wrong"})
    assert r.status_code == 401 and "Set-Cookie" not in r.headers and "isn&#39;t right" in r.text
    assert client.post("/login", data={"password": "p\u00e4ss"}).status_code == 401
    assert client.get("/jobs").status_code == 401
    r = client.post("/login", data={"password": "pw"})
    assert r.status_code == 302 and r.headers["Location"] == "/"
    assert client.get("/jobs").status_code == 200
    client.set_cookie("session", "forged")
    assert client.get("/jobs").status_code == 401


def test_501_when_modules_missing(client, monkeypatch):
    for m in ("src.applier.match", "src.applier.apply"):
        monkeypatch.setitem(sys.modules, m, None)  # forces ImportError
    r = client.post("/api/jobs/L1/score")
    assert r.status_code == 501 and "Not available yet" in r.get_json()["error"]
    r = client.post("/api/jobs/L1/dry-run", json={"resume_id": "ml_v1"})
    assert r.status_code == 501
    r = client.post("/api/jobs/L1/submit", json={"run_id": "R1", "answers": {}, "confirmed": True})
    assert r.status_code == 501


def test_submit_requires_confirmation(client):
    r = client.post("/api/jobs/L1/submit", json={"run_id": "R1", "answers": {}})
    assert r.status_code == 400


def test_answers_saved(client):
    r = client.post("/api/jobs/L1/answers", json={"run_id": "R1", "answers": {"Salary expectation": "35000"}})
    assert r.status_code == 200
    assert "35000" in client.get("/jobs/L1").get_data(as_text=True)
    assert client.post("/api/jobs/L1/answers", json={"run_id": "nope", "answers": {}}).status_code == 404


def test_run_status_and_duplicate_labels(client):
    html = client.get("/jobs/L1").get_data(as_text=True)
    assert "Needs you" in html and "captcha: solve it" in html
    dup = [dict(QS[0], page=1), dict(QS[0], page=2)]
    from src.applier.models import answer_keys
    assert answer_keys(QS) == ["Salary expectation"]
    assert answer_keys(dup) == ["Salary expectation [p1#1]", "Salary expectation [p2#2]"]
    dash._write("UPDATE apply_runs SET questions=? WHERE run_id='R1'", (json.dumps({"message": "", "items": dup}),))
    client.post("/api/jobs/L1/answers", json={"run_id": "R1", "answers": {"Salary expectation [p2#2]": "41000"}})
    html = client.get("/jobs/L1").get_data(as_text=True)
    assert "41000" in html and "30000" in html


def test_500_hides_traceback(client, monkeypatch):
    import types
    mod = types.ModuleType("src.applier.match")
    mod.score_listing = lambda _id: 1 / 0
    monkeypatch.setitem(sys.modules, "src.applier.match", mod)
    assert client.post("/api/jobs/L1/score").status_code == 200  # enqueued; the failure shows in the status poll
    for _ in range(50):
        st = client.get("/api/jobs/L1/score").get_json()
        if st["status"] != "running":
            break
        time.sleep(0.05)
    assert st["status"] == "error" and "Traceback" not in json.dumps(st) and "division" not in json.dumps(st)


def test_score_runs_in_background(client, monkeypatch):
    import threading, types
    gate = threading.Event()
    mod = types.ModuleType("src.applier.match")
    mod.score_listing = lambda _id: gate.wait(5) and [1, 2]
    monkeypatch.setitem(sys.modules, "src.applier.match", mod)
    assert client.get("/api/jobs/L9/score").get_json() == {"status": "idle"}
    r = client.post("/api/jobs/L9/score")  # returns immediately while the job is blocked
    assert r.get_json()["status"] == "running"
    assert client.post("/api/jobs/L9/score").get_json()["status"] == "running"  # no second thread
    gate.set()
    for _ in range(50):
        st = client.get("/api/jobs/L9/score").get_json()
        if st["status"] != "running":
            break
        time.sleep(0.05)
    assert st == {"status": "done", "count": 2}


def test_jobs_cache_ttl_and_invalidation(client, monkeypatch):
    calls = []
    real = dash._batch
    monkeypatch.setattr(dash, "_batch", lambda s: calls.append(1) or real(s))
    client.get("/jobs"); client.get("/jobs")
    assert len(calls) == 1  # second hit served from cache
    dash._write("UPDATE listings SET title='Renamed' WHERE id='L1'")
    assert "Renamed" in client.get("/jobs").get_data(as_text=True) and len(calls) == 2
    dash._CACHE["jobs"] = (dash._CACHE["jobs"][0] - dash.CACHE_TTL - 1, dash._CACHE["jobs"][1])
    client.get("/jobs")
    assert len(calls) == 3  # expired


def test_detail_uses_one_batch(client, monkeypatch):
    calls = []
    real = dash._batch
    monkeypatch.setattr(dash, "_batch", lambda s: calls.append(len(s)) or real(s))
    assert client.get("/jobs/L1").status_code == 200 and calls == [3]


def test_run_batch_sqlite():
    from src.applier.db import run_batch
    c = sqlite3.connect(":memory:")
    cur = run_batch(c, [("CREATE TABLE t (a)", ()), ("INSERT INTO t VALUES (?)", (1,)), ("SELECT a FROM t", ())])
    assert cur[2].fetchall() == [(1,)]


# ---- Resumes page: lists metadata, downloads the PDF as an attachment ----
PDF = b"%PDF-1.4 fake resume bytes"


@pytest.fixture
def resumes(client):
    for rid, name in (("ai_engineer_A", "Akhileshwar_Sanathana_AI_Engineer_A.pdf"), ("blend_B", "Akhileshwar_Sanathana_Blend_B.pdf"),
                      ("ml_engineer_A", "Akhileshwar_Sanathana_ML_Engineer_A.pdf")):
        dash._write("INSERT INTO resume_files VALUES (?,?,?,?)", (rid, name, PDF, "2026-12-01T10:00:00Z"))
    return client


def test_resumes_list_groups_by_track_and_skips_blob(resumes, monkeypatch):
    sqls = []
    real = dash._rows
    monkeypatch.setattr(dash, "_rows", lambda sql, params=(): sqls.append(sql) or real(sql, params))
    html = resumes.get("/resumes").get_data(as_text=True)
    assert html.index("AI engineer") < html.index("ML engineer") < html.index("Blend")  # track order, not alphabetical
    assert "Akhileshwar_Sanathana_Blend_B.pdf" in html and "/resumes/ai_engineer_A/download" in html and "Version B" in html
    assert sqls and all("pdf" not in q.lower() for q in sqls) and "fake resume bytes" not in html


def test_resume_download_is_attachment(resumes):
    r = resumes.get("/resumes/ml_engineer_A/download")
    assert r.status_code == 200 and r.data == PDF and r.mimetype == "application/pdf"
    assert "attachment" in r.headers["Content-Disposition"] and "ML_Engineer_A.pdf" in r.headers["Content-Disposition"]
    assert resumes.get("/resumes/nope/download").status_code == 404


def test_resumes_table_missing_is_graceful(client, monkeypatch):
    def boom(*a, **k):
        raise sqlite3.OperationalError("no such table: resume_files")  # SCHEMA now creates it; simulate DB trouble
    monkeypatch.setattr(dash, "_rows", boom)
    r = client.get("/resumes")
    assert r.status_code == 200 and "Resumes are not available yet" in r.get_data(as_text=True)
    assert client.get("/resumes/ai_engineer_A/download").status_code == 404


def test_resumes_empty_table(client):
    assert "No resumes uploaded yet" in client.get("/resumes").get_data(as_text=True)


def test_resumes_require_auth(resumes, monkeypatch):
    monkeypatch.setenv("DASHBOARD_PASSWORD", "pw")
    assert resumes.get("/resumes").status_code == 401
    assert resumes.get("/resumes/ml_engineer_A/download").status_code == 401
    assert resumes.head("/resumes/ml_engineer_A/download").status_code == 401
    resumes.post("/login", data={"password": "pw"})
    assert resumes.get("/resumes/ml_engineer_A/download").status_code == 200


def test_turso_cursor_decodes_blob():
    from src.turso_client import TursoCursor
    cur = TursoCursor({"cols": [{"name": "pdf"}], "rows": [[{"type": "blob", "base64": "JVBERi0"}]]})  # unpadded, as Hrana sends it
    assert cur.fetchall()[0]["pdf"] == b"%PDF-"
