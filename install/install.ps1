# mcode-brain-kit (Windows Installer)

Kopiert das Brain-Template und die Tools an die Standardorte und installiert
die globalen Hooks. Idempotent: zweiter Lauf ist byte-identisch.

Voraussetzungen: Python 3.9+, Git (optional)

Usage:
    powershell -ExecutionPolicy Bypass -File install.ps1 [-Target C:\Pfad\.minimax]

param(
    [string]$Target = (Join-Path $env:USERPROFILE ".minimax")
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "=== mcode-brain-kit installer (Windows) ==="
Write-Host "Target: $Target"
Write-Host ""

# 1. Create target directories
$toolsDir = Join-Path $Target "tools"
$templateDir = Join-Path $Target "brain-template"
New-Item -ItemType Directory -Force -Path $toolsDir | Out-Null
New-Item -ItemType Directory -Force -Path $templateDir | Out-Null

# 2. Copy tools
Write-Host "Copying tools..."
$srcTools = Join-Path $here "..\tools"
Get-ChildItem -Path $srcTools -Filter "*.py" -File | ForEach-Object {
    Copy-Item $_.FullName -Destination $toolsDir -Force
}
Get-ChildItem -Path $srcTools -Filter "*.json" -File | ForEach-Object {
    Copy-Item $_.FullName -Destination $toolsDir -Force
}

# 3. Copy brain-template
Write-Host "Copying brain-template..."
$srcTemplate = Join-Path $here "..\brain-template"
# Resolve once: Get-ChildItem returns resolved paths, so the prefix must be
# resolved too - otherwise Substring() is longer than the child path.
$srcTemplate = (Resolve-Path -LiteralPath $srcTemplate).Path
Get-ChildItem -Path $srcTemplate -Recurse | ForEach-Object {
    $rel = $_.FullName.Substring($srcTemplate.Length).TrimStart("\")
    $dest = Join-Path $templateDir $rel
    if ($_ -is [System.IO.DirectoryInfo]) {
        New-Item -ItemType Directory -Force -Path $dest | Out-Null
    } else {
        $parent = Split-Path -Parent $dest
        if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
        Copy-Item $_.FullName -Destination $dest -Force
    }
}

# 4. Install hooks
Write-Host "Installing hooks..."
$installHooks = Join-Path $toolsDir "install-hooks.py"
if (Test-Path $installHooks) {
    python $installHooks --target $Target
    if ($LASTEXITCODE -ne 0) {
        Write-Error "install-hooks.py failed with exit code $LASTEXITCODE"
        exit 1
    }
} else {
    Write-Warning "install-hooks.py not found, skipping hook installation"
}

# 5. Verify
Write-Host ""
Write-Host "=== Verification ==="
$verify = Join-Path $here "verify-install.py"
if (Test-Path $verify) {
    python $verify --target $Target
    exit $LASTEXITCODE
} else {
    Write-Host "Installation complete (no verify script found)"
    exit 0
}
