import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_HERMETIC_ROOT = Path(tempfile.mkdtemp(prefix="foodbot-tests-"))
os.environ["PYTHONPATH"] = os.pathsep.join(
    filter(None, (str(ROOT), os.environ.get("PYTHONPATH")))
)
os.environ.update(
    {
        "BOT_TOKEN": "test-token",
        "OWNER_TELEGRAM_USER_ID": "1",
        "ALLOWED_TELEGRAM_USER_IDS": "1,2",
        "DATABASE_URL": f"sqlite+aiosqlite:///{(_HERMETIC_ROOT / 'test.db').as_posix()}",
        "UPLOAD_DIR": str(_HERMETIC_ROOT / "uploads"),
        "FOODBOT_ENV_FILE": str(_HERMETIC_ROOT / "does-not-exist.env"),
        "OPENAI_API_KEY": "",
        "USE_LLM_PARSER": "false",
    }
)


def pytest_collection_modifyitems(items) -> None:
    """Assign every test its suite marker from the directory layout."""
    for item in items:
        relative = Path(str(item.path)).resolve().relative_to(ROOT / "tests")
        suite = relative.parts[0]
        if suite in {"unit", "integration", "handlers", "contract"}:
            item.add_marker(suite)


def pytest_unconfigure() -> None:
    shutil.rmtree(_HERMETIC_ROOT, ignore_errors=True)
