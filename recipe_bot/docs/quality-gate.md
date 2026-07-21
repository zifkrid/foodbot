# Reproducible quality gate

The supported verification interpreter is Python 3.11. The committed
`requirements.lock` contains the complete runtime and quality-tool graph with
hashes for Linux and Windows distributions. Runtime-only direct dependencies
live in `requirements.in`; quality tools live in `requirements-dev.in`.
`requirements-runtime.lock` is the hash-verified runtime graph installed by the
container. `requirements.lock` adds the development and gate tools. The release
image also pins the official `python:3.11-slim` multi-architecture manifest by
its registry-provided SHA-256 digest.

Regenerate both committed dependency outputs from the project directory with a
clean environment and uv 0.8.22. The explicit target and universal resolver are
what make the result independent of the regeneration host:

```text
python -m pip install uv==0.8.22
python -m uv pip compile --python-version 3.11 --universal --no-header --output-file requirements.txt requirements.in
python -m uv pip compile --python-version 3.11 --universal --generate-hashes --no-header --output-file requirements-runtime.lock requirements.in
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

Run the committed script from `recipe_bot`. It sets the env-file override before
the first native check, uses a GUID-named disposable environment/database/cache,
throws immediately on every non-zero native exit, and removes disposable state
in `finally`. It never reads the project's real `.env`:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\quality_gate.ps1
```

Python 3.11, Tesseract, Poppler, and Docker Desktop are prerequisites. The
script builds with `docker-compose.quality.yml` and an explicit empty Compose
env file so Docker Compose also cannot load the project's `.env`.

CI runs all of the above on Linux/Python 3.11 and additionally generates a
CycloneDX image SBOM and rejects every HIGH or CRITICAL image finding, whether
or not a fix is available. Trivy runs through the SHA-pinned official v0.36.0
action with Trivy v0.70.0; no mutable scanner image tag is executed.
