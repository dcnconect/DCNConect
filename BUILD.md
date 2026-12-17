# Compilación de DCNConect

## Builds nativos descargables

Los builds de distribución deben ejecutarse en un runner nativo: Windows x64 para el `.exe` y Linux x86_64 para el ejecutable Linux. La configuración de CI fija CPython **3.12.3**, `pyserial==3.5` y `pyinstaller==6.11.1`. PyInstaller usa modo **onedir** y UPX está desactivado para evitar falsos positivos de antivirus. No se hace compilación cruzada.

En Windows PowerShell, con el launcher `py` y CPython 3.12.3 instalados:

```powershell
.\build_windows.ps1
```

En Linux x86_64, con CPython 3.12.3:

```bash
./build_linux.sh
```

Ambos scripts crean entornos de compilación aislados, instalan las versiones fijadas, ejecutan `py_compile` y la suite unitaria antes de empaquetar, y verifican que estén los tres recursos. Las pruebas son locales y simuladas; no requieren conexión de red ni hardware.

El resultado en ambos sistemas está bajo `dist/DCNConect/`. Windows ejecuta `dist/DCNConect/DCNConect.exe`; Linux ejecuta `dist/DCNConect/DCNConect`. Los archivos de soporte se colocan en `_internal/`, al lado del módulo congelado: `fadal_background.png`, `Fadal_VMC_4020_Comunicacion_Serial.txt` y `Manual_del_Usuario.pdf`. Conserva la carpeta completa al distribuir; no copies el ejecutable solo.

Los scripts no borran una salida existente por defecto. Para reemplazar únicamente el directorio de trabajo aislado y el bundle `dist/DCNConect`, solicita explícitamente:

```powershell
.\build_windows.ps1 -CleanBuild
```

```bash
./build_linux.sh --clean-build
```

No se borra la carpeta `dist` completa. Los scripts no crean archivos zip/tar ni modifican el directorio de salida más allá de producir su bundle; el workflow de Actions arma los archivos descargables.

## Raspberry Pi / Linux ARM64 (código fuente)

El asset `DCNConect-Linux-ARM64-Source.zip` sigue siendo **solo código fuente e instrucciones**. La release también publica `DCNConect-Linux-ARM64.tar.gz`, un bundle ejecutable creado en Linux ARM64 nativo para Raspberry Pi OS de 64 bits. El archivo conserva la carpeta completa `DCNConect/`, incluido `_internal/`; ejecuta `DCNConect/DCNConect` después de extraerlo. No uses el bundle x86_64 de Linux en ARM.

Instala Raspberry Pi OS de 64 bits, Tkinter, las dependencias de compilación y CPython 3.12.3. En Debian/Raspberry Pi OS, los paquetes base para Tk y compilación suelen ser:

```bash
sudo apt update
sudo apt install -y build-essential python3-tk tk-dev zlib1g-dev libffi-dev libssl-dev libbz2-dev libreadline-dev libsqlite3-dev liblzma-dev libncurses-dev
```

Si el sistema no ofrece exactamente CPython 3.12.3, instala esa versión de CPython con un gestor o build de confianza y sus encabezados de Tk/Tcl. El ZIP deja los archivos en la raíz de la carpeta de extracción. Luego entra a esa carpeta y comprueba que el intérprete indicado devuelve `3.12.3`:

```bash
python3.12 --version
./build_linux.sh
```

Si CPython 3.12.3 tiene otro nombre o ubicación:

```bash
PYTHON_BIN=/ruta/a/python3.12.3 ./build_linux.sh
```

El script prueba el código y genera el bundle nativo en `dist/DCNConect/`. Mantén `_internal/` junto al ejecutable. Para revisar o ejecutar desde fuente, se incluyen `dcnconect.py`, `transport_utils.py`, `verificacion.py`, recursos y tests. Consulta también la documentación operativa del proyecto antes de cualquier uso autorizado.

## CI, archivos y hashes

El workflow `.github/workflows/build-release.yml` ejecuta pruebas antes de compilar en runners Windows x64 y Linux x86_64 y publica estos assets con nombres estables:

- `DCNConect-Windows-x64.zip`
- `DCNConect-Linux-x86_64.tar.gz`
- `DCNConect-Linux-ARM64.tar.gz` (ejecutable nativo para Raspberry Pi de 64 bits)
- `DCNConect-Linux-ARM64-Source.zip` (código fuente)
- `DCNConect-SHA256SUMS.txt`

El checksum cubre los tres archivos distribuibles; la lista de checksums no puede contener un hash autorreferencial. Al compilar no se prueba una máquina Fadal, puerto serial ni otro hardware real. La creación del bundle no certifica compatibilidad, recepción o funcionamiento con hardware real.
