import importlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from types import ModuleType


PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_CASES = {
    "start_and_auth_denial",
    "jpg_and_pdf",
    "stale_and_double_draft",
    "edit_and_delete",
    "plan_and_list",
    "llm_fallback",
}


def _smoke_module() -> ModuleType:
    spec = importlib.util.find_spec("scripts.offline_smoke")
    assert spec is not None, "offline staging smoke harness is not implemented"
    return importlib.import_module("scripts.offline_smoke")


def test_offline_smoke_harness_declares_the_required_matrix_and_safe_environment(
    tmp_path: Path,
) -> None:
    smoke = _smoke_module()

    assert set(smoke.SMOKE_CASES) == EXPECTED_CASES
    assert all(smoke.SMOKE_CASES[name] for name in EXPECTED_CASES)

    environment = smoke.safe_test_environment(tmp_path)
    assert environment["BOT_TOKEN"] == "offline-smoke-token"
    assert environment["OWNER_TELEGRAM_USER_ID"] == "1"
    assert environment["ALLOWED_TELEGRAM_USER_IDS"] == "1,2"
    assert environment["USE_LLM_PARSER"] == "false"
    assert environment["OPENAI_API_KEY"] == ""
    env_file = Path(environment["FOODBOT_ENV_FILE"])
    assert env_file.parent == tmp_path
    assert not env_file.exists()


def test_offline_smoke_list_is_machine_readable_and_does_not_execute_tests() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "scripts.offline_smoke", "--list"],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert set(json.loads(result.stdout)) == EXPECTED_CASES
    assert "pytest" not in result.stderr.lower()
