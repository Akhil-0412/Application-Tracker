"""Flask Dashboard for Application Tracker.

Run with: python -m dashboard.app
Or: python dashboard/app.py
"""

import hashlib
import hmac
import os
import sys
from datetime import timedelta
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

import io

from flask import Flask, Response, jsonify, redirect, render_template, request, send_file, session, url_for
from src.db_client import DBClient
from src.junk_filter import JunkFilter
from src.status_tracker import StatusTracker
from src.thread_store import ThreadStore
from src.correlation_engine import CorrelationEngine
from src.ai_classifier import AIClassifier

app = Flask(
    __name__,
    template_folder=str(Path(__file__).parent / "templates"),
    static_folder=str(Path(__file__).parent / "static"),
    static_url_path="/static"
)
# Signs the login cookie. The Turso token keeps it unguessable; changing the password signs everyone out.
app.secret_key = hashlib.sha256(
    f"login:{os.environ.get('DASHBOARD_PASSWORD')}:{os.environ.get('TURSO_AUTH_TOKEN')}".encode()
).digest()
app.config.update(
    SESSION_COOKIE_SECURE=bool(os.environ.get("VERCEL")),  # local runs use plain http
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)


@app.before_request
def require_password():
    """Show the password page on every route until signed in, when DASHBOARD_PASSWORD is set."""
    if not os.environ.get("DASHBOARD_PASSWORD") or session.get("signed_in") or request.endpoint in ("login", "static"):
        return None
    if request.path.startswith("/api/"):
        return jsonify({"error": "Signed out. Reload the page to sign in."}), 401
    return render_template("login.html"), 401


@app.route("/login", methods=["GET", "POST"])
def login():
    """Password-only sign in; the cookie lasts 30 days."""
    password = os.environ.get("DASHBOARD_PASSWORD")
    if not password or session.get("signed_in"):
        return redirect(url_for("index"))
    if request.method == "GET":
        return render_template("login.html")
    if not hmac.compare_digest(request.form.get("password", "").encode(), password.encode()):
        return render_template("login.html", error="That password isn't right. Try again."), 401
    session.permanent = True
    session["signed_in"] = True
    return redirect(url_for("index"))

# Initialize clients once
db = None
tracker = None
classifier_global = None


def get_clients():
    """Lazy initialization of clients."""
    global db, tracker, classifier_global
    if db is None:
        db = DBClient()
        classifier_global = AIClassifier()
        thread_store = ThreadStore(db)
        correlation_engine = CorrelationEngine(
            db_client=db,
            thread_store=thread_store,
            ai_classifier=classifier_global,
        )
        tracker = StatusTracker(
            db_client=db,
            correlation_engine=correlation_engine,
            thread_store=thread_store,
        )
    return db, tracker


@app.route("/")
def index():
    """Dashboard home page."""
    return render_template("index.html")


@app.route("/api/applications")
def api_applications():
    """API endpoint for applications data."""
    db, _ = get_clients()
    applications = db.get_all_applications()
    return jsonify(applications)


@app.route("/api/stats")
def api_stats():
    """API endpoint for statistics."""
    _, tracker = get_clients()
    stats = tracker.get_statistics()
    return jsonify(stats)


@app.route("/api/email/<thread_id>")
def api_email_html(thread_id):
    """API endpoint to get the HTML content of an email thread."""
    try:
        from src.gmail_client import GmailClient
        gmail = GmailClient()
        html_content = gmail.get_thread_html(thread_id)
        return html_content
    except Exception as e:
        import traceback
        error_details = traceback.format_exc()
        return f"<h3>Error Initializing Gmail Client</h3><pre>{error_details}</pre>", 500


@app.route("/api/applications/<int:row_index>/status", methods=["POST"])
def api_update_status(row_index):
    """API endpoint to manually override application status."""
    data = request.json
    new_status = data.get("status")
    if not new_status:
        return jsonify({"error": "Missing status"}), 400
        
    db, _ = get_clients()
    app_data = request.json
    
    from datetime import datetime
    now = datetime.now()
    
    success, msg = db.update_application(
        row_index=row_index, # this is now db_id
        status=new_status,
        last_updated=now.isoformat(timespec='seconds')
    )
    
    if success:
        return jsonify({"success": True, "message": msg})
    else:
        return jsonify({"error": msg}), 500


@app.route("/api/applications/<int:row_index>/junk", methods=["POST"])
def api_junk_application(row_index):
    """API endpoint to mark an application as junk and delete it from sheets."""
    data = request.json
    thread_id = data.get("thread_id", "")
    sender_email = data.get("sender_email", "")
    
    # 1. Add to Junk Memory
    if thread_id or sender_email:
        JunkFilter.add_junk(thread_id, sender_email)
        
    # 2. Completely delete the row from Google Sheet
    try:
        db, _ = get_clients()
        db.delete_application(row_index)
    except Exception as e:
        print(f"Failed to delete junk row {row_index}: {e}")
        
    return jsonify({"success": True, "message": "Marked as junk and completely removed from sheet"})


@app.route("/api/refresh")
def api_refresh():
    """Trigger a manual refresh (fetch new emails)."""
    from src.gmail_client import GmailClient
    from datetime import datetime, timedelta
    
    db, tracker = get_clients()
    gmail = GmailClient()
    classifier = classifier_global or AIClassifier()
    
    # Fetch emails from last 24 hours
    emails = gmail.get_messages(days_back=1)
    existing_apps = db.get_all_applications()
    processed = 0
    
    for email in emails:
        if not email:
            continue
        try:
            result = classifier.classify(email, existing_apps=existing_apps)
            updated, reason = tracker.process_classification(
                result=result,
                email_date=email.get("date", datetime.now()),
                email_subject=email.get("subject", ""),
                detection_reason=email.get("detection_reason", ""),
                email=email,
            )
            if updated:
                processed += 1
        except Exception:
            continue
    
    return jsonify({"processed": processed, "status": "ok"})


# ---------------------------------------------------------------------------
# Jobs (applier): listings, match results, dry-run answers
# ---------------------------------------------------------------------------
import json
import re
from urllib.parse import urlparse
import time
from datetime import datetime, timezone

ALWAYS_REVIEW = {"rtw", "sponsorship", "salary", "eeo"}
HEADING_RE = re.compile(
    r"^\s*(?:#+\s*)?((?:about|responsibilities|what you|requirements|qualifications|"
    r"essential|desirable|nice to have|benefits|who you|the role|skills|key |your )[^\n]{0,60}?):?\s*$",
    re.I,
)


from src.applier.models import answer_keys


def _conn():
    from src.applier.db import connect
    return connect()


def _rows(sql, params=()):
    conn = _conn()
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _batch(stmts):
    """Run several read statements on one connection (one HTTP request on Turso). Returns a list of row-dict lists."""
    from src.applier.db import run_batch
    conn = _conn()
    try:
        return [[dict(r) for r in cur.fetchall()] for cur in run_batch(conn, stmts)]
    finally:
        try:
            conn.close()
        except Exception:
            pass


_CACHE = {}  # shortcut: per-process only, so other workers see changes after the TTL; fine for one dashboard
CACHE_TTL = 30


def invalidate_cache():
    _CACHE.clear()


def _write(sql, params=()):
    invalidate_cache()
    conn = _conn()
    try:
        conn.execute(sql, params)
        conn.commit()
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _json(text, default):
    try:
        return json.loads(text) if text else default
    except (TypeError, ValueError):
        return default


def _since(iso):
    """Seconds since an ISO time (naive = UTC), or None if unparseable."""
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    return int((datetime.now(timezone.utc) - t).total_seconds())


def _ago(iso):
    secs = _since(iso)
    if secs is None:
        return "unknown"
    if secs < 90:
        return "just now"
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if secs >= size:
            return f"{secs // size}{unit} ago"


def jd_sections(text):
    """Split a JD on common headings; fall back to paragraphs. Returns [(heading|None, [paragraphs])]."""
    out = [[None, []]]
    for block in re.split(r"\n\s*\n", text or ""):
        lines = block.strip().splitlines()
        if lines and HEADING_RE.match(lines[0]):
            out.append([HEADING_RE.match(lines[0]).group(1).strip(), []])
            lines = lines[1:]
        if lines:
            out[-1][1].append("\n".join(lines).strip())
    return [(h, ps) for h, ps in out if ps or h]


_SITE_NAMES = {"linkedin": "LinkedIn", "targetjobs": "TargetJobs", "cv-library": "CV-Library", "ashby": "Ashby",
               "greenhouse": "Greenhouse", "lever": "Lever", "workable": "Workable", "reed": "Reed", "adzuna": "Adzuna"}


def _site(row):
    """(display name, domain for the favicon): the ATS for direct postings, else the job board from the URL."""
    host = (urlparse(str(row.get("apply_url") or "")).hostname or "").lower()
    parts = host.split(".")
    name = parts[-3] if len(parts) >= 3 and parts[-2] in ("co", "ac", "org", "gov") else parts[-2] if len(parts) >= 2 else host
    if row.get("ats") not in (None, "", "other"):
        name = row["ats"]
    return _SITE_NAMES.get(name, name.capitalize()), host


def _listing(row):
    row["site"], row["site_host"] = _site(row)
    row["gate_reasons"] = _json(row.get("gate_reasons"), [])
    row["ago"] = _ago(row.get("posted_at"))
    row["url_ok"] = str(row.get("apply_url") or "").lower().startswith(("http://", "https://"))  # untrusted: no javascript: links
    return row


# Posted-age groups, computed per request so listings move to older groups by themselves.
AGE_GROUPS = ((1, "Under 1 hour"), (4, "1–4 hours"), (8, "4–8 hours"), (12, "8–12 hours"), (24, "12–24 hours"))


def _age_group(iso):
    secs = _since(iso)
    if secs is None:
        return "Date unknown"
    return next((label for hours, label in AGE_GROUPS if secs < hours * 3600), "Over 1 day")


JOB_TABS = (("strong", "80%+"), ("below", "Below 80%"), ("unscored", "Not scored"), ("rejected", "Rejected"))
STRONG = 80


def _tab(l):
    if l["gate"] == "reject":
        return "rejected"
    if not l["best"]:
        return "unscored"
    return "strong" if l["best"]["score"] >= STRONG else "below"


@app.route("/jobs")
def jobs():
    tab = request.args.get("tab") if request.args.get("tab") in dict(JOB_TABS) else "strong"
    site = request.args.get("site", "")
    hit = _CACHE.get("jobs")
    if not hit or time.monotonic() - hit[0] > CACHE_TTL:
        hit = _CACHE["jobs"] = (time.monotonic(), _batch([
            ("SELECT * FROM listings ORDER BY COALESCE(posted_at, found_at) DESC", ()),
            ("SELECT listing_id, resume_id, score, data FROM match_results", ())]))
    listing_rows, match_rows = hit[1]
    listings = [_listing(dict(r)) for r in listing_rows]  # copy: _listing mutates
    best = {}
    for r in match_rows:
        if r["score"] is not None and r["score"] > best.get(r["listing_id"], {}).get("score", -1):
            best[r["listing_id"]] = {**_json(r["data"], {}), "score": r["score"], "resume_id": r["resume_id"]}
    for l in listings:
        l["best"] = best.get(l["id"])
    listings.sort(key=lambda l: -l["best"]["score"] if l["best"] else 1)  # stable: newest posted first within ties; unscored last
    counts = {t: sum(_tab(l) == t for l in listings) for t, _ in JOB_TABS}
    in_tab = [l for l in listings if _tab(l) == tab]
    sites = {}
    for l in in_tab:
        sites.setdefault(l["site"], [l["site_host"], 0])[1] += 1
    shown = [l for l in in_tab if not site or l["site"] == site]
    groups = {label: [] for label in [g for _, g in AGE_GROUPS] + ["Over 1 day", "Date unknown"]}
    for l in shown:  # keeps the score order inside each group
        groups[_age_group(l.get("posted_at"))].append(l)
    return render_template("jobs.html", listings=shown, groups=[(g, ls) for g, ls in groups.items() if ls],
                           tabs=JOB_TABS, tab=tab, counts=counts,
                           sites=sorted(sites.items(), key=lambda kv: -kv[1][1]), site=site)


@app.route("/jobs/<listing_id>")
def job_detail(listing_id):
    rows, match_rows, runs = _batch([
        ("SELECT * FROM listings WHERE id = ?", (listing_id,)),
        ("SELECT data FROM match_results WHERE listing_id = ?", (listing_id,)),
        ("SELECT * FROM apply_runs WHERE listing_id = ? ORDER BY created_at DESC LIMIT 1", (listing_id,))])
    if not rows:
        return render_template("job_detail.html", listing=None), 404
    listing = _listing(rows[0])
    matches = sorted((_json(r["data"], {}) for r in match_rows), key=lambda m: -(m.get("score") or 0))
    run = runs[0] if runs else None
    questions, status = [], {"status": "none", "message": ""}
    if run:
        saved = _json(run["questions"], {})  # {"message": str, "items": [FormQuestion]} written by the applier
        questions = saved.get("items", []) if isinstance(saved, dict) else []
        status = {"status": run["status"], "message": saved.get("message", "") if isinstance(saved, dict) else ""}
        try:  # same source of truth as the applier; fall back to the row if playwright is not installed here
            from src.applier.apply import run_status
            live = run_status(run["run_id"])
            status = live if live["status"] != "unknown" else status
        except ImportError:
            pass
        for key, q in zip(answer_keys(questions), questions):
            q["key"] = key
    return render_template(
        "job_detail.html", listing=listing, sections=jd_sections(listing.get("description")),
        matches=matches, run=run, questions=questions, run_state=status, always_review=ALWAYS_REVIEW)


RESUME_TRACKS = (("ai_engineer", "AI engineer"), ("ml_engineer", "ML engineer"), ("data_science", "Data science"), ("blend", "Blend"))


@app.route("/resumes")
def resumes():
    """CV PDFs by track. Lists metadata only: the pdf blob is read by the download route alone."""
    unavailable = False
    try:
        rows = _rows("SELECT resume_id, filename, uploaded_at FROM resume_files ORDER BY resume_id")
    except Exception as e:  # table not created yet, or the DB is down: show an empty state, not a 500
        print(f"resume list failed: {type(e).__name__}")
        rows, unavailable = [], True
    labels = dict(RESUME_TRACKS)
    by_track = {}
    for r in rows:
        track, _, variant = str(r["resume_id"]).rpartition("_")
        r["variant"] = variant or r["resume_id"]
        r["uploaded"] = (r.get("uploaded_at") or "")[:10]
        by_track.setdefault(track, []).append(r)
    order = [t for t, _ in RESUME_TRACKS if t in by_track] + [t for t in by_track if t not in labels]
    groups = [(labels.get(t) or t.replace("_", " ").capitalize() or "Other", by_track[t]) for t in order]
    return render_template("resumes.html", groups=groups, total=len(rows), unavailable=unavailable and not rows, nav_key="resumes")


@app.route("/resumes/<resume_id>/download")
def resume_download(resume_id):
    try:
        rows = _rows("SELECT filename, pdf FROM resume_files WHERE resume_id = ?", (resume_id,))
    except Exception as e:  # never log the row: it holds the pdf bytes
        print(f"resume download failed: {type(e).__name__}")
        rows = []
    pdf = rows[0]["pdf"] if rows else None
    if not isinstance(pdf, (bytes, bytearray)) or not pdf:
        return Response("Resume not found", 404)
    resp = send_file(io.BytesIO(pdf), mimetype="application/pdf", as_attachment=True,
                     download_name=rows[0]["filename"] or f"{resume_id}.pdf", max_age=0)
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


def _unavailable(module):
    return jsonify({"error": f"Not available yet: {module} is not built"}), 501


def _call(module, fn):
    """Run fn() (which lazily imports `module`); map ImportError to 501 and other errors to 500."""
    try:
        return jsonify(fn())
    except ImportError:
        return _unavailable(module)
    except Exception as e:
        print(f"{module} call failed: {e!r}")
        return jsonify({"error": f"Request failed: {type(e).__name__}"}), 500


import threading as _threading
_SCORE_LOCK = _threading.Lock()
_SCORE_JOBS: dict = {}  # listing_id -> {"status": running|done|error, "count": int, "error": str}; one thread per listing


@app.route("/api/jobs/<listing_id>/score", methods=["POST"])
def api_job_score(listing_id):
    """Enqueue scoring in a background thread (it takes a minute or more); poll GET for status."""
    def go():
        from src.applier.match import score_listing  # ImportError -> 501, as before
        import threading
        with _SCORE_LOCK:
            start = _SCORE_JOBS.get(listing_id, {}).get("status") != "running"
            if start:
                _SCORE_JOBS[listing_id] = {"status": "running"}
        if start:

            def work():
                try:
                    n = len(score_listing(listing_id))
                    _SCORE_JOBS[listing_id] = {"status": "done", "count": n}
                except Exception as e:
                    print(f"score failed: {e!r}")
                    _SCORE_JOBS[listing_id] = {"status": "error", "error": f"Scoring failed: {type(e).__name__}"}
                invalidate_cache()
            threading.Thread(target=work, daemon=True).start()
        return _SCORE_JOBS[listing_id]
    return _call("src.applier.match", go)


@app.route("/api/jobs/<listing_id>/score", methods=["GET"])
def api_job_score_status(listing_id):
    return jsonify(_SCORE_JOBS.get(listing_id, {"status": "idle"}))


@app.route("/api/jobs/<listing_id>/dry-run", methods=["POST"])
def api_job_dry_run(listing_id):
    resume_id = (request.get_json(silent=True) or {}).get("resume_id")
    if not resume_id:
        return jsonify({"error": "Choose a resume first"}), 400

    def go():
        from src.applier.apply import dry_run
        run_id, qs = dry_run(listing_id, resume_id)
        from src.applier.apply import run_status
        return {"run_id": run_id, "questions": [q.model_dump() for q in qs], **run_status(run_id)}
    return _call("src.applier.apply", go)


@app.route("/api/jobs/<listing_id>/answers", methods=["POST"])
def api_job_answers(listing_id):
    body = request.get_json(silent=True) or {}
    run_id, answers = body.get("run_id"), body.get("answers")
    if not run_id or not isinstance(answers, dict):
        return jsonify({"error": "run_id and answers are required"}), 400
    try:
        runs = _rows("SELECT questions FROM apply_runs WHERE run_id = ? AND listing_id = ?", (run_id, listing_id))
        if not runs:
            return jsonify({"error": "Unknown dry run"}), 404
        saved = _json(runs[0]["questions"], {})
        qs = saved.get("items", []) if isinstance(saved, dict) else []
        for key, q in zip(answer_keys(qs), qs):
            if key in answers:
                q["assumed_answer"] = str(answers[key])
        _write("UPDATE apply_runs SET questions = ? WHERE run_id = ?", (json.dumps(saved), run_id))
        return jsonify({"saved": len(qs)})
    except Exception as e:
        print(f"answers save failed: {e!r}")
        return jsonify({"error": "Could not save answers"}), 500


@app.route("/api/jobs/<listing_id>/submit", methods=["POST"])
def api_job_submit(listing_id):
    body = request.get_json(silent=True) or {}
    if body.get("confirmed") is not True:
        return jsonify({"error": "Confirm that you reviewed every answer before submitting"}), 400
    run_id, answers = body.get("run_id"), body.get("answers")
    if not run_id or not isinstance(answers, dict):
        return jsonify({"error": "run_id and answers are required"}), 400

    def go():
        from src.applier.apply import submit
        return {"status": submit(run_id, {str(k): str(v) for k, v in answers.items()})}
    return _call("src.applier.apply", go)


if __name__ == "__main__":
    print("\n" + "=" * 50)
    print("APPLICATION TRACKER DASHBOARD")
    print("=" * 50)
    print("\nStarting server at http://localhost:5000")
    print("Press Ctrl+C to stop\n")
    
    app.run(debug=True, host="0.0.0.0", port=5000)
