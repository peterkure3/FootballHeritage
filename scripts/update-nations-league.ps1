param(
    [int]$SeasonYear = 2027,
    [switch]$Activate,
    [string]$ModelRun = 'models/model_store/international_expanded/20261116_complete'
)

$ErrorActionPreference = 'Stop'
$pipelineDirectory = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../pipeline'))
$scrapingPython = Join-Path $pipelineDirectory '.venv-scrapling/Scripts/python.exe'
$modelPython = Join-Path $pipelineDirectory '.venv/Scripts/python.exe'
$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffffffZ')
$capture = "data/raw/nations_official_updates/$stamp"
Push-Location $pipelineDirectory
try {
    & $scrapingPython -X utf8 -m etl.fetch_uefa_history --nations-season $SeasonYear --output-dir $capture
    if ($LASTEXITCODE -ne 0) { throw 'Official Nations League collection failed; results unchanged.' }
    $updateArguments = @('-X','utf8','-m','scripts.update_nations_league','--capture',$capture,'--apply','--publish')
    if ($Activate) { $updateArguments += @('--activate-run',$ModelRun) }
    & $modelPython @updateArguments
    if ($LASTEXITCODE -ne 0) { throw "Nations League update failed; inspect capture $capture" }
} finally {
    Pop-Location
}
