import sys
import os
from pathlib import Path
from datetime import datetime

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.db_client import DBClient

def test_db_client():
    test_db_path = "test_tracker.db"
    if os.path.exists(test_db_path):
        os.remove(test_db_path)
        
    db = DBClient(db_path=test_db_path)
    
    # 1. Test Add Application
    now = datetime.now()
    success, msg = db.add_application(
        company="TestCorp",
        role="Software Engineer",
        status="Applied",
        applied_date=now,
        email_subject="Test Application",
        timeline='[{"stage": "Applied", "date": "2026-06-25"}]'
    )
    assert success is True, "Failed to add application"
    print("Add Application: PASSED")
    
    # 2. Test Get All Applications
    apps = db.get_all_applications()
    assert len(apps) == 1, "Expected 1 application"
    assert apps[0]["company"] == "TestCorp", "Company name mismatch"
    assert apps[0]["row_index"] == apps[0]["id"], "row_index alias missing"
    db_id = apps[0]["id"]
    print("Get All Applications: PASSED")
    
    # 3. Test Find Application
    found = db.find_application("TestCorp", "Software Engineer")
    assert found is not None, "Failed to find application"
    assert found[0] == db_id, "Find application ID mismatch"
    print("Find Application: PASSED")
    
    # 4. Test Update Application
    success, msg = db.update_application(
        row_index=db_id,
        status="Interview",
        last_updated=now.isoformat()
    )
    assert success is True, "Failed to update application"
    
    # Verify update
    apps = db.get_all_applications()
    assert apps[0]["status"] == "Interview", "Status was not updated"
    print("Update Application: PASSED")
    
    print("All tests passed!")
    
    # Cleanup
    if os.path.exists(test_db_path):
        os.remove(test_db_path)

if __name__ == "__main__":
    test_db_client()


def test_turso_execute_many_is_one_post(monkeypatch):
    from unittest.mock import MagicMock
    from src import turso_client
    ok = {"type": "ok", "response": {"type": "execute", "result": {
        "cols": [{"name": "a"}], "rows": [[{"type": "integer", "value": "7"}]]}}}
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"results": [ok, ok, ok, {"type": "ok", "response": {"type": "close"}}]}
    post = MagicMock(return_value=resp)
    monkeypatch.setattr(turso_client._SESSION, "post", post)
    conn = turso_client.TursoConnection("libsql://x.turso.io", "tok")
    cur = conn.execute_many([("SELECT 1", ()), ("SELECT ?", ("s",)), ("SELECT ?", (None,))])
    assert post.call_count == 1 and len(cur) == 3 and cur[0].fetchone()["a"] == 7
    reqs = post.call_args.kwargs["json"]["requests"]
    assert [r["type"] for r in reqs] == ["execute"] * 3 + ["close"]
    assert reqs[1]["stmt"]["args"] == [{"type": "text", "value": "s"}]


def test_turso_blob_params_and_results_are_real_bytes():
    from src.turso_client import TursoConnection, TursoCursor
    raw = b"%PDF-1.4\x00\xff\xfe"
    arg = TursoConnection._args([raw])[0]
    assert arg["type"] == "blob"
    cur = TursoCursor({"cols": [{"name": "pdf"}], "rows": [[{"type": "blob", "base64": arg["base64"]}]]})
    assert cur.fetchone()[0] == raw
    unpadded = TursoCursor({"cols": [{"name": "pdf"}], "rows": [[{"type": "blob", "base64": arg["base64"].rstrip("=")}]]})
    assert unpadded.fetchone()[0] == raw  # Turso returns base64 without padding
