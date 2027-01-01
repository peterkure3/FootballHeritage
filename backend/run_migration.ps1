# Run the normal SQLx migration chain against an explicitly selected database.
$ErrorActionPreference = 'Stop'
if (-not $env:MIGRATION_DATABASE_URL) {
    throw 'Set MIGRATION_DATABASE_URL privately to the approved migration-owner connection first.'
}
$previousRustc = $env:RUSTC
$previousOffline = $env:SQLX_OFFLINE
Push-Location $PSScriptRoot
try {
    $compiler = & rustup which --toolchain 1.99.1 rustc
    if ($LASTEXITCODE -ne 0) { throw 'Install compatible Rust toolchain 1.99.1 first.' }
    $env:RUSTC = $compiler
    $env:SQLX_OFFLINE = 'true'
    & rustup run 1.99.1 cargo run --locked --bin migrate --target-dir target/rust-1.99.1
    if ($LASTEXITCODE -ne 0) { throw 'Migration failed; inspect private database logs.' }
} finally {
    $env:RUSTC = $previousRustc
    $env:SQLX_OFFLINE = $previousOffline
    Pop-Location
}