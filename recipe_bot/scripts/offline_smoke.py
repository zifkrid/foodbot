import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from uuid import uuid4


SMOKE_CASES: dict[str, tuple[str, ...]] = {
    "start_and_auth_denial": ("tests/handlers/test_staging_smoke.py",),
    "jpg_and_pdf": (
        "tests/unit/test_upload_policy.py",
        "tests/handlers/test_upload_draft.py::test_saved_download_is_validated_with_telegram_metadata",
    ),
    "stale_and_double_draft": (
        "tests/handlers/test_upload_draft.py::test_stale_edit_callback_preserves_active_draft_context",
        "tests/integration/test_draft_idempotency.py::test_concurrent_double_save_returns_one_recipe_identity",
    ),
    "edit_and_delete": (
        "tests/unit/test_edit_command.py",
        "tests/integration/test_file_lifecycle.py::test_recipe_delete_handler_schedules_managed_source_with_grace",
    ),
    "plan_and_list": (
        "tests/handlers/test_plan_rendering_boundaries.py",
        "tests/unit/test_shopping_list.py",
    ),
    "llm_fallback": (
        "tests/handlers/test_error_mapping.py::test_llm_fallback_warning_is_stable_and_observable",
        "tests/handlers/test_error_mapping.py::test_llm_failure_in_upload_persists_local_fallback_without_cleanup",
        "tests/contract/test_llm_parser.py",
    ),
}


def safe_test_environment(root: Path) -> dict[str, str]:
    """Return a hermetic environment that cannot load the project .env file."""
    environment = os.environ.copy()
    environment.update(
        {
            "BOT_TOKEN": "offline-smoke-token",
            "OWNER_TELEGRAM_USER_ID": "1",
            "ALLOWED_TELEGRAM_USER_IDS": "1,2",
            "DATABASE_URL": (
                "sqlite+aiosqlite:///" + (root / "offline-smoke.db").as_posix()
            ),
            "UPLOAD_DIR": str(root / "uploads"),
            "FOODBOT_ENV_FILE": str(root / "does-not-exist.env"),
            "USE_LLM_PARSER": "false",
            "OPENAI_API_KEY": "",
        }
    )
    return environment


def _pytest_summary(output: str, returncode: int) -> str:
    match = re.search(r"(\d+) passed(?:, \d+ (?:skipped|deselected|warnings?))*", output)
    if match:
        return f"{match.group(1)} passed"
    return "pytest_failed" if returncode else "pytest_completed"


def run_smoke_cases(case_names: list[str]) -> list[dict[str, str | int]]:
    results: list[dict[str, str | int]] = []
    prefix = f"foodbot-offline-smoke-{uuid4().hex}-"
    with tempfile.TemporaryDirectory(prefix=prefix) as temporary:
        root = Path(temporary)
        environment = safe_test_environment(root)
        for index, name in enumerate(case_names):
            command = [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "no:cacheprovider",
                "--basetemp",
                str(root / f"pytest-{index}"),
                "-q",
                *SMOKE_CASES[name],
            ]
            completed = subprocess.run(
                command,
                cwd=Path(__file__).resolve().parents[1],
                env=environment,
                check=False,
                capture_output=True,
                text=True,
            )
            if completed.returncode:
                print(completed.stdout, file=sys.stderr, end="")
                print(completed.stderr, file=sys.stderr, end="")
            results.append(
                {
                    "case": name,
                    "status": "ok" if completed.returncode == 0 else "error",
                    "summary": _pytest_summary(
                        completed.stdout + completed.stderr, completed.returncode
                    ),
                    "returncode": completed.returncode,
                }
            )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the hermetic offline portion of the staging smoke matrix."
    )
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--case", action="append", choices=sorted(SMOKE_CASES))
    args = parser.parse_args()
    if args.list:
        print(json.dumps(sorted(SMOKE_CASES), separators=(",", ":")))
        return 0
    selected = args.case or list(SMOKE_CASES)
    results = run_smoke_cases(selected)
    print(json.dumps(results, separators=(",", ":"), sort_keys=True))
    return 0 if all(item["status"] == "ok" for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
