# Runs the daily token benchmark and logs to %LOCALAPPDATA%\token-budget\daily.log.
# Scheduled as \TokenBudget\Daily (07:00). Pass -NoPush for a dry run.
param([switch]$NoPush)
$repo = Split-Path -Parent $PSScriptRoot
$dir = Join-Path $env:LOCALAPPDATA 'token-budget'
New-Item -ItemType Directory -Force $dir | Out-Null
$log = Join-Path $dir 'daily.log'
$py = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
if (-not (Test-Path $py)) { $py = (Get-Command python -ErrorAction Stop).Source }  # edit the version folder above if yours differs
$extra = @()
if ($NoPush) { $extra += '--no-push' }
"=== $(Get-Date -Format s) ===" | Out-File -Append -Encoding utf8 $log
& $py (Join-Path $repo 'tools\daily.py') @extra 2>&1 | Out-File -Append -Encoding utf8 $log
"exit $LASTEXITCODE" | Out-File -Append -Encoding utf8 $log
exit $LASTEXITCODE
