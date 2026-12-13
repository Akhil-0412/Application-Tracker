"""Applier (owner: C). dry_run -> review -> submit. Never submits without confirmed answers."""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..db import connect
from ..models import FormQuestion, answer_keys
from . import forms, memory
from .profile import ALWAYS_REVIEW, categorize, load_profile, profile_answer
from .writer import draft_answer

__all__ = ["dry_run", "submit", "draft_answer", "run_status", "close_browser"]
close_browser = forms.close_browser

_now = lambda: datetime.now(timezone.utc).isoformat()  # noqa: E731


def _row(sql: str, *params):
    with connect() as conn:
        return conn.execute(sql, params).fetchone()


def _save(run_id: str, status: str, message: str = "", questions: list | None = None, **extra):
    with connect() as conn:
        if questions is None:  # keep the saved items, update the message only
            old = conn.execute("SELECT questions FROM apply_runs WHERE run_id = ?", (run_id,)).fetchone()
            questions = json.loads((old["questions"] if old else None) or "{}").get("items", [])
        conn.execute("UPDATE apply_runs SET questions = ? WHERE run_id = ?", (json.dumps({"message": message, "items": questions}), run_id))
        conn.execute("UPDATE apply_runs SET status = ?, submitted_at = COALESCE(?, submitted_at) WHERE run_id = ?",
                     (status, _now() if status == "submitted" else None, run_id))
        conn.commit()


def _resume_path(resume_id: str) -> str:
    row = _row("SELECT file_path FROM resumes WHERE resume_id = ?", resume_id)
    path = row["file_path"] if row else resume_id  # allow a direct PDF path
    return str(Path(path).resolve()) if Path(path).exists() else ""


def _resolver(listing: dict, run_id: str):
    profile, _ = load_profile()

    def resolve(fld: dict, page_no: int) -> dict:
        label, qtype, options = fld["label"], fld["type"], fld["options"]
        cat = categorize(label)
        if qtype == "file":
            return dict(answer="", category="custom", source="profile", confidence=0.9, needs_review=False)

        def fit(ans: str) -> str:  # choice fields must answer with an actual option
            return forms.best_option(ans, options) if qtype in ("select", "radio") and options else ans

        if ans := fit(profile_answer(cat, label, qtype, options, profile)):
            return dict(answer=ans, category=cat, source="profile", confidence=0.95 if cat == "identity" else 0.8,
                        needs_review=cat in ALWAYS_REVIEW)
        if hit := memory.lookup(label, cat):
            if ans := fit(hit[0]):
                return dict(answer=ans, category=cat, source="memory", confidence=round(hit[1], 2),
                            needs_review=hit[1] < 1.0 or cat in ALWAYS_REVIEW)
        if qtype in ("text", "textarea") and cat in ("why_company", "custom") and (qtype == "textarea" or cat == "why_company"):
            try:
                if ans := draft_answer(listing["id"], label, run_id):
                    return dict(answer=ans, category=cat, source="llm", confidence=0.5, needs_review=True)
            except Exception:
                pass
        return dict(answer="", category=cat, source="default", confidence=0.0,
                    needs_review=fld["required"] or cat in ALWAYS_REVIEW)
    return resolve


def _question(run_id: str, f: dict) -> FormQuestion:
    return FormQuestion(run_id=run_id, page=f["page"], label=f["label"], type=f["type"], options=f["options"],
                        required=f["required"], category=f["category"], assumed_answer=f["answer"], source=f["source"],
                        confidence=f["confidence"], needs_review=f["needs_review"] or not f["filled"])


def dry_run(listing_id: str, resume_id: str) -> tuple[str, list[FormQuestion]]:
    """Fill the application in a visible browser and stop before Submit. Check run_status(run_id) for needs_user/refused."""
    run_id = uuid.uuid4().hex[:12]
    row = _row("SELECT * FROM listings WHERE id = ?", listing_id)
    with connect() as conn:
        conn.execute("INSERT INTO apply_runs (run_id, listing_id, resume_id, status, questions, created_at) VALUES (?,?,?,?,?,?)",
                     (run_id, listing_id, resume_id, "running", "{}", _now()))
        conn.commit()
    if not row:
        _save(run_id, "error", "listing not found")
        return run_id, []
    listing = dict(row)
    if forms.is_refused(listing["apply_url"]):
        _save(run_id, "refused", "LinkedIn/Indeed are never automated; apply manually")
        return run_id, []
    resume = _resume_path(resume_id)
    if not resume:
        _save(run_id, "error", f"resume file not found for {resume_id}")
        return run_id, []
    try:
        res = forms.on_worker(forms.run_form, listing["apply_url"], run_id, resume, _resolver(listing, run_id))
    except Exception as e:
        _save(run_id, "error", f"browser error: {e}")
        return run_id, []
    qs = [_question(run_id, f) for f in res["fields"]]
    _save(run_id, res["status"], res["message"], [q.model_dump() for q in qs])
    return run_id, qs


def run_status(run_id: str) -> dict:
    row = _row("SELECT status, questions FROM apply_runs WHERE run_id = ?", run_id)
    if not row:
        return {"status": "unknown", "message": ""}
    return {"status": row["status"], "message": json.loads(row["questions"] or "{}").get("message", "")}


def submit(run_id: str, answers: dict[str, str]) -> str:
    """Re-fill with the user's confirmed answers (keyed by models.answer_keys: label, suffixed with page and index if repeated) and click Submit. Returns the status."""
    row = _row("SELECT * FROM apply_runs WHERE run_id = ?", run_id)
    if not row or row["status"] != "dry_run_ready":
        return "error: submit needs a run whose dry run finished (dry_run_ready); this one is unknown, refused, blocked, or already clicked submit"
    listing = dict(_row("SELECT * FROM listings WHERE id = ?", row["listing_id"]) or {})
    saved = json.loads(row["questions"] or "{}").get("items", [])
    _, real = load_profile()
    if not real or not listing:
        return "error: profile.json missing (placeholders must never be submitted)" if not real else "error: listing not found"
    keys = answer_keys(saved)
    unconfirmed = [k for k, q in zip(keys, saved) if q["type"] != "file" and k not in answers
                   and (q["needs_review"] or q["required"] or q["assumed_answer"])]
    if unconfirmed:  # every assumed answer must be explicitly confirmed by the user
        return "error: unconfirmed questions: " + "; ".join(unconfirmed)
    resume = _resume_path(row["resume_id"])

    used: list[str] = []  # key per resolved field, in walk order
    queues: dict[str, list[str]] = {}  # saved keys per label, consumed in form order (same walk as the dry run)
    for k, q in zip(keys, saved):
        queues.setdefault(q["label"], []).append(k)

    def resolve(fld: dict, page_no: int) -> dict:
        q = queues.get(fld["label"])
        key = q.pop(0) if q else fld["label"]
        used.append(key)
        ans = answers.get(key, "")
        return dict(answer=ans, category=categorize(fld["label"]), source="profile", confidence=1.0, needs_review=False)

    try:
        res = forms.on_worker(forms.run_form, listing["apply_url"], run_id, resume, resolve, True)
    except Exception as e:
        _save(run_id, "error", f"browser error: {e}")
        return "error"
    _save(run_id, res["status"], res["message"])
    if res["status"] == "no_confirmation":
        res["message"] += " (a submit was clicked; check your email before retrying)"
    if res["status"] == "submitted":  # only confirmed answers reach memory
        for k, f in zip(used, res["fields"]):
            if f["type"] != "file" and k in answers:
                memory.store(f["label"], categorize(f["label"]), answers[k], listing["company"])
    return res["status"]
