# Despliegue de DCNConect en Raspberry Pi de producción

## 1. Alcance

Esta guía instala la aplicación DCNConect rediseñada y el módulo `verificacion.py` en una Raspberry Pi 4 con Linux. La habilidad `fadal-dcnconect-seguro` es una guía para Manus y no es un servicio que se ejecute dentro de la Raspberry Pi. En la Raspberry Pi se instalan el código de la aplicación, sus dependencias, los registros de auditoría y el script de comparación.

La instalación no configura cableado, señales del control, parámetros permanentes de la Fadal ni operación de mecanizado. Esta versión opera únicamente con **HARDWARE REAL** y exige confirmar el procedimiento aprobado.

## 2. Política de producción

El responsable del taller debe verificar el control concreto, el procedimiento serial y el adaptador autorizado antes de transmitir. La aplicación no controla homing, movimiento, spindle, offsets, cambio de herramienta, refrigerante, ciclo ni ejecución de programas.

El resultado `TRANSPORTE COMPLETADO · recepción no verificada` nunca debe tratarse como recepción confirmada. Solo una lectura posterior coincidente puede mostrar `PROGRAMA VERIFICADO`.

## 3. Requisitos

Se recomienda Raspberry Pi 4 de 64 bits, Raspberry Pi OS actualizado, usuario operativo sin privilegios de root para ejecutar DCNConect, pantalla para la interfaz gráfica y almacenamiento suficiente para los programas y la auditoría. Para la aplicación se necesita Python 3, Tkinter y `pyserial`.

No se necesita conectar la Fadal durante la instalación ni durante las pruebas iniciales.

## 4. Preparar el sistema

Ejecutar estos comandos con un usuario administrativo autorizado:

```bash
sudo apt update
sudo apt full-upgrade -y
sudo apt install -y python3 python3-venv python3-tk python3-pip unzip
```

Reiniciar si la actualización del sistema lo solicita:

```bash
sudo reboot
```

Después del reinicio, comprobar versiones:

```bash
python3 --version
python3 -m tkinter
```

La segunda orden debe abrir una ventana de prueba de Tkinter. Cerrar la ventana antes de continuar.

## 5. Instalar los archivos

Crear una ubicación de aplicación separada de los datos de usuario:

```bash
sudo mkdir -p /opt/dcnconect/app
sudo chown -R "$USER":"$USER" /opt/dcnconect
```

Copiar el paquete `DCNConect-Linux-ARM64-Source.zip` a la Raspberry Pi mediante un medio aprobado. Por ejemplo, desde otra máquina de confianza:

```bash
scp DCNConect-Linux-ARM64-Source.zip usuario@IP_DE_LA_RASPBERRY:/tmp/
```

En la Raspberry Pi:

```bash
unzip -o /tmp/DCNConect-Linux-ARM64-Source.zip -d /opt/dcnconect/app
cd /opt/dcnconect/app
```

Comprobar que existen al menos estos archivos:

```bash
test -f dcnconect.py
test -f verificacion.py
test -f requirements.txt
test -f OPERACION_SEGURA.md
```

## 6. Crear el entorno Python

```bash
cd /opt/dcnconect/app
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m py_compile dcnconect.py verificacion.py
```

La salida de `py_compile` debe terminar sin errores. Salir del entorno cuando sea necesario:

```bash
deactivate
```

## 7. Permisos del puerto serie

No añadir el usuario al grupo `dialout` hasta que se haya aprobado el uso de HARDWARE. Cuando el responsable autorice esa etapa, el administrador puede ejecutar:

```bash
sudo usermod -aG dialout "$USER"
```

Cerrar completamente la sesión gráfica y volver a iniciarla para aplicar el grupo. Confirmar el grupo con:

```bash
groups
```

No interpretar que pertenecer a `dialout` significa que la Fadal está conectada o preparada.

## 8. Primera prueba obligatoria: validación offline

Esta edición **no incluye modo de simulación**. No uses la interfaz para ensayar transmisiones sin un control y un adaptador reales preparados según un procedimiento aprobado. La instalación se comprueba primero con pruebas locales que no abren puertos:

```bash
cd /opt/dcnconect/app
. .venv/bin/activate
python -m py_compile dcnconect.py verificacion.py transport_utils.py
python -m unittest discover -s tests -v
```

No conectes la Fadal ni concedas acceso al puerto serie durante estas pruebas. Una prueba unitaria exitosa valida el software aislado; no certifica el cable, el adaptador ni el control.

## 9. Probar el verificador sin hardware

Crear dos archivos de prueba:

```bash
mkdir -p /opt/dcnconect/pruebas/{programas,lecturas}
printf '%%\nO1001\nG01 X10.000 F100\nM30\n%%\n' > /opt/dcnconect/pruebas/programas/pieza01.nc
sed 's/$/\r/' /opt/dcnconect/pruebas/programas/pieza01.nc > /opt/dcnconect/pruebas/lecturas/pieza01_readback_ok.nc
sed 's/X10.000/X10.100/' /opt/dcnconect/pruebas/programas/pieza01.nc > /opt/dcnconect/pruebas/lecturas/pieza01_readback_mal.nc
```

El caso equivalente debe devolver código `0`:

```bash
/opt/dcnconect/app/.venv/bin/python /opt/dcnconect/app/verificacion.py \
  /opt/dcnconect/pruebas/programas/pieza01.nc \
  /opt/dcnconect/pruebas/lecturas/pieza01_readback_ok.nc
printf 'Código: %s\n' "$?"
```

Debe mostrar `PROGRAMA VERIFICADO`.

El caso alterado debe devolver código `1`:

```bash
/opt/dcnconect/app/.venv/bin/python /opt/dcnconect/app/verificacion.py \
  /opt/dcnconect/pruebas/programas/pieza01.nc \
  /opt/dcnconect/pruebas/lecturas/pieza01_readback_mal.nc
printf 'Código: %s\n' "$?"
```

Debe mostrar `NO COINCIDE · NO EJECUTAR`.

## 10. Lanzador de escritorio opcional

Crear un lanzador únicamente después de completar las pruebas offline:

```bash
mkdir -p ~/.local/share/applications
cat > ~/.local/share/applications/dcnconect.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=DCNConect
Comment=Transferencia Fadal guiada y segura
Exec=/opt/dcnconect/app/.venv/bin/python /opt/dcnconect/app/dcnconect.py
Path=/opt/dcnconect/app
Terminal=false
Categories=Utility;
EOF
```

La aplicación abre en **HARDWARE REAL** con la confirmación del procedimiento desmarcada. El lanzador no inicia una transferencia automáticamente.

## 11. No instalar como servicio de arranque

No crear un servicio `systemd` que transmita, abra automáticamente el puerto o verifique el archivo más reciente. La selección de la lectura posterior debe ser explícita para evitar comparar el archivo equivocado. Una aplicación gráfica iniciada por el usuario es preferible para este flujo.

Si se requiere iniciar la interfaz al entrar en el escritorio, puede abrirse la ventana de DCNConect; nunca debe configurarse una transmisión automática.

## 12. Control de versiones y actualización

Antes de reemplazar una instalación, cerrar DCNConect y conservar una copia de la aplicación y de los datos:

```bash
sudo cp -a /opt/dcnconect/app "/opt/dcnconect/app.backup.$(date +%Y%m%d_%H%M%S)"
cp -a ~/.local/share/DCNConect "${HOME}/DCNConect.backup.$(date +%Y%m%d_%H%M%S)" 2>/dev/null || true
```

Instalar la nueva versión en una carpeta temporal, ejecutar `py_compile` y repetir todas las pruebas offline antes de sustituir `/opt/dcnconect/app`. No sobrescribir programas CNC originales.

## 13. Auditoría y respaldos

Los datos de aplicación se guardan normalmente en:

```text
~/.local/share/DCNConect/
```

La auditoría de la aplicación está en:

```text
~/.local/share/DCNConect/auditoria.jsonl
```

Respaldar los datos sin eliminar el original:

```bash
tar -czf "$HOME/DCNConect-backup-$(date +%Y%m%d_%H%M%S).tar.gz" \
  "$HOME/.local/share/DCNConect"
```

No incluir credenciales, claves privadas ni archivos temporales en un respaldo compartido.

## 14. Habilitación controlada de HARDWARE

Solo después de aprobar la instalación, las pruebas offline y el procedimiento del taller:

1. Identificar la revisión exacta del control Fadal.
2. Confirmar la tabla `CD,#` y el protocolo en su documentación.
3. Confirmar el adaptador y el cable mediante el esquema aprobado.
4. Verificar que el perfil `TA · programa almacenado` sea realmente el perfil previsto.
5. Confirmar 7E1, hardware handshaking desactivado y el ajuste de XON/XOFF que corresponda al protocolo documentado.
6. Conectar el hardware únicamente con el equipo apagado o en la condición indicada por el procedimiento del taller.
7. Ejecutar una prueba controlada con un archivo no destinado a mecanizado.
8. Obtener una lectura posterior del control.
9. Importarla en DCNConect y exigir coincidencia de hash.
10. Registrar el resultado y detener la prueba ante cualquier discrepancia.

El perfil DNC/PU está disponible como flujo continuo no persistente con XON/XOFF; debe validarse primero con el control concreto. DNCX/XMODEM permanece bloqueado hasta implementar y validar flujo de bloques, ACK/NAK, checksum, reintentos y finalización.

## 15. Criterio de aceptación

La instalación se considera lista para producción de software cuando:

- la aplicación abre en HARDWARE REAL con la confirmación del procedimiento desmarcada;
- `py_compile` no produce errores;
- el caso CRLF/LF se verifica;
- una modificación real produce `NO COINCIDE · NO EJECUTAR`;
- la auditoría se crea correctamente;
- no existe transmisión automática;
- el programa no muestra “CNC conectado” solo por detectar el puerto;
- HARDWARE y los perfiles no implementados permanecen bloqueados hasta aprobación.

La instalación no se considera certificada para mecanizado únicamente por completar estos pasos.
