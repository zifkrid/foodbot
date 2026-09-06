from pathlib import Path


INFRA_DIR = Path("infra/cloudru")
REQUIRED_RESOURCES = {
    'resource "cloudru_evolution_compute_subnet" "app"',
    'resource "cloudru_evolution_compute_nat_gateway" "app"',
    'resource "cloudru_evolution_compute_security_group" "app"',
    'resource "cloudru_evolution_compute_security_group_rule" "ssh_from_bastion"',
    'resource "cloudru_evolution_compute_disk" "app"',
    'resource "cloudru_evolution_compute_interface" "app"',
    'resource "cloudru_evolution_compute_vm" "app"',
    'resource "cloudru_evolution_postgresql_cluster" "app"',
    'resource "cloudru_evolution_obs_bucket" "app"',
}


def read_infra(*patterns: str) -> str:
    paths = [path for pattern in patterns for path in INFRA_DIR.glob(pattern)]
    assert paths, f"No Terraform files found under {INFRA_DIR}"
    return "\n".join(path.read_text(encoding="utf-8") for path in paths)


def test_stack_contains_required_cloudru_resources() -> None:
    text = read_infra("*.tf")

    for resource in REQUIRED_RESOURCES:
        assert resource in text


def test_provider_is_pinned_and_bootstrap_vpc_is_an_input() -> None:
    text = read_infra("*.tf")

    assert 'source  = "cloud.ru/cloudru/cloud"' in text
    assert 'version = "2.0.2"' in text
    assert 'variable "bootstrap_vpc_id"' in text
    assert 'resource "cloudru_evolution_vpc_vpc"' not in text


def test_app_vm_is_private_and_ssh_is_limited_to_bastion() -> None:
    text = read_infra("*.tf")

    assert "attach_external_ip" not in text
    assert "new_external_ip" not in text
    assert "var.bastion_private_ip" in text
    assert 'port_range        = "22:22"' in text


def test_subnet_does_not_send_cidr_and_prefix_length_together() -> None:
    text = (INFRA_DIR / "main.tf").read_text(encoding="utf-8")
    subnet_block = text.split(
        'resource "cloudru_evolution_compute_subnet" "app" {', maxsplit=1
    )[1].split("\n}", maxsplit=1)[0]

    assert "subnet_address = var.app_subnet_cidr" in subnet_block
    assert "prefix_length" not in subnet_block


def test_vm_uses_cloud_init_without_conflicting_image_metadata() -> None:
    text = (INFRA_DIR / "main.tf").read_text(encoding="utf-8")
    vm_block = text.split(
        'resource "cloudru_evolution_compute_vm" "app" {', maxsplit=1
    )[1].split("\n}", maxsplit=1)[0]

    assert "cloud_init_userdata = base64encode(local.cloud_init)" in vm_block
    assert "image_metadata" not in vm_block


def test_postgres_and_s3_have_demo_safe_defaults() -> None:
    text = read_infra("*.tf")

    assert "primary_standby_mode = false" in text
    assert "retention_policy_days = 14" in text
    assert "versioning    = true" in text
    assert 'storage_class = "STANDARD"' in text


def test_tracked_terraform_has_no_runtime_secrets() -> None:
    text = read_infra("*.tf", "*.tftpl", "*.example")

    forbidden_assignments = (
        "BOT_TOKEN=",
        "OPENAI_API_KEY=",
        "S3_SECRET_ACCESS_KEY=",
        "DATABASE_URL=",
    )
    assert not any(value in text for value in forbidden_assignments)
    assert "PRIVATE KEY" not in text
