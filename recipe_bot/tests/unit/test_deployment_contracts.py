from pathlib import Path
import re


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_container_runtime_is_unprivileged_bounded_and_read_only() -> None:
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    compose = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")

    assert re.search(r"groupadd\s+--gid\s+10001\s+foodbot", dockerfile)
    assert re.search(r"useradd\s+[^\n]*--uid\s+10001[^\n]*foodbot", dockerfile)
    assert "COPY --chown=10001:10001 . ." in dockerfile
    assert re.search(r"^USER\s+10001:10001$", dockerfile, flags=re.MULTILINE)

    for required_policy in (
        'user: "10001:10001"',
        "read_only: true",
        "no-new-privileges:true",
        "cap_drop:",
        "- ALL",
        'pids_limit: 128',
        'mem_limit: 768m',
        'cpus: "1.0"',
        "init: true",
        "stop_grace_period: 30s",
        "restart: unless-stopped",
        "/tmp:size=67108864,mode=1777,noexec,nosuid,nodev",
        "./data:/app/data",
        "./uploads:/app/uploads",
        "./backups:/app/backups",
        "python",
        "-m",
        "app.healthcheck",
    ):
        assert required_policy in compose

    assert "docker.sock" not in compose


def test_runbooks_share_executable_health_smoke_restore_and_rollback_contracts() -> None:
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    deployment = (PROJECT_ROOT / "docs/vps-deployment.md").read_text(encoding="utf-8")
    update = (PROJECT_ROOT / "docs/vps-update.md").read_text(encoding="utf-8")
    staging_path = PROJECT_ROOT / "docs/staging-gate.md"
    assert staging_path.is_file(), "the staging gate runbook is missing"
    staging = staging_path.read_text(encoding="utf-8")
    runbooks = "\n".join((readme, deployment, update, staging))

    for document in (readme, deployment, update):
        assert "docs/staging-gate.md" in document or "staging-gate.md" in document
        assert "python -m app.healthcheck" in document
        assert "python -m scripts.offline_smoke" in document
        assert "python -m scripts.restore_drill" in document

    assert "sudo chown -R 10001:10001 data uploads backups" in deployment
    assert "HEARTBEAT_MAX_AGE_SECONDS=60" in deployment
    assert "2 минуты" in deployment
    assert "STAGING_BOT_TOKEN" in staging
    assert "STAGING_ALLOWED_TELEGRAM_USER_ID" in staging
    assert "STAGING_DENIED_TELEGRAM_USER_ID" in staging
    assert "production token" in staging.lower()
    assert "one active poller" in staging.lower()

    for matrix_case in (
        "/start",
        "auth denial",
        "JPG",
        "PDF",
        "stale/double draft",
        "edit/delete",
        "plan/list",
        "LLM fallback",
    ):
        assert matrix_case in staging

    assert "CURRENT_IMAGE=" in update
    assert "PREVIOUS_IMAGE=" in update
    assert "@sha256:" in update
    assert "FOODBOT_IMAGE" in update
    assert "assert_database_revision" in update
    assert "docker compose run --rm --no-deps bot" in update
    assert not re.search(
        r"\bcp\s+\S*recipes[^\s]*\.db\s+\S*recipes\.db\b",
        runbooks,
    )
    assert "git checkout PREVIOUS_COMMIT_HASH" not in update


def test_ux_priority_documents_are_retained_as_archived_history() -> None:
    status_path = PROJECT_ROOT / "docs/ux-priorities/README.md"
    assert status_path.is_file(), "UX priority history has no archived status"
    status = status_path.read_text(encoding="utf-8")

    assert "historical" in status.lower()
    assert "archived" in status.lower()
    for priority in range(5):
        name = f"P{priority}.md"
        assert name in status
        assert (PROJECT_ROOT / "docs/ux-priorities" / name).is_file()


def test_previous_image_rollback_uses_only_baseline_compatible_interfaces() -> None:
    override_path = PROJECT_ROOT / "docker-compose.rollback.yml"
    assert override_path.is_file(), "previous-image healthcheck override is missing"
    override = override_path.read_text(encoding="utf-8")
    update = (PROJECT_ROOT / "docs/vps-update.md").read_text(encoding="utf-8")
    staging = (PROJECT_ROOT / "docs/staging-gate.md").read_text(encoding="utf-8")
    rollback_compose = (
        "docker compose -f docker-compose.yml -f docker-compose.rollback.yml"
    )

    assert "healthcheck:" in override
    assert "disable: true" in override
    assert "app.healthcheck" not in override
    assert f"{rollback_compose} run --rm --no-deps bot" in update
    assert "from app.db.database import assert_database_revision" in update
    assert "import app.main; print('previous_image_process_import_ok')" in update
    assert f"{rollback_compose} up -d --no-build bot" in update

    previous_section = update.split(
        "## 5. Read-only database compatibility preflight для rollback", 1
    )[1].split("## 6.", 1)[0]
    assert "python -m app.healthcheck" not in previous_section
    assert "live `/start`" in previous_section
    assert "write/read" in previous_section

    return_section = update.split("## 8. Возврат current image", 1)[1]
    assert rollback_compose + " down" in return_section
    assert "docker compose up -d --no-build bot" in return_section
    assert "docker compose exec -T bot python -m app.healthcheck" in return_section
    assert f"{rollback_compose} up" not in return_section

    assert "docker-compose.rollback.yml" in staging
    assert "previous image не содержит `app.healthcheck`" in staging.lower()


def test_mode_750_storage_operations_run_in_the_current_image_helper() -> None:
    compose = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    deployment = (PROJECT_ROOT / "docs/vps-deployment.md").read_text(encoding="utf-8")
    update = (PROJECT_ROOT / "docs/vps-update.md").read_text(encoding="utf-8")
    staging = (PROJECT_ROOT / "docs/staging-gate.md").read_text(encoding="utf-8")
    helper = (PROJECT_ROOT / "scripts/rollback_storage.py").read_text(
        encoding="utf-8"
    )

    assert 'user: "10001:10001"' in compose
    assert "chmod 750 data uploads backups" in deployment
    assert "python -m scripts.rollback_storage archive-uploads" in update
    assert "python -m scripts.rollback_storage replace-database" in update
    assert update.count(
        'FOODBOT_IMAGE="$CURRENT_IMAGE" docker compose run --rm --no-deps bot'
    ) >= 2
    for forbidden_host_operation in (
        'tar -czf "backups/uploads_',
        "test ! -e data/recipes.db-wal",
        'sqlite3 "$candidate"',
        'mv data/recipes.db "$preserved"',
        'mv "$candidate" data/recipes.db',
        "sudo chown 10001:10001 data/recipes.db",
        "chmod 640 data/recipes.db",
    ):
        assert forbidden_host_operation not in update

    assert "ProcessLock" in helper
    assert "_inspect_sqlite_sidecars(live)" in helper
    assert "create_verified_backup(live, preserved)" in helper
    assert "create_verified_backup(source, candidate)" in helper
    assert "os.replace(candidate, live)" in helper
    assert "sidecar inspection failed" in helper
    assert "same filesystem" in update
    assert "UID/GID `10001:10001`" in update
    assert "scripts.rollback_storage" in staging


def test_update_captures_revision_before_stopping_current_container() -> None:
    update = (PROJECT_ROOT / "docs/vps-update.md").read_text(encoding="utf-8")
    backup_section = update.split("## 3. Состояние и backup перед update", 1)[1].split(
        "## 4.", 1
    )[0]

    health = "docker compose exec -T bot python -m app.healthcheck"
    revision = 'CURRENT_HEAD="$(docker compose exec -T bot python -c'
    database_backup = (
        "docker compose exec -T bot python -m app.services.backup_service"
    )
    stop = "docker compose down"
    uploads_archive = "python -m scripts.rollback_storage archive-uploads"
    restore_drill = "python -m scripts.restore_drill"

    ordered_steps = (
        health,
        revision,
        database_backup,
        stop,
        uploads_archive,
        restore_drill,
    )
    positions = [backup_section.index(step) for step in ordered_steps]
    assert positions == sorted(positions)
    assert "docker compose exec -T bot" not in backup_section[positions[3] :]
