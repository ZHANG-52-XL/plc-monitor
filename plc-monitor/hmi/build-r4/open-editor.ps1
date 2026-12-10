param([switch]$NoOpen)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$log = Join-Path $root 'launcher.log'
$starter = Join-Path $root 'runtime/scripts/start_editor.py'
$session = Join-Path $root 'session/session.json'
function Probe($exe, $prefix) {
    try {
        & $exe @prefix -c "import sys; import PIL; sys.exit(0 if sys.version_info >= (3,12) else 1)" *> $null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}
try {
    $chosen = $null
    $prefix = @()
    $candidates = @(
        (Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs/Python/Python313/python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs/Python/Python312/python.exe')
    )
    $buddy = Join-Path $env:USERPROFILE '.workbuddy/binaries/python/versions'
    if (Test-Path -LiteralPath $buddy) {
        $candidates += @(Get-ChildItem -LiteralPath $buddy -Directory | Sort-Object Name -Descending | ForEach-Object { Join-Path $_.FullName 'python.exe' })
    }
    foreach ($candidate in $candidates) {
        if ((Test-Path -LiteralPath $candidate) -and (Probe $candidate @())) { $chosen = $candidate; break }
    }
    if (-not $chosen) {
        $py = Get-Command py -ErrorAction SilentlyContinue
        if ($py -and (Probe $py.Source @('-3'))) { $chosen = $py.Source; $prefix = @('-3') }
    }
    if (-not $chosen) {
        $python = Get-Command python -ErrorAction SilentlyContinue
        if ($python -and (Probe $python.Source @())) { $chosen = $python.Source }
    }
    if (-not $chosen) { throw 'Python 3.12+ with Pillow is required. A Store alias is not a Python interpreter.' }
    $argv = @('-X', 'utf8', $starter, '--session', $session)
    if ($NoOpen) { $argv += '--no-open' }
    & $chosen @prefix @argv 2>&1 | Tee-Object -FilePath $log
    if ($LASTEXITCODE -ne 0) { throw "Editor exited with code $LASTEXITCODE. See launcher.log." }
} catch {
    $_.Exception.Message | Add-Content -LiteralPath $log -Encoding UTF8
    Write-Host $_.Exception.Message
    exit 1
}
