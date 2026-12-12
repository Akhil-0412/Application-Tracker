"""Applier tables. Reuses the tracker's connection (Turso when configured, else local SQLite)."""

from ..db_client import DBClient

SCHEMA = [
    # A: search agent
    """CREATE TABLE IF NOT EXISTS listings (
        id TEXT PRIMARY KEY, title TEXT, company TEXT, location TEXT, apply_url TEXT UNIQUE,
        source TEXT, ats TEXT, posted_at TEXT, description TEXT,
        gate TEXT, gate_reasons TEXT, found_at TEXT, status TEXT DEFAULT 'new')""",
    # B: parsers + judge
    "CREATE TABLE IF NOT EXISTS jd_profiles (listing_id TEXT PRIMARY KEY, data TEXT)",
    "CREATE TABLE IF NOT EXISTS resumes (resume_id TEXT PRIMARY KEY, file_path TEXT, data TEXT, parsed_at TEXT)",
    """CREATE TABLE IF NOT EXISTS match_results (
        listing_id TEXT, resume_id TEXT, score INTEGER, data TEXT, created_at TEXT,
        PRIMARY KEY (listing_id, resume_id))""",
    # C: applier + memory
    """CREATE TABLE IF NOT EXISTS apply_runs (
        run_id TEXT PRIMARY KEY, listing_id TEXT, resume_id TEXT, status TEXT,
        questions TEXT, created_at TEXT, submitted_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS answer_memory (
        id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT, category TEXT, answer TEXT,
        company TEXT, embedding TEXT, confirmed_at TEXT)""",
]


_READY: set = set()  # backends whose tables were already created this process (each CREATE is an HTTP call on Turso)


def connect():
    """Return a DB connection with all applier tables created."""
    client = DBClient()
    conn = client.get_connection()
    key = getattr(conn, "url", None) or str(client.db_path)
    if key not in _READY:
        for stmt in SCHEMA:
            conn.execute(stmt)
        _READY.add(key)
    return conn
