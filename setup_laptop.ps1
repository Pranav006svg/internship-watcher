# Sets up the hourly Workday check on Windows. Run once from PowerShell; safe to run again.
$ErrorActionPreference = "Stop"
$repo = $PSScriptRoot
$python = (& python -c "import sys; print(sys.executable)").Trim()
if (-not $python) { throw "Python was not found. Install Python 3 and try again." }
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"      # runs without opening a window
if (-not (Test-Path $pythonw)) { $pythonw = $python }

Write-Host "First check (about 2 to 5 minutes; Git may ask you to sign in to GitHub once)..."
& $python (Join-Path $repo "workday_local.py")
if ($LASTEXITCODE -ne 0) { throw "The first check failed, so nothing was scheduled. See the message above." }

$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$(Join-Path $repo 'workday_local.py')`"" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddHours(1) -RepetitionInterval (New-TimeSpan -Hours 1)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RunOnlyIfNetworkAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
Register-ScheduledTask -TaskName "Internship watcher - Workday" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "Done. Workday boards will be checked every hour while this laptop is on."
