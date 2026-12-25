param(
    [string]$TrialDirectory = 'data/processed/nations_accuracy_trial_20261116'
)

$ErrorActionPreference = 'Stop'
$workspace = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$pipelineDirectory = Join-Path $workspace 'pipeline'
$scrapingPython = Join-Path $pipelineDirectory '.venv-scrapling/Scripts/python.exe'
$modelPython = Join-Path $pipelineDirectory '.venv/Scripts/python.exe'
$logDirectory = Join-Path $pipelineDirectory 'logs/nations-validation'
New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffffffZ')
$capture = "data/raw/nations_trial_inputs/$stamp"
$log = Join-Path $logDirectory "$stamp.log"
$summary = Join-Path $logDirectory "$stamp-summary.json"

Push-Location $pipelineDirectory
try {
    $stateText = & $modelPython -X utf8 -m scripts.run_nations_validation summary --trial-dir $TrialDirectory
    if ($LASTEXITCODE -ne 0) { throw 'Frozen trial integrity check failed before collection.' }
    $trialState = ($stateText -join "`n") | ConvertFrom-Json
    $currentUtc = [DateTime]::UtcNow
    $outsideGroupSeason = ($currentUtc.Year % 2 -ne 0) -or ($currentUtc.Month -notin @(6, 9, 10, 11))
    $allRecordedSettled = $trialState.recorded_forecasts -eq $trialState.settled_forecasts
    if ($trialState.status -ne 'collecting' -or ($outsideGroupSeason -and $allRecordedSettled)) {
        Write-Output 'Skipped collection: the trial is complete or outside its group-phase season with nothing pending.'
        return
    }
    $ErrorActionPreference = 'Continue'
    & $scrapingPython -X utf8 -m scripts.collect_nations_trial_inputs --output-dir $capture 2>&1 |
        Out-File -LiteralPath $log -Encoding utf8
    $captureExit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($captureExit -ne 0) { throw "Nations League capture failed; see $log" }
    & $modelPython -X utf8 -m scripts.run_nations_validation cycle --trial-dir $TrialDirectory --capture $capture |
        Out-File -LiteralPath $summary -Encoding utf8
    if ($LASTEXITCODE -ne 0) { throw "Nations League trial cycle failed; see $summary" }
    Write-Output "Capture: $capture"
    Write-Output "Summary: $summary"
} finally {
    $ErrorActionPreference = 'Stop'
    Pop-Location
}
