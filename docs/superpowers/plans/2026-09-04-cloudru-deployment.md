# Cloud.ru Deployment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make FoodBot deployable through a persistent Cloud.ru bastion onto a private application VM with Managed PostgreSQL, native Object Storage, hybrid OCR/LLM parsing, and equivalent manual and Terraform runbooks.

**Architecture:** A manually bootstrapped, persistent bastion hosts Terraform, state, and SSH access. Terraform provider `cloud.ru/cloudru/cloud` 2.0.2 creates a private app subnet, SNAT, application VM, PostgreSQL, and Object Storage inside the existing bootstrap VPC. The bot keeps SQLite and local files for development while production selects PostgreSQL and S3; local OCR feeds an optional OpenAI-compatible LLM with deterministic fallback.

**Tech Stack:** Python 3.11+, aiogram 3, SQLAlchemy 2 async, Alembic, boto3, Tesseract/Poppler, OpenAI-compatible Responses API, Docker Compose, Terraform 1.6+, Cloud.ru Evolution provider 2.0.2.

**Spec:** `docs/superpowers/specs/2026-09-04-cloudru-deployment-design.md`

## Global Constraints

- One persistent bastion VM, one private application VM, and one PostgreSQL node are sufficient for this interview-demo environment.
- Telegram uses long polling; only the bastion has a public IP, the app accepts SSH through ProxyJump, and application internet traffic uses SNAT.
- The bastion, bootstrap VPC/admin subnet, and versioned state-backup bucket remain outside `terraform destroy`.
- Managed PostgreSQL and the VM use the same project, availability zone, VPC, and private subnet.
- Object Storage uses endpoint `https://s3.cloud.ru`, region `ru-central-1`, private access, and storage class `STANDARD`.
- Local OCR always runs before recipe parsing; LLM parsing is optional and falls back to the local parser on timeout, API failure, or invalid output.
- Telegram, LLM, PostgreSQL, and S3 credentials must not be committed or embedded in cloud-init/Terraform configuration.
- Telegram connectivity bypass mechanisms are out of scope; failed VM preflight blocks rollout and is recorded as a known infrastructure risk.

---

### Task 1: Runtime configuration and S3 storage backend

**Files:**
- Modify: `recipe_bot/app/config.py`
- Modify: `recipe_bot/app/services/file_storage.py`
- Modify: `recipe_bot/requirements.txt`
- Modify: `recipe_bot/.env.example`
- Create: `recipe_bot/tests/test_file_storage.py`
- Modify: `recipe_bot/tests/test_auth.py`

**Interfaces:**
- Produces: `StoredFile(local_path: Path, source_uri: str, temporary: bool)`.
- Produces: `LocalFileStorage.save_from_message(message) -> StoredFile`.
- Produces: `S3FileStorage.save_from_message(message) -> StoredFile` and `create_file_storage(settings)`.
- Produces settings `file_storage_backend`, `s3_endpoint_url`, `s3_region`, `s3_bucket`, `s3_access_key_id`, `s3_secret_access_key`, `s3_object_prefix`, and `openai_timeout_seconds`.

- [ ] **Step 1: Write failing configuration and storage tests**

```python
def test_s3_backend_requires_bucket_and_credentials() -> None:
    with pytest.raises(ValidationError):
        Settings(BOT_TOKEN="token", OWNER_TELEGRAM_USER_ID=1, FILE_STORAGE_BACKEND="s3")


@pytest.mark.asyncio
async def test_s3_storage_uploads_and_returns_private_uri(tmp_path) -> None:
    client = FakeS3Client()
    storage = S3FileStorage(tmp_path, 1024, "bucket", "recipes", client)
    stored = await storage.save_from_message(fake_photo_message(b"image"))
    assert stored.source_uri.startswith("s3://bucket/recipes/")
    assert client.uploads[0][1] == "bucket"
    assert stored.temporary is True
```

- [ ] **Step 2: Run tests and confirm RED**

Run: `python -m pytest tests/test_auth.py tests/test_file_storage.py -q`
Expected: FAIL because S3 settings, `StoredFile`, and `S3FileStorage` do not exist.

- [ ] **Step 3: Implement validated settings and storage factory**

```python
class StoredFile:
    local_path: Path
    source_uri: str
    temporary: bool


def create_file_storage(config: Settings):
    if config.file_storage_backend == "s3":
        return S3FileStorage.from_settings(config)
    return LocalFileStorage(config.upload_dir, config.max_upload_size_bytes)
```

Use a boto3 S3 client configured with `endpoint_url`, `region_name`, explicit access/secret keys, and path-style addressing. Execute blocking `upload_file` with `asyncio.to_thread`. Preserve extension and size validation. S3 files are staged in `tempfile` and marked temporary; local files remain persistent.

- [ ] **Step 4: Run focused and full tests**

Run: `python -m pytest tests/test_auth.py tests/test_file_storage.py -q`
Expected: PASS.

Run: `python -m pytest -q`
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add recipe_bot/app/config.py recipe_bot/app/services/file_storage.py recipe_bot/requirements.txt recipe_bot/.env.example recipe_bot/tests/test_auth.py recipe_bot/tests/test_file_storage.py
git commit -m "feat: add Cloud.ru S3 storage backend"
```

### Task 2: Hybrid OCR/LLM pipeline and temporary-file cleanup

**Files:**
- Create: `recipe_bot/app/services/hybrid_recipe_parser.py`
- Modify: `recipe_bot/app/services/llm_recipe_parser.py`
- Modify: `recipe_bot/app/bot/handlers/upload.py`
- Create: `recipe_bot/tests/test_hybrid_recipe_parser.py`
- Modify: `recipe_bot/tests/test_llm_recipe_parser.py`
- Modify: `recipe_bot/tests/test_ocr_service.py`

**Interfaces:**
- Consumes: `StoredFile` and `create_file_storage(settings)` from Task 1.
- Produces: `ParseOutcome(recipe: ParsedRecipe, warning: str | None)`.
- Produces: `HybridRecipeParser.parse(ocr_text: str) -> ParseOutcome`.
- Produces: `cleanup_stored_files(files: Iterable[StoredFile]) -> None`.

- [ ] **Step 1: Write failing hybrid parser tests**

```python
@pytest.mark.asyncio
async def test_hybrid_parser_uses_llm_when_enabled() -> None:
    service = HybridRecipeParser(local=local, llm=working_llm, enabled=True)
    outcome = await service.parse("ocr")
    assert outcome.recipe.title == "From LLM"
    assert outcome.warning is None


@pytest.mark.asyncio
async def test_hybrid_parser_falls_back_after_timeout() -> None:
    service = HybridRecipeParser(local=local, llm=failing_llm, enabled=True)
    outcome = await service.parse("ocr")
    assert outcome.recipe.title == "From local parser"
    assert "LLM" in outcome.warning
```

- [ ] **Step 2: Run tests and confirm RED**

Run: `python -m pytest tests/test_hybrid_recipe_parser.py tests/test_llm_recipe_parser.py -q`
Expected: FAIL because `HybridRecipeParser`, timeout injection, and parser client injection do not exist.

- [ ] **Step 3: Implement the hybrid service and injectable LLM client**

```python
@dataclass(frozen=True)
class ParseOutcome:
    recipe: ParsedRecipe
    warning: str | None = None


async def parse(self, ocr_text: str) -> ParseOutcome:
    if self.enabled and self.llm is not None:
        try:
            return ParseOutcome(await self.llm.parse(ocr_text))
        except Exception as exc:
            return ParseOutcome(self.local.parse(ocr_text), f"LLM-парсер недоступен: {exc}")
    return ParseOutcome(self.local.parse(ocr_text))
```

Pass `timeout=settings.openai_timeout_seconds` and `base_url=settings.openai_base_url` to `AsyncOpenAI`. Allow a fake client in tests. Keep Pydantic structured-output validation.

- [ ] **Step 4: Integrate storage references and cleanup in upload handler**

Use `stored.local_path` for OCR, store newline-separated `stored.source_uri` values in the draft, and delete only records with `temporary=True` inside `finally`. Preserve all existing user-facing fallback behavior.

- [ ] **Step 5: Verify focused and full tests**

Run: `python -m pytest tests/test_hybrid_recipe_parser.py tests/test_llm_recipe_parser.py tests/test_ocr_service.py -q`
Expected: PASS.

Run: `python -m pytest -q`
Expected: all tests PASS.

- [ ] **Step 6: Commit**

```bash
git add recipe_bot/app/services/hybrid_recipe_parser.py recipe_bot/app/services/llm_recipe_parser.py recipe_bot/app/bot/handlers/upload.py recipe_bot/tests/test_hybrid_recipe_parser.py recipe_bot/tests/test_llm_recipe_parser.py recipe_bot/tests/test_ocr_service.py
git commit -m "feat: add resilient hybrid recipe parsing"
```

### Task 3: PostgreSQL-ready container runtime and connectivity preflight

**Files:**
- Modify: `recipe_bot/requirements.txt`
- Modify: `recipe_bot/docker-compose.yml`
- Modify: `recipe_bot/Dockerfile`
- Create: `recipe_bot/scripts/start.sh`
- Create: `recipe_bot/scripts/preflight.sh`
- Create: `recipe_bot/scripts/backup-terraform-state.sh`
- Create: `recipe_bot/app/healthcheck.py`
- Create: `recipe_bot/tests/test_runtime_files.py`

**Interfaces:**
- Consumes: PostgreSQL URL `postgresql+asyncpg://user:password@host:5432/foodbot`.
- Produces: container command `/app/scripts/start.sh` that runs `alembic upgrade head` then `python -m app.main`.
- Produces: `python -m app.healthcheck` process/startup health command.
- Produces: preflight script for DNS, Telegram `getMe`, PostgreSQL TCP, S3, and optional LLM endpoint checks, run on the private app VM through bastion.
- Produces: state backup script that uploads timestamped state copies from bastion to the bootstrap S3 bucket.

- [ ] **Step 1: Write failing runtime-file assertions**

```python
def test_container_runs_migrations_before_bot() -> None:
    script = Path("scripts/start.sh").read_text()
    assert script.index("alembic upgrade head") < script.index("python -m app.main")


def test_preflight_checks_telegram_before_paid_services() -> None:
    script = Path("scripts/preflight.sh").read_text()
    assert "api.telegram.org" in script
    assert "getMe" in script
    assert "--connect-timeout" in script
```

- [ ] **Step 2: Run and confirm RED**

Run: `python -m pytest tests/test_runtime_files.py -q`
Expected: FAIL because runtime scripts and healthcheck do not exist.

- [ ] **Step 3: Implement runtime scripts and image wiring**

`start.sh` uses `set -eu`, runs migrations, writes `/tmp/foodbot-ready`, and `exec`s the bot. `healthcheck.py` checks that the ready marker exists and PID 1 is alive without calling Telegram. `preflight.sh` reads secrets from environment, uses bounded curl timeouts, and never echoes credentials. `backup-terraform-state.sh` runs only on bastion, verifies its explicit state file and backup bucket arguments, and uses the Cloud.ru S3 endpoint.

- [ ] **Step 4: Add `asyncpg` and Compose healthcheck**

Remove production dependence on local `uploads` volume when S3 is selected, retain `data` for the polling lock, add `healthcheck: ["CMD", "python", "-m", "app.healthcheck"]`, and keep `restart: unless-stopped`.

- [ ] **Step 5: Verify runtime tests and Compose syntax**

Run: `python -m pytest tests/test_runtime_files.py -q`
Expected: PASS.

Run: `docker compose config`
Expected: exit 0 with one `bot` service and no embedded secrets.

Run: `python -m pytest -q`
Expected: all tests PASS.

- [ ] **Step 6: Commit**

```bash
git add recipe_bot/requirements.txt recipe_bot/docker-compose.yml recipe_bot/Dockerfile recipe_bot/scripts recipe_bot/app/healthcheck.py recipe_bot/tests/test_runtime_files.py
git commit -m "feat: prepare PostgreSQL container runtime"
```

### Task 4: Complete Terraform stack for Cloud.ru Evolution

**Files:**
- Create: `recipe_bot/infra/cloudru/versions.tf`
- Create: `recipe_bot/infra/cloudru/variables.tf`
- Create: `recipe_bot/infra/cloudru/main.tf`
- Create: `recipe_bot/infra/cloudru/outputs.tf`
- Create: `recipe_bot/infra/cloudru/cloud-init.yaml.tftpl`
- Create: `recipe_bot/infra/cloudru/terraform.tfvars.example`
- Create: `recipe_bot/infra/cloudru/.gitignore`
- Create: `recipe_bot/tests/test_cloudru_terraform.py`

**Interfaces:**
- Produces Cloud.ru resources: app subnet in an existing VPC, SNAT gateway, security group/rules, boot disk, private interface, private VM, one-node Managed PostgreSQL cluster, and private standard Object Storage bucket.
- Produces safe outputs: VM private IP, SSH ProxyJump command, subnet ID, PostgreSQL connection string marked sensitive, bucket name, and post-apply commands.
- Consumes Cloud.ru provider credentials from supported environment variables and account-specific IDs from `terraform.tfvars`.

- [ ] **Step 1: Write failing Terraform contract tests**

```python
def test_stack_contains_required_cloudru_resources() -> None:
    text = read_all_tf()
    for resource in REQUIRED_RESOURCES:
        assert resource in text


def test_tracked_terraform_has_no_runtime_secrets() -> None:
    text = read_all_tf_and_templates()
    assert "BOT_TOKEN=" not in text
    assert "OPENAI_API_KEY=" not in text
    assert "S3_SECRET_ACCESS_KEY=" not in text
```

- [ ] **Step 2: Run and confirm RED**

Run: `python -m pytest tests/test_cloudru_terraform.py -q`
Expected: FAIL because `infra/cloudru` does not exist.

- [ ] **Step 3: Implement providers, variables, and native resources**

Pin `cloud.ru/cloudru/cloud` to `2.0.2`. Consume an existing `bootstrap_vpc_id`; use `cloudru_evolution_compute_subnet`, `cloudru_evolution_compute_nat_gateway`, security-group resources, boot disk from the supplied Ubuntu image, private interface/VM resources, `cloudru_evolution_postgresql_cluster` with one instance and 14-day backups, and `cloudru_evolution_obs_bucket` with `STANDARD`, private policy, versioning, quota, and incomplete-multipart cleanup.

Do not create application passwords or S3 access keys in Terraform. The runbook creates restricted runtime credentials after apply so they do not enter Terraform state.

- [ ] **Step 4: Implement secret-free cloud-init and outputs**

Cloud-init creates user `deploy`, installs Docker and Git, enables Docker, creates `/opt/foodbot`, and writes `/var/lib/foodbot/bootstrap-ready`. It receives only the SSH public key and repository coordinates. The VM has no public IP. Outputs must not print tokens or secret keys and must generate SSH examples with `ProxyJump` through the configured bastion address.

- [ ] **Step 5: Verify Terraform statically and with Terraform CLI when available**

Run: `python -m pytest tests/test_cloudru_terraform.py -q`
Expected: PASS.

Run: `terraform fmt -check -recursive recipe_bot/infra/cloudru`
Expected: exit 0.

Run: `terraform -chdir=recipe_bot/infra/cloudru init -backend=false`
Expected: provider 2.0.2 installs.

Run: `terraform -chdir=recipe_bot/infra/cloudru validate`
Expected: `Success! The configuration is valid.`

- [ ] **Step 6: Commit**

```bash
git add recipe_bot/infra/cloudru recipe_bot/tests/test_cloudru_terraform.py
git commit -m "feat: add Cloud.ru Terraform stack"
```

### Task 5: Manual and Terraform deployment runbooks

**Files:**
- Create: `recipe_bot/docs/cloudru-platform.md`
- Create: `recipe_bot/docs/cloudru-bastion-bootstrap.md`
- Create: `recipe_bot/docs/cloudru-manual-deployment.md`
- Create: `recipe_bot/docs/cloudru-terraform-deployment.md`
- Create: `recipe_bot/docs/cloudru-demo-checklist.md`
- Modify: `recipe_bot/README.md`
- Create: `recipe_bot/tests/test_cloudru_docs.py`

**Interfaces:**
- Consumes all application settings, scripts, and Terraform outputs from Tasks 1-4.
- Produces two equivalent deployment paths, ordered teardown procedures, and an interview demonstration checklist.

- [ ] **Step 1: Write failing documentation coverage tests**

```python
def test_both_runbooks_include_telegram_gate_and_teardown() -> None:
    for path in RUNBOOKS:
        text = path.read_text(encoding="utf-8")
        assert "getMe" in text
        assert "недоступ" in text.lower()
        assert "удален" in text.lower()


def test_readme_links_both_cloudru_paths() -> None:
    text = Path("README.md").read_text(encoding="utf-8")
    assert "cloudru-manual-deployment.md" in text
    assert "cloudru-terraform-deployment.md" in text
```

- [ ] **Step 2: Run and confirm RED**

Run: `python -m pytest tests/test_cloudru_docs.py -q`
Expected: FAIL because the Cloud.ru runbooks do not exist.

- [ ] **Step 3: Write platform and manual-deployment guides**

Document service selection, cost-oriented sizing, one-time bastion/VPC/admin-subnet/state-bucket bootstrap, private networking, ProxyJump, console steps, the Telegram gate before PostgreSQL creation, S3/API keys, `.env`, migrations, smoke tests, and exact reverse-order teardown that preserves the bootstrap layer. Cite the official Cloud.ru pages used for provider and service behavior.

- [ ] **Step 4: Write Terraform and demonstration guides**

Document cloning and running Terraform on bastion, provider credentials, account-specific IDs, `fmt/init/validate/plan/apply`, immediate state backup, post-apply runtime secret provisioning through ProxyJump, Telegram/S3/PostgreSQL/LLM checks, `destroy`, preserved bootstrap resources, billable leftovers, and a 5-10 minute interview demo sequence.

- [ ] **Step 5: Verify documentation and full repository**

Run: `python -m pytest tests/test_cloudru_docs.py -q`
Expected: PASS.

Run: `python -m pytest -q`
Expected: all tests PASS.

Run: `git grep -nE '(sk-(proj-)?[A-Za-z0-9_-]{20,}|[0-9]{8,12}:[A-Za-z0-9_-]{30,}|BEGIN .*PRIVATE KEY)' -- . ':!docs/superpowers/plans/*'`
Expected: no output.

- [ ] **Step 6: Commit**

```bash
git add recipe_bot/docs recipe_bot/README.md recipe_bot/tests/test_cloudru_docs.py
git commit -m "docs: add Cloud.ru deployment runbooks"
```

### Task 6: Final verification and review

**Files:**
- Modify only files required by verified review findings.

**Interfaces:**
- Consumes the completed branch.
- Produces verification evidence and a review-ready deployment branch.

- [ ] **Step 1: Run complete Python suite**

Run: `python -m pytest -q`
Expected: all tests PASS with zero failures.

- [ ] **Step 2: Run infrastructure and container checks**

Run: `terraform fmt -check -recursive recipe_bot/infra/cloudru`
Expected: exit 0.

Run: `terraform -chdir=recipe_bot/infra/cloudru validate`
Expected: valid configuration, or report provider-install/network limitations explicitly.

Run: `docker compose -f recipe_bot/docker-compose.yml config`
Expected: exit 0.

- [ ] **Step 3: Review branch diff and secret hygiene**

Run: `git diff --check main...HEAD`
Expected: no output.

Run: `git status --short`
Expected: no uncommitted files.

Inspect `git diff --stat main...HEAD` and verify every spec requirement maps to code, Terraform, or a runbook.

- [ ] **Step 4: Request code review and address findings**

Review the branch against the approved spec. Fix every critical or important finding with a failing regression test before changing production code, then rerun Steps 1-3.
