# TEMPORARY while Meta's API block lasts: post one stored cloud clip per hour from this PC (browser upload),
# submit it, and record it in the cloud state. Clip-making stays in the cloud.
# Install:  powershell -ExecutionPolicy Bypass -File schedule_pc_post.ps1
# Remove:   Unregister-ScheduledTask -TaskName ClipAutomation-PCPost -Confirm:$false
param([int]$StartInMinutes = 70)
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = (Get-Command python).Source
$action = New-ScheduledTaskAction -Execute "cmd.exe" `
  -Argument "/c `"`"$py`" -u run.py pc-post >> logs\pc_post.log 2>&1`"" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes($StartInMinutes) `
  -RepetitionInterval (New-TimeSpan -Minutes 55)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
  -ExecutionTimeLimit (New-TimeSpan -Minutes 40)
Register-ScheduledTask -TaskName "ClipAutomation-PCPost" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "PC posting scheduled every 55 min, first in $StartInMinutes min. Log: $dir\logs\pc_post.log"
