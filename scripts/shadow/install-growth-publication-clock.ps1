# Install the reviewed local clock; never execute newly downloaded repository code.
#Requires -Version 5.1
[CmdletBinding()]
param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
$taskName = 'GrowthStockValuationBackup'
$root = Join-Path $env:LOCALAPPDATA 'GrowthStockDashboard'
$py = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
$gh = (Get-Command gh.exe -CommandType Application | Select-Object -First 1).Source
if ([TimeZoneInfo]::Local.Id -ne 'Korea Standard Time') { throw 'This task requires the Windows Korea Standard Time zone.' }
$files = @('growth_publication_clock.py', 'growth-publication-calendar.json', 'growth_krx_calendar.py')
$source = Join-Path $PSScriptRoot $files[0]
$testDay = '2026-12-30'
& $py -B -E -s $source --verify-day $testDay
if ($LASTEXITCODE -ne 0) { throw 'Cannot verify the reference publications with the local gh identity.' }
if ($CheckOnly) { return }

# A fixed, user-owned folder. Keep a copy of the previous task definition for rollback.
$task = Get-ScheduledTask -TaskName $taskName -TaskPath '\' -ErrorAction SilentlyContinue
if ($task -and $task.State -eq 'Running') { throw 'Wait for the previous task to finish before installing.' }
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$path = Join-Path $root "clock-$stamp"
New-Item -ItemType Directory -Path $path -Force | Out-Null
if ($task) {
    Export-ScheduledTask -TaskName $taskName -TaskPath '\' | Set-Content -LiteralPath (Join-Path $path 'previous-task.xml') -Encoding Unicode
}
foreach ($file in $files) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $path
}
$runner = Join-Path $path $files[0]
$log = Join-Path $root 'publication-clock.log'
function Quote([string]$value) { "'" + $value.Replace("'","''") + "'" }
$script = @"
[Console]::OutputEncoding=[Text.Encoding]::UTF8
`$ErrorActionPreference='Stop'
`$env:Path=$(Quote (Split-Path -Parent $gh)) + ';' + `$env:Path
`$log=$(Quote $log)
"start=`$(Get-Date -Format o)" | Add-Content -LiteralPath `$log -Encoding UTF8
try {
    & $(Quote $py) -E -s -B $(Quote $runner) --origin windows 2>&1 | Out-File -LiteralPath `$log -Encoding utf8 -Append
    `$rc=`$LASTEXITCODE
} catch {
    `$rc=1
}
"exit=`$rc at=`$(Get-Date -Format o)" | Add-Content -LiteralPath `$log -Encoding UTF8
exit `$rc
"@
$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($script))
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
    -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand $encoded" -WorkingDirectory $path
$days = @('Monday','Tuesday','Wednesday','Thursday','Friday')
$triggers = @(
    New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At '19:37'
    New-ScheduledTaskTrigger -Weekly -DaysOfWeek Wednesday -At '20:11'
    New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At '20:43'
)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 39)
if ($task) {
    Set-ScheduledTask -TaskName $taskName -TaskPath '\' -Action $action -Trigger $triggers -Settings $settings | Out-Null
} else {
    $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Description 'Windows primary growth dashboard publisher (KST); analysis only' `
        -Action $action -Trigger $triggers -Settings $settings -Principal $principal | Out-Null
}
Get-ScheduledTaskInfo -TaskName $taskName -TaskPath '\' | Select-Object TaskName,NextRunTime
