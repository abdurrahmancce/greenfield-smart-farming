# GreenField: fast push.   Usage:  .\push.ps1 "v50: short message"
# Skips the slow local test run on purpose: GitHub Actions runs the full test suite on every push,
# so a broken push shows a red X on GitHub. To test locally first:  .\push.ps1 "message" -Test
param(
  [Parameter(Mandatory = $true, Position = 0)][string]$Message,
  [switch]$Test
)
$ErrorActionPreference = "Stop"
$sw = [System.Diagnostics.Stopwatch]::StartNew()
git config core.autocrlf false          # stops the "LF will be replaced by CRLF" warnings
git config core.safecrlf false
if ($Test) {
  python -m pytest -q -x
  if ($LASTEXITCODE -ne 0) { Write-Host "Tests failed - nothing was pushed." -ForegroundColor Red; exit 1 }
}
git add -A
git commit -q -m $Message
if ($LASTEXITCODE -ne 0) { Write-Host "Nothing to commit." -ForegroundColor Yellow; exit 0 }
git push -q
if ($LASTEXITCODE -ne 0) { Write-Host "Push failed." -ForegroundColor Red; exit 1 }
Write-Host ("Pushed in {0:N1}s" -f $sw.Elapsed.TotalSeconds) -ForegroundColor Green
