$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "[1/5] Creando entorno virtual..."
if (-not (Test-Path ".venv-win")) {
    py -3 -m venv .venv-win
}

$Python = Join-Path $PSScriptRoot ".venv-win\Scripts\python.exe"
$Pip = Join-Path $PSScriptRoot ".venv-win\Scripts\pip.exe"
$PyInstaller = Join-Path $PSScriptRoot ".venv-win\Scripts\pyinstaller.exe"

Write-Host "[2/5] Actualizando herramientas..."
& $Pip install --upgrade pip wheel
& $Pip install "pyserial>=3.5,<4" "pyinstaller>=6,<7"

Write-Host "[3/5] Validando sintaxis..."
& $Python -m py_compile dcnconect.py verificacion.py

Write-Host "[4/5] Limpiando compilaciones anteriores..."
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue build, dist

Write-Host "[5/5] Construyendo DCNConect.exe..."
& $PyInstaller --clean --noconfirm DCNConect.spec

$Exe = Join-Path $PSScriptRoot "dist\DCNConect.exe"
if (-not (Test-Path $Exe)) {
    throw "No se generó $Exe"
}

Write-Host "EXE generado: $Exe" -ForegroundColor Green
Write-Host "Importante: el EXE opera con hardware real y exige procedimiento aprobado. No certifica recepción sin lectura posterior."
