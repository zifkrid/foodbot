[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'

function Invoke-CheckedNative {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,
        [string[]]$ArgumentList = @()
    )

    & $FilePath @ArgumentList
    if ($LASTEXITCODE -ne 0) {
        $exitCode = $LASTEXITCODE
        throw "Native command failed with exit code ${exitCode}: $FilePath $($ArgumentList -join ' ')"
    }
}

function Invoke-QualityGate {
    $projectRoot = Split-Path -Parent $PSScriptRoot
    $qualityRoot = Join-Path ([System.IO.Path]::GetTempPath()) (
        "foodbot-quality-{0}" -f [guid]::NewGuid().ToString('N')
    )
    $locationPushed = $false

    New-Item -ItemType Directory -Path $qualityRoot | Out-Null
    try {
        $env:FOODBOT_ENV_FILE = Join-Path $qualityRoot 'does-not-exist.env'
        $env:BOT_TOKEN = 'test-token'
        $env:OWNER_TELEGRAM_USER_ID = '1'
        $env:ALLOWED_TELEGRAM_USER_IDS = '1,2'
        $env:DATABASE_URL = 'sqlite+aiosqlite:///' + (
            (Join-Path $qualityRoot 'alembic.db').Replace('\', '/')
        )
        $env:UPLOAD_DIR = Join-Path $qualityRoot 'uploads'
        $env:USE_LLM_PARSER = 'false'
        $env:OPENAI_API_KEY = ''

        $composeEnv = Join-Path $qualityRoot 'compose.env'
        New-Item -ItemType File -Path $composeEnv | Out-Null
        $venv = Join-Path $qualityRoot '.venv-quality'

        Push-Location $projectRoot
        $locationPushed = $true

        Invoke-CheckedNative -FilePath 'py' -ArgumentList @('-3.11', '-m', 'venv', $venv)
        $python = Join-Path $venv 'Scripts\python.exe'
        Invoke-CheckedNative $python @('-m', 'pip', 'install', '--require-hashes', '-r', 'requirements.lock')
        Invoke-CheckedNative $python @('scripts/check_repository_hygiene.py')
        Invoke-CheckedNative $python @('-m', 'compileall', '-q', 'app', 'tests', 'scripts')
        Invoke-CheckedNative $python @('-m', 'ruff', 'check', 'app', 'tests', 'scripts')
        Invoke-CheckedNative $python @('-m', 'mypy', 'app', 'tests')
        Invoke-CheckedNative $python @('scripts/check_mypy_baseline.py')
        Invoke-CheckedNative $python @(
            '-m', 'pytest', '-m', 'unit or integration', '--cov=app',
            '--cov-report=term-missing', '-q'
        )
        Invoke-CheckedNative $python @('-m', 'coverage', 'report', '--include=app/config.py', '--fail-under=70')
        Invoke-CheckedNative $python @('-m', 'coverage', 'report', '--include=app/services/auth_service.py', '--fail-under=50')
        Invoke-CheckedNative $python @('-m', 'coverage', 'report', '--include=app/services/file_storage.py', '--fail-under=80')
        Invoke-CheckedNative $python @('-m', 'coverage', 'report', '--include=app/services/upload_policy.py', '--fail-under=84')
        Invoke-CheckedNative $python @('-m', 'coverage', 'report', '--include=app/utils/process_lock.py', '--fail-under=75')
        Invoke-CheckedNative $python @('-m', 'pytest', '-m', 'handlers or (contract and not ocr_tools)', '-q')
        Invoke-CheckedNative $python @('-m', 'pytest', '-m', 'ocr_tools', '-q')
        Invoke-CheckedNative $python @('-m', 'alembic', 'upgrade', 'head')
        Invoke-CheckedNative $python @('-m', 'alembic', 'check')
        Invoke-CheckedNative $python @(
            '-m', 'pip_audit', '--progress-spinner', 'off',
            '--cache-dir', (Join-Path $qualityRoot 'pip-audit-cache'),
            '--require-hashes', '-r', 'requirements.lock'
        )
        Invoke-CheckedNative 'docker' @(
            'compose', '--env-file', $composeEnv,
            '--file', 'docker-compose.quality.yml', 'build'
        )
    }
    finally {
        if ($locationPushed) {
            Pop-Location
        }
        if (Test-Path -LiteralPath $qualityRoot) {
            Remove-Item -LiteralPath $qualityRoot -Recurse -Force
        }
    }
}

if ($MyInvocation.InvocationName -ne '.') {
    Invoke-QualityGate
}
