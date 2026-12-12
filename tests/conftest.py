import os
import sys
from pathlib import Path

# Keep tests offline: blank these before src.config runs load_dotenv()
# (load_dotenv never overrides a variable that is already set).
for _key in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "GROQ_API_KEY"):
    os.environ[_key] = ""

sys.path.insert(0, str(Path(__file__).parent.parent))


def pytest_configure(config):
    config.addinivalue_line("markers", "live: hits real LLM providers (set RUN_LIVE=1)")


def pytest_collection_modifyitems(config, items):
    import pytest
    if not os.environ.get("RUN_LIVE"):
        skip = pytest.mark.skip(reason="live test: set RUN_LIVE=1")
        for item in items:
            if "live" in item.keywords:
                item.add_marker(skip)
