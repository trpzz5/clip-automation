# Registers a Windows scheduled task that runs the pipeline every hour while you're logged in.
# Run once:  powershell -ExecutionPolicy Bypass -File schedule_task.ps1
# Remove:    Unregister-ScheduledTask -TaskName ClipAutomation -Confirm:$false
param([int]$EveryMinutes = 60, [int]$StartInMinutes = 45)
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = (Get-Command python).Source
$action = New-ScheduledTaskAction -Execute "cmd.exe" `
  -Argument "/c `"`"$py`" -u run.py run >> logs\scheduled.log 2>&1`"" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes($StartInMinutes) `
  -RepetitionInterval (New-TimeSpan -Minutes $EveryMinutes)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
  -ExecutionTimeLimit (New-TimeSpan -Minutes ([Math]::Max(30, $EveryMinutes - 5)))
Register-ScheduledTask -TaskName "ClipAutomation" -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "Scheduled ClipAutomation: every $EveryMinutes min, first run in $StartInMinutes min. Log: $dir\logs\scheduled.log"
