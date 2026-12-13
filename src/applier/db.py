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
    # original resume PDFs (BLOB) for the dashboard; contain contact details: never log, never send to an LLM
    "CREATE TABLE IF NOT EXISTS resume_files (resume_id TEXT PRIMARY KEY, filename TEXT, pdf BLOB, uploaded_at TEXT)",
    # C: applier + memory
    """CREATE TABLE IF NOT EXISTS apply_runs (
        run_id TEXT PRIMARY KEY, listing_id TEXT, resume_id TEXT, status TEXT,
        questions TEXT, created_at TEXT, submitted_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS answer_memory (
        id INTEGER PRIMARY KEY AUTOINCREMENT, question TEXT, category TEXT, answer TEXT,
        company TEXT, embedding TEXT, confirmed_at TEXT)""",
]


_READY: set = set()  # backends whose tables were already created this process (each CREATE is an HTTP call on Turso)


_CLIENTS = {}  # keyed by factory so a patched DBClient gets its own instance; DBClient() runs a CREATE TABLE on construction (an HTTP call on Turso): build it once


def run_batch(conn, stmts):
    """Run [(sql, params), ...]; one round-trip on Turso, sequential on SQLite. Returns cursors."""
    if hasattr(conn, "execute_many"):
        return conn.execute_many(stmts)
    return [conn.execute(q, p) for q, p in stmts]


def connect():
    """Return a DB connection with all applier tables created."""
    client = _CLIENTS.get(DBClient) or _CLIENTS.setdefault(DBClient, DBClient())
    conn = client.get_connection()
    key = getattr(conn, "url", None) or str(client.db_path)
    if key not in _READY:
        run_batch(conn, [(stmt, ()) for stmt in SCHEMA])
        _READY.add(key)
    return conn
