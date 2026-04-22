$ErrorActionPreference = "Stop"

$pythonExe = "C:\Users\bae\AppData\Local\Programs\Python\Python313\python.exe"
$pythonCmd = Get-Command python -ErrorAction SilentlyContinue

if (Test-Path $pythonExe) {
    & $pythonExe -m PyInstaller --clean --noconfirm qr_scanner.spec
    exit $LASTEXITCODE
}

if (-not $pythonCmd -or $pythonCmd.Source -like "*WindowsApps*") {
    throw "실제 Python이 설치되어 있지 않거나 Windows Store 별칭만 연결되어 있습니다. python.org 배포판을 먼저 설치해 주세요."
}

python -m PyInstaller --clean --noconfirm qr_scanner.spec
