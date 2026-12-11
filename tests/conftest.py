import os
import sys
from pathlib import Path

# Keep tests offline: blank these before src.config runs load_dotenv()
# (load_dotenv never overrides a variable that is already set).
for _key in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "GROQ_API_KEY"):
    os.environ[_key] = ""

sys.path.insert(0, str(Path(__file__).parent.parent))
