"""Offline tests for the applier: local Greenhouse/Lever-like fixtures, no network, nothing real is submitted."""

import http.server
import json
import re
import threading
from functools import partial
from pathlib import Path

import pytest

from src.db_client import DBClient

FIX = Path(__file__).parent / "fixtures" / "apply"
POSTS: list[str] = []


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_POST(self):
        POSTS.append(self.path)
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
        self.wfile.write(b"<html><body>Thank you, your application has been submitted</body></html>")

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(FIX)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


@pytest.fixture
def env(tmp_path, monkeypatch, server):
    import src.applier.apply as apply_pkg
    from src.applier.apply import forms
    monkeypatch.setattr("src.applier.db.DBClient", lambda: DBClient(tmp_path / "t.db"))
    monkeypatch.setenv("APPLIER_HEADLESS", "1")
    monkeypatch.setenv("APPLIER_PROFILE_DIR", str(tmp_path / "chrome"))
    monkeypatch.setattr(apply_pkg, "draft_answer", lambda lid, q, run_id="": "")  # no LLM in tests
    pdf = tmp_path / "cv.pdf"; pdf.write_bytes(b"%PDF-1.4 test")
    POSTS.clear()
    from src.applier.db import connect
    with connect() as c:
        for lid, page in [("gh", "greenhouse.html"), ("lv", "lever.html"), ("lw", "lever_widgets.html"), ("cap", "captcha.html")]:
            c.execute("INSERT INTO listings (id, title, company, apply_url) VALUES (?,?,?,?)", (lid, "Role", "Acme", f"{server}/{page}"))
        c.execute("INSERT INTO listings (id, title, company, apply_url) VALUES ('li','Role','Acme','https://www.linkedin.com/jobs/view/1')")
        c.commit()
    yield apply_pkg, str(pdf)
    forms.close_browser()


def test_greenhouse_dry_run_captures_all_pages_and_never_submits(env):
    apply, pdf = env
    run_id, qs = apply.dry_run("gh", pdf)
    assert apply.run_status(run_id)["status"] == "dry_run_ready"
    assert POSTS == []
    by = {q.label: q for q in qs}
    for label in ["First Name", "Last Name", "Email", "Phone", "Resume/CV", "How did you hear about this job?",
                  "Are you legally authorised to work in the United Kingdom?", "Why do you want to work at Acme?",
                  "Describe a project you are proud of", "Gender", "What are your salary expectations?"]:
        assert label in by, label
    assert by["First Name"].assumed_answer == "FIRST_NAME" and by["First Name"].source == "profile" and by["First Name"].required
    assert by["How did you hear about this job?"].options == ["LinkedIn", "Company website", "Other"]
    rtw = by["Are you legally authorised to work in the United Kingdom?"]
    assert (rtw.type, rtw.category, rtw.assumed_answer, rtw.needs_review) == ("radio", "rtw", "Yes", True)
    assert by["Gender"].assumed_answer == "Decline to self-identify" and by["Gender"].needs_review
    assert by["What are your salary expectations?"].needs_review
    assert by["Describe a project you are proud of"].page == 2 and by["Resume/CV"].type == "file"


def test_lever_dry_run(env):
    apply, pdf = env
    run_id, qs = apply.dry_run("lv", pdf)
    by = {q.label: q for q in qs}
    assert apply.run_status(run_id)["status"] == "dry_run_ready" and POSTS == []
    assert by["Full name"].assumed_answer == "FIRST_NAME LAST_NAME"
    sp = by["Will you now or in the future require visa sponsorship?"]
    assert (sp.type, sp.options, sp.assumed_answer, sp.needs_review) == ("radio", ["Yes", "No"], "No", True)
    assert "Additional information" in by and by["LinkedIn URL"].assumed_answer.startswith("https://www.linkedin.com")


def test_labels_exclude_widget_text(env):
    apply, pdf = env
    _, qs = apply.dry_run("lw", pdf)
    labels = [q.label for q in qs]
    assert labels[:2] == ["Resume/CV", "Current location"], labels
    assert all(not re.search(r"attach|analyz|no location|loading|success", l, re.I) for l in labels), labels


def test_captcha_needs_user(env):
    apply, pdf = env
    run_id, _ = apply.dry_run("cap", pdf)
    st = apply.run_status(run_id)
    assert st["status"] == "needs_user" and "CAPTCHA" in st["message"] and POSTS == []


def test_linkedin_refused(env):
    apply, pdf = env
    run_id, qs = apply.dry_run("li", pdf)
    assert qs == [] and apply.run_status(run_id)["status"] == "refused"


def test_submit_needs_real_profile_then_submits_and_stores_memory(env, monkeypatch):
    apply, pdf = env
    run_id, qs = apply.dry_run("gh", pdf)
    assert apply.submit(run_id, {}).startswith("error: profile.json missing") and POSTS == []
    from src.applier.apply.profile import load_profile
    monkeypatch.setattr(apply, "load_profile", lambda: (load_profile()[0], True))
    answers = {q.label: q.assumed_answer for q in qs}
    answers["Describe a project you are proud of"] = "A churn model."
    answers["Resume/CV"] = ""
    assert apply.submit(run_id, answers) == "submitted"
    assert POSTS == ["/submit"]
    from src.applier.apply import memory
    assert memory.lookup("Describe a project you are proud of", "custom")[0] == "A churn model."
    assert memory.lookup("Why do you want to work at Acme?", "why_company") is None


def test_memory_exact_fuzzy_and_rules(env):
    from src.applier.apply import memory
    assert memory.store("How many years of Python experience do you have?", "custom", "2", "Acme")
    assert not memory.store("Email", "identity", "x@y.z") and not memory.store("Why us?", "why_company", "because")
    assert memory.lookup("how many years of python experience do you have", "custom") == ("2", 1.0)
    ans, sim = memory.lookup("How many years of Python experience do you have in total?", "custom")
    assert ans == "2" and 0.8 <= sim < 1.0
    assert memory.lookup("Favourite colour?", "custom") is None


def test_writer_rejects_cliches_and_unsupported(monkeypatch):
    from src.applier.apply import writer
    listing = {"company": "Acme", "title": "ML Engineer"}
    facts = [{"fact": "Acme builds forecasting tools", "quote": "forecasting tools", "source_url": "http://x"}]
    drafts = iter(["I am passionate about Acme.", "Acme builds forecasting tools, which fits my churn model project."])
    monkeypatch.setattr(writer.llm, "chat", lambda *a, **k: (next(drafts), "t"))
    monkeypatch.setattr(writer.llm, "chat_json", lambda *a, **k: ({"unsupported": []}, "t"))
    stories = [{"title": "churn model"}]
    assert "passionate" not in writer.write_answer(listing, "Why Acme?", facts, stories)
    # unsupported claim twice -> no answer rather than fabrication
    monkeypatch.setattr(writer.llm, "chat", lambda *a, **k: ("Acme has 5000 staff.", "t"))
    monkeypatch.setattr(writer.llm, "chat_json", lambda *a, **k: ({"unsupported": ["5000 staff"]}, "t"))
    assert writer.write_answer(listing, "Why Acme?", facts, stories) == ""
    assert writer.write_answer(listing, "Why Acme?", [], []) == ""
    assert writer.word_limit("Answer in max 50 words") == 50 and writer.word_limit("Why?") == 120


def test_writer_caches_company_facts_per_run(monkeypatch):
    from src.applier.apply import writer
    calls = []
    monkeypatch.setattr(writer, "company_facts", lambda l: calls.append(1) or [])
    monkeypatch.setattr(writer, "write_answer", lambda *a: "")
    monkeypatch.setattr(writer, "connect", lambda: __import__("contextlib").nullcontext(
        type("C", (), {"execute": lambda self, *a: type("R", (), {"fetchone": lambda s: {"company": "Acme", "id": "x"}})()})()))
    for _ in range(3):
        writer.draft_answer("x", "Why?", "run1")
    writer.draft_answer("x", "Why?", "run2")
    assert len(calls) == 2


def test_relocation_question_is_not_identity():
    from src.applier.apply.profile import categorize
    assert categorize("Are you located in or willing to relocate to this job posting's city?") != "identity"
    assert categorize("City") == "identity"


def test_submit_refused_unless_dry_run_ready(env):
    apply, pdf = env
    run_id, _ = apply.dry_run("cap", pdf)  # captcha page -> needs_user
    assert apply.run_status(run_id)["status"] == "needs_user"
    assert apply.submit(run_id, {}).startswith("error") and POSTS == []
