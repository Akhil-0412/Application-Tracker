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
