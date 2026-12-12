"""Resume parser: file -> text -> scrubbed text -> one LLM call -> ResumeProfile. Cached by file hash."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from .. import db
from ..models import ResumeProfile
from .text import ask_json, extract_text, scrub

SYSTEM = """RESUME_PARSE. Extract structured data from the resume text. Copy wording as written; never add anything. Be compact: at most 4 bullets per role or project, each under 20 words.
Return JSON: {"skills": [str], "experience": [{"title","company","start","end","bullets":[str]}],
"projects": [{"name","bullets":[str]}], "education": [{"degree","institution","year"}]}"""


def parse_resume(path: Path, conn) -> ResumeProfile:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    row = conn.execute("SELECT data FROM resumes WHERE resume_id=?", (path.stem,)).fetchone()
    if row:
        data = json.loads(row[0])
        if data.get("sha256") == digest and data.get("scrubbed"):  # older rows held unscrubbed text: re-parse
            return ResumeProfile(**data)
    clean = scrub(extract_text(path))  # only scrubbed text is ever stored (the DB may be remote)
    parsed, _ = ask_json([{"role": "system", "content": SYSTEM}, {"role": "user", "content": clean}])
    profile = ResumeProfile(
        resume_id=path.stem, file_path=str(path), raw_text=clean,
        skills=[str(s) for s in parsed.get("skills", [])],
        experience=parsed.get("experience", []), projects=parsed.get("projects", []),
        education=parsed.get("education", []))
    conn.execute("INSERT OR REPLACE INTO resumes VALUES (?,?,?,?)",
                 (profile.resume_id, profile.file_path,
                  json.dumps({**profile.model_dump(), "sha256": digest, "scrubbed": True}),
                  datetime.now(timezone.utc).isoformat()))
    conn.commit()
    return profile


def parse_resumes(folder) -> list[ResumeProfile]:
    conn = db.connect()
    files = sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in (".pdf", ".docx"))
    return [parse_resume(p, conn) for p in files]
