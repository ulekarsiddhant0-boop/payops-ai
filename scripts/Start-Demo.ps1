param(
    [ValidateRange(1024, 65535)]
    [int] $Port = 8000
)

$ErrorActionPreference = 'Stop'
$payopsRoot = Split-Path -Parent $PSScriptRoot
$payopsPython = Get-Command python.exe -All -ErrorAction SilentlyContinue |
    Where-Object { $_.Source -notlike '*\Microsoft\WindowsApps\*' } |
    Select-Object -First 1
$payopsVenv = Join-Path $payopsRoot '.venv/Scripts/python.exe'
$existingRepo = Join-Path (Split-Path -Parent $payopsRoot) 'ledger-engine'
$payopsExistingPython = Join-Path $existingRepo '.dev/pgsql/pgAdmin 4/python/python.exe'
$payopsPackagePath = $null

if (Test-Path -LiteralPath $payopsVenv) {
    $payopsExecutable = $payopsVenv
} elseif ($payopsPython) {
    $payopsExecutable = $payopsPython.Source
} elseif (Test-Path -LiteralPath $payopsExistingPython) {
    foreach ($candidate in @('.dev/reviewer-python', '.dev/python')) {
        $module = Join-Path $payopsRoot "$candidate/uvicorn/__init__.py"
        if (Get-Content -LiteralPath $module -TotalCount 1 -ErrorAction SilentlyContinue) {
            $payopsPackagePath = Join-Path $payopsRoot $candidate
            break
        }
    }
    if (-not $payopsPackagePath) {
        throw 'Set up Python 3.13 and the application requirements as described in README.md.'
    }
    $payopsExecutable = $payopsExistingPython
} else {
    throw 'Set up Python 3.13 and the application requirements as described in README.md.'
}

Push-Location -LiteralPath $payopsRoot
try {
    if (-not (Test-Path -LiteralPath 'frontend/dist/index.html')) {
        throw 'Build the frontend with npm --prefix frontend run build before starting the demo.'
    }
    if ($payopsPackagePath) {
        & $payopsExecutable -c "import sys; sys.path[:0]=[sys.argv[2],'backend']; import uvicorn; uvicorn.run('app.main:app',host='127.0.0.1',port=int(sys.argv[1]),access_log=False)" $Port $payopsPackagePath
    } else {
        & $payopsExecutable -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port $Port --no-access-log
    }
    if ($LASTEXITCODE -ne 0) {
        throw "PayOps AI exited with code $LASTEXITCODE."
    }
} finally {
    Pop-Location
}
