# Adds a Windows task that runs the API poster every 10 minutes while this PC is on.
# It only posts what you approved (reels\post_api.py approve), when its time has come.
# Run once:   C:\Clipper\setup\register_poster.ps1        Remove:  Unregister-ScheduledTask "Clipper API poster"
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$py   = Join-Path $root ".venv\Scripts\python.exe"
$action   = New-ScheduledTaskAction -Execute $py -Argument "-P reels\post_api.py run" -WorkingDirectory $root
$trigger  = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 10)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "Clipper API poster" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "Registered 'Clipper API poster': runs every 10 minutes. See what it will do with: reels\post_api.py status"
