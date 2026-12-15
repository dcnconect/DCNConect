param(
    [switch]$CleanBuild
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$PythonVersion = "3.12.3"
$BuildRoot = Join-Path $PSScriptRoot "build\windows"
$BundlePath = Join-Path $PSScriptRoot "dist\DCNConect"
$VenvPath = Join-Path $PSScriptRoot ".build\venv-windows"

if ($CleanBuild) {
    # Only remove this script's isolated work directory and its own named bundle.
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $BuildRoot, $BundlePath
} elseif (Test-Path $BundlePath) {
    throw "Ya existe $BundlePath. Muévelo o ejecuta build_windows.ps1 -CleanBuild para reemplazar solo el bundle de DCNConect."
}

Write-Host "[1/5] Preparando Python $PythonVersion..."
if (-not (Test-Path (Join-Path $VenvPath "Scripts\python.exe"))) {
    $BasePython = (Get-Command py -ErrorAction Stop).Source
    & $BasePython -3.12 -m venv $VenvPath
}
$Python = Join-Path $VenvPath "Scripts\python.exe"
$ActualVersion = (& $Python -c "import platform; print(platform.python_version())").Trim()
if ($ActualVersion -ne $PythonVersion) {
    throw "Se requiere Python $PythonVersion; el entorno creado usa $ActualVersion."
}

Write-Host "[2/5] Instalando dependencias con versiones fijadas..."
& $Python -m pip install "pyserial==3.5" "pyinstaller==6.11.1"
if ($LASTEXITCODE -ne 0) { throw "Falló la instalación de dependencias." }

Write-Host "[3/5] Ejecutando pruebas unitarias offline y comprobación de sintaxis..."
& $Python -m py_compile dcnconect.py verificacion.py
if ($LASTEXITCODE -ne 0) { throw "Falló py_compile." }
& $Python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { throw "Fallaron las pruebas offline." }

Write-Host "[4/5] Construyendo DCNConect en modo onedir..."
New-Item -ItemType Directory -Force -Path (Split-Path $BundlePath), $BuildRoot | Out-Null
& $Python -m PyInstaller --clean --noconfirm --distpath (Join-Path $PSScriptRoot "dist") --workpath $BuildRoot DCNConect.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller terminó con error." }

Write-Host "[5/5] Comprobando ejecutable y recursos empaquetados..."
$Exe = Join-Path $BundlePath "DCNConect.exe"
if (-not (Test-Path $Exe)) { throw "No se generó $Exe" }
$InternalPath = Join-Path $BundlePath "_internal"
foreach ($Resource in @("fadal_background.png", "Fadal_VMC_4020_Comunicacion_Serial.txt", "Manual_del_Usuario.pdf")) {
    if (-not (Test-Path (Join-Path $InternalPath $Resource))) {
        throw "Falta el recurso empaquetado: $Resource"
    }
}
Write-Host "Bundle generado: $BundlePath" -ForegroundColor Green
Write-Host "Compilación validada sin hardware; esto no demuestra soporte ni funcionamiento con hardware real."
