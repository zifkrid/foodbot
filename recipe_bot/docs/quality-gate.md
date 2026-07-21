# Reproducible quality gate

The supported verification interpreter is Python 3.11. The committed
`requirements.lock` contains the complete runtime and quality-tool graph with
hashes for Linux and Windows distributions. Runtime-only direct dependencies
live in `requirements.in`; quality tools live in `requirements-dev.in`.
`requirements.txt` is the pinned production graph used by the container.

Regenerate both committed dependency outputs from the project directory with a
clean environment and uv 0.8.22. The explicit target and universal resolver are
what make the result independent of the regeneration host:

```text
python -m pip install uv==0.8.22
python -m uv pip compile --python-version 3.11 --universal --no-header --output-file requirements.txt requirements.in
python -m uv pip compile --python-version 3.11 --universal --generate-hashes --no-header --output-file requirements.lock requirements-dev.in
```

Review dependency changes and run the entire gate whenever either input changes.

Mypy starts with a file-level debt baseline recorded explicitly in
`pyproject.toml`. It checks every file not named there, including every new file;
the exclusion set cannot grow without a reviewed configuration change. The
initial exclusions are concentrated in aiogram callback typing, platform-only
OCR/process APIs, and tests that deliberately use lightweight protocol fakes.
This avoids global error-code suppressions while giving the project a monotonic
path toward full coverage: fixes remove entries from the list.

## Windows PowerShell

Run these commands from `recipe_bot`. They use disposable paths and do not need,
or read, the project's real `.env` during pytest collection:

```powershell
py -3.11 -m venv .venv-quality
.\.venv-quality\Scripts\python.exe -m pip install --require-hashes -r requirements.lock

$python = ".\.venv-quality\Scripts\python.exe"
& $python -m compileall -q app tests
& $python -m ruff check app tests
& $python -m mypy app tests
& $python scripts/check_mypy_baseline.py
& $python -m pytest -m "unit or integration" --cov=app --cov-report=term-missing -q
& $python -m coverage report --include="app/config.py" --fail-under=70
& $python -m coverage report --include="app/services/auth_service.py" --fail-under=50
& $python -m coverage report --include="app/services/file_storage.py" --fail-under=80
& $python -m coverage report --include="app/services/upload_policy.py" --fail-under=84
& $python -m coverage report --include="app/utils/process_lock.py" --fail-under=75
& $python -m pytest -m "handlers or (contract and not ocr_tools)" -q

$qualityRoot = Join-Path $env:TEMP "foodbot-quality-$PID"
New-Item -ItemType Directory -Force $qualityRoot | Out-Null
$env:BOT_TOKEN = "test-token"
$env:OWNER_TELEGRAM_USER_ID = "1"
$env:ALLOWED_TELEGRAM_USER_IDS = "1,2"
$env:DATABASE_URL = "sqlite+aiosqlite:///$($qualityRoot.Replace('\', '/'))/alembic.db"
$env:UPLOAD_DIR = Join-Path $qualityRoot "uploads"
$env:USE_LLM_PARSER = "false"
$env:OPENAI_API_KEY = ""
& $python -m alembic upgrade head
& $python -m alembic check
& $python -m pip_audit --require-hashes -r requirements.lock
Remove-Item -Recurse -Force $qualityRoot
```

Run the tool-backed OCR contracts only on a machine with Tesseract and Poppler:

```powershell
& $python -m pytest -m ocr_tools -q
```

Docker Desktop is also required for the final local container check:

```powershell
docker compose build
```

CI runs all of the above on Linux/Python 3.11 and additionally generates a
CycloneDX image SBOM and rejects unfixed high/critical image findings with Trivy.
