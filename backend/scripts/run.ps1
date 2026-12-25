# Build and run the local backend with its compatible compiler.
$ErrorActionPreference = 'Stop'
$backendRoot = Split-Path -Parent $PSScriptRoot
$toolchain = '1.99.1'
$previousRustc = $env:RUSTC

Push-Location $backendRoot
try {
    if (-not (Test-Path -LiteralPath '.env')) {
        throw 'Create backend/.env with the required backend configuration first.'
    }

    # A standalone Rust installation can shadow the rustup proxies on PATH.
    $compiler = & rustup which --toolchain $toolchain rustc
    if ($LASTEXITCODE -ne 0) {
        throw "Install the compatible compiler with: rustup toolchain install $toolchain"
    }
    $env:RUSTC = $compiler

    # Keep artifacts from different compilers separate without clearing old builds.
    & rustup run $toolchain cargo run --locked --bin football-heritage-backend --target-dir "target/rust-$toolchain"
    $backendExitCode = $LASTEXITCODE
} finally {
    $env:RUSTC = $previousRustc
    Pop-Location
}

exit $backendExitCode
