$ErrorActionPreference = 'Stop'
$workspace = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$runner = (Resolve-Path -LiteralPath (Join-Path $workspace 'scripts/run-nations-validation.ps1')).Path
$powershell = Join-Path $env:SystemRoot 'System32/WindowsPowerShell/v1.0/powershell.exe'
$taskName = 'FootballHeritage Nations League Validation'
$arguments = '-NoProfile -NonInteractive -WindowStyle Hidden -File "' + $runner + '"'
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
    if ($existing.Actions.Execute -ne $powershell -or $existing.Actions.Arguments -ne $arguments) {
        throw 'A different task already uses the requested name; no task was replaced.'
    }
} else {
    $action = New-ScheduledTaskAction -Execute $powershell -Argument $arguments -WorkingDirectory $workspace
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddHours(2) -RepetitionInterval (New-TimeSpan -Hours 2)
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 20) -StartWhenAvailable
    $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
        -Description 'Record and independently settle the frozen Nations League accuracy paper trial; never activate a model.' | Out-Null
}
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName,State,Actions,Triggers,Principal
Get-ScheduledTaskInfo -TaskName $taskName | Select-Object NextRunTime,LastRunTime,LastTaskResult
