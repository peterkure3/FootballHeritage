param(
    [ValidateSet('test', 'check', 'clippy', 'fmt', 'probe')][string]$Action = 'test',
    [string]$Toolchain = 'stable',
    [ValidateSet('', 'aarch64-linux-android', 'x86_64-linux-android')][string]$Target = '',
    [string]$AndroidSdk = (Join-Path $env:LOCALAPPDATA 'Android/Sdk'),
    [string]$NdkVersion = '28.2.13676358'
)

$ErrorActionPreference = 'Stop'
$mobileSavedEnvironment = @{}
function Set-MobileEnvironment([string]$Name, [string]$Value) {
    if (-not $mobileSavedEnvironment.ContainsKey($Name)) {
        $mobileSavedEnvironment[$Name] = [Environment]::GetEnvironmentVariable($Name, 'Process')
    }
    [Environment]::SetEnvironmentVariable($Name, $Value, 'Process')
}
Push-Location $PSScriptRoot
try {
    $mobileCompiler = & rustup which --toolchain $Toolchain rustc
    if ($LASTEXITCODE -ne 0) { throw "Rust toolchain is not installed: $Toolchain" }
    $mobileToolBin = Split-Path -Parent $mobileCompiler
    Set-MobileEnvironment 'RUSTC' $mobileCompiler
    Set-MobileEnvironment 'RUSTDOC' (Join-Path $mobileToolBin 'rustdoc.exe')
    Set-MobileEnvironment 'PATH' ($mobileToolBin + ';' + $env:PATH)
    if ($Target) {
        $mobileNdkBin = Join-Path $AndroidSdk "ndk/$NdkVersion/toolchains/llvm/prebuilt/windows-x86_64/bin"
        $mobileClang = Join-Path $mobileNdkBin "$($Target)26-clang.cmd"
        if (-not (Test-Path -LiteralPath $mobileClang)) { throw "Missing NDK compiler: $mobileClang" }
        $mobileTargetKey = $Target.Replace('-', '_')
        Set-MobileEnvironment 'PATH' ($mobileNdkBin + ';' + $env:PATH)
        Set-MobileEnvironment "CC_$mobileTargetKey" $mobileClang
        Set-MobileEnvironment "AR_$mobileTargetKey" (Join-Path $mobileNdkBin 'llvm-ar.exe')
        Set-MobileEnvironment "CARGO_TARGET_$($mobileTargetKey.ToUpperInvariant())_LINKER" $mobileClang
        Set-MobileEnvironment "CARGO_TARGET_$($mobileTargetKey.ToUpperInvariant())_RUSTFLAGS" '-Clink-arg=-Wl,-z,max-page-size=16384'
    }
    $mobileArguments = @($Action)
    if ($Action -eq 'fmt') {
        if ($Target) { throw 'fmt does not take an Android target.' }
        $mobileArguments += @('--all', '--', '--check')
    } else {
        if ($Action -eq 'probe') {
            $mobileArguments = @('build', '--example', 'backend_probe', '--locked', '--offline')
        } else {
            $mobileArguments += @('--workspace', '--locked', '--offline')
        }
        if ($Target) {
            if ($Action -eq 'test') { throw 'Use check for cross-target compilation; device tests need a runner.' }
            $mobileArguments += @('--target', $Target)
        }
        if ($Action -eq 'clippy') { $mobileArguments += @('--all-targets', '--', '-D', 'warnings') }
    }
    & rustup run $Toolchain cargo @mobileArguments
    $mobileExitCode = $LASTEXITCODE
} finally {
    foreach ($mobileName in $mobileSavedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($mobileName, $mobileSavedEnvironment[$mobileName], 'Process')
    }
    Pop-Location
}
exit $mobileExitCode
