import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("BOT_TOKEN", "test-token")
os.environ.setdefault("OWNER_TELEGRAM_USER_ID", "1")
os.environ.setdefault("ALLOWED_TELEGRAM_USER_IDS", "1,2")
