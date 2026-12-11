# Bootstrap for the project brain on Windows: installs Python and Node when missing.
param([switch]$Offline)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
function Find-Python {
  foreach ($name in @("python", "py", "python3")) {
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
  }
  return $null
}
$python = Find-Python
$winget = Get-Command winget -ErrorAction SilentlyContinue
if (-not $python -and -not $Offline -and $winget) {
  Write-Host "Installing Python via winget..."
  winget install --id Python.Python.3.12 -e --silent --accept-package-agreements --accept-source-agreements
  $python = Find-Python
}
if (-not $python) { Write-Error "Python missing. Install Python 3.9+ (winget install Python.Python.3.12) and rerun."; exit 1 }
if (-not (Get-Command node -ErrorAction SilentlyContinue) -and -not $Offline -and $winget) {
  Write-Host "Installing Node.js LTS via winget..."
  winget install --id OpenJS.NodeJS.LTS -e --silent --accept-package-agreements --accept-source-agreements
}
$boot = Join-Path $here ".projekt-brain/tools/brain-bootstrap.py"
if ($Offline) { & $python $boot --no-install } else { & $python $boot }
exit $LASTEXITCODE
