param(
    [string]$EnvFile = ".env",
    [switch]$OneFile,
    [switch]$InstallDependencies
)

$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $python)) {
        py -3 -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw "Could not create the build environment." }
        $InstallDependencies = $true
    }
    if ($InstallDependencies) {
        & $python -m pip install -r requirements.txt -r requirements-build.txt
        if ($LASTEXITCODE -ne 0) { throw "Could not install build dependencies." }
    }
    if (-not (Test-Path -LiteralPath $EnvFile)) {
        throw "Configuration not found: $EnvFile. Copy .env.example to .env first."
    }
    $buildArguments = @("build.py", "--env", $EnvFile)
    if ($OneFile) { $buildArguments += "--onefile" }
    & $python @buildArguments
    if ($LASTEXITCODE -ne 0) { throw "Printium build failed. Use -InstallDependencies for the first build." }
} finally {
    Pop-Location
}
