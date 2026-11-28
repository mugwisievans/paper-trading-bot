# Registers the "TradingBotDaily" task: every day at 10:00 local (New York) time,
# wakes the PC if asleep, and runs as soon as possible if the PC was off at 10:00.
# Re-running this script replaces the task. Remove with:
#   Unregister-ScheduledTask -TaskName TradingBotDaily -Confirm:$false
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$dir\run_daily.cmd`"" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -Daily -At 10:00
$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -RunOnlyIfNetworkAvailable
Register-ScheduledTask -TaskName "TradingBotDaily" -Action $action -Trigger $trigger -Settings $settings `
    -Description "Trading bot simulation: daily brief + paper trades + Telegram" -Force | Out-Null
Get-ScheduledTask -TaskName "TradingBotDaily" | Get-ScheduledTaskInfo | Select-Object TaskName, NextRunTime
