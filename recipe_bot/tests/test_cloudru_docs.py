from pathlib import Path


DOCS = Path("docs")
BASTION_RUNBOOK = DOCS / "cloudru-bastion-bootstrap.md"
RUNBOOKS = (
    DOCS / "cloudru-manual-deployment.md",
    DOCS / "cloudru-terraform-deployment.md",
)


def test_both_runbooks_include_telegram_gate_and_teardown() -> None:
    for path in RUNBOOKS:
        text = path.read_text(encoding="utf-8")
        lowered = text.lower()
        assert "getme" in lowered
        assert "недоступ" in lowered
        assert "удален" in lowered
        assert "bastion" in lowered


def test_manual_guide_covers_vm_postgres_s3_and_hybrid_llm() -> None:
    text = RUNBOOKS[0].read_text(encoding="utf-8").lower()

    for concept in ("managed postgresql", "object storage", "proxyjump", "openai_base_url", "preflight.sh"):
        assert concept in text


def test_terraform_guide_runs_on_bastion_and_backs_up_state() -> None:
    text = RUNBOOKS[1].read_text(encoding="utf-8")

    assert "TF_VAR_cloudru_auth_secret" in text
    assert "backup-terraform-state.sh" in text
    assert "terraform destroy" in text
    assert "terraform validate" in text


def test_platform_guide_records_telegram_as_unresolved_risk() -> None:
    text = (DOCS / "cloudru-platform.md").read_text(encoding="utf-8").lower()

    assert "telegram" in text
    assert "риск" in text
    assert "гарант" in text
    assert "api.telegram.org" in text


def test_readme_links_both_cloudru_paths() -> None:
    text = Path("README.md").read_text(encoding="utf-8")

    assert "cloudru-manual-deployment.md" in text
    assert "cloudru-terraform-deployment.md" in text


def test_bastion_runbook_records_vpn_scp_terraform_bootstrap() -> None:
    text = BASTION_RUNBOOK.read_text(encoding="utf-8").lower()

    assert "vpn" in text
    assert "scp" in text
    assert "terraform_1.15.9_linux_amd64.zip" in text
    assert "76edd0b22d2f27d3d2e097cd793209646f719cf60f02ff3af626b07361137da1" in text
    assert "sha256sum --check" in text


def test_ubuntu_24_runbooks_do_not_install_awscli_from_ubuntu_apt() -> None:
    paths = (
        BASTION_RUNBOOK,
        DOCS / "cloudru-manual-deployment.md",
        Path("infra/cloudru/cloud-init.yaml.tftpl"),
    )

    for path in paths:
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            if "apt-get install" in line:
                assert "awscli" not in line
        assert "\n  - awscli\n" not in text

    assert "awscli.amazonaws.com/awscli-exe-linux-" in BASTION_RUNBOOK.read_text(
        encoding="utf-8"
    )
    assert "awscli.amazonaws.com/awscli-exe-linux-" in (
        DOCS / "cloudru-manual-deployment.md"
    ).read_text(encoding="utf-8")
    assert "awscli.amazonaws.com/awscli-exe-linux-" in Path(
        "infra/cloudru/cloud-init.yaml.tftpl"
    ).read_text(encoding="utf-8")
