param(
    [Parameter(Mandatory = $true)][string]$Repository,
    [string]$Output = (Join-Path $PSScriptRoot '../docs/mobile/CONTRACT_INVENTORY.json')
)

# Reads public source contracts only. Never loads environment files or contacts services.
$ErrorActionPreference = 'Stop'
$sourceRoot = (Resolve-Path -LiteralPath $Repository).Path
$workspaceRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$outputPath = [System.IO.Path]::GetFullPath($Output)
if (-not $outputPath.StartsWith($workspaceRoot + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'Output must stay within the inspection workspace.'
}

$contractFiles = @('backend/contracts/gateway_routes.json', 'pipeline/sync/gateway_routes.json')
$inventories = @()
foreach ($relative in $contractFiles) {
    $path = Join-Path $sourceRoot $relative
    $routes = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
    if ($routes.Count -eq 0) { throw "Empty contract: $relative" }
    $seen = @{}
    foreach ($route in $routes) {
        $key = "$($route.method) $($route.path)"
        if ($seen.ContainsKey($key)) { throw "Duplicate route in ${relative}: $key" }
        $seen[$key] = $true
        if ($route.method -notin @('GET', 'POST', 'PUT', 'PATCH', 'DELETE')) {
            throw "Unexpected HTTP method in ${relative}: $key"
        }
        if ([string]::IsNullOrWhiteSpace($route.path) -or $route.path.StartsWith('/') -or $route.path.Contains('..')) {
            throw "Invalid relative route in ${relative}: $key"
        }
        if ($route.admin -isnot [bool] -or $route.side_effect -isnot [bool] -or $route.ttl_seconds -le 0) {
            throw "Invalid policy fields in ${relative}: $key"
        }
    }
    $inventories += [ordered]@{
        source = $relative
        sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
        count = $routes.Count
        admin_routes = @($routes | Where-Object { $_.admin }).Count
        side_effect_routes = @($routes | Where-Object { $_.side_effect }).Count
        routes = $routes
    }
}

# Compare structured route policies, while recording original ordering separately.
$left = @($inventories[0].routes | ForEach-Object {
    "$($_.method)|$($_.path)|$($_.admin)|$($_.side_effect)|$($_.ttl_seconds)"
} | Sort-Object)
$right = @($inventories[1].routes | ForEach-Object {
    "$($_.method)|$($_.path)|$($_.admin)|$($_.side_effect)|$($_.ttl_seconds)"
} | Sort-Object)
$policyDiff = @(Compare-Object -ReferenceObject $left -DifferenceObject $right)
$sourceFiles = @(
    'backend/src/main.rs', 'backend/src/auth.rs', 'backend/src/sessions.rs',
    'backend/src/features.rs', 'backend/src/pipeline_gateway.rs',
    'backend/src/durable_gateway.rs', 'backend/src/handlers/chat.rs',
    'backend/Cargo.toml', 'frontend/package.json', 'docs/database-ownership.md'
)
$fingerprints = @($sourceFiles | ForEach-Object {
    $path = Join-Path $sourceRoot $_
    [ordered]@{ path = $_; sha256 = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() }
})
$report = [ordered]@{
    schema_version = 1
    captured_at_utc = [DateTime]::UtcNow.ToString('o')
    repository = $sourceRoot
    scope = 'Static gateway contract inventory; does not establish route availability or authorization at runtime'
    mirrored_policies_match = ($policyDiff.Count -eq 0)
    policy_differences = $policyDiff
    contracts = $inventories
    source_fingerprints = $fingerprints
}
$parent = Split-Path -Parent $outputPath
[System.IO.Directory]::CreateDirectory($parent) | Out-Null
[System.IO.File]::WriteAllText($outputPath, ($report | ConvertTo-Json -Depth 12), [System.Text.UTF8Encoding]::new($false))
Write-Output "Contract inventory: $outputPath"
Write-Output "Backend routes: $($inventories[0].count); pipeline routes: $($inventories[1].count); policies match: $($report.mirrored_policies_match)"
if ($policyDiff.Count -gt 0) { throw 'Mirrored gateway contracts differ; inspect policy_differences before integration.' }
