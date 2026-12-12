import json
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
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    return dash.app.test_client()


def test_list_hides_reject_by_default(client):
    html = client.get("/jobs").get_data(as_text=True)
    assert "ML Engineer" in html and "3h ago" in html and "85" in html and "high chance" in html
    assert "Rejected Role" not in html and "needs sponsorship" in html
    assert "Rejected Role" in client.get("/jobs?rejected=1").get_data(as_text=True)


def test_empty_state(client, monkeypatch):
    monkeypatch.setattr(dash, "_rows", lambda *a, **k: [])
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
    assert client.get("/jobs", headers={"Authorization": "Basic " + __import__("base64").b64encode(b"u:pw").decode()}).status_code == 200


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
    r = client.post("/api/jobs/L1/score")
    assert r.status_code == 500 and "Traceback" not in r.get_data(as_text=True)
