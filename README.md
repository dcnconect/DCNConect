# DCNConect
 ![CNC](cnc.png)
 🔗 https://gooey.ai/2/keyRb
Herramienta multiplataforma para preparar y transportar programas CNC por RS-232 en una instalación Fadal autorizada. Esta edición está diseñada para Raspberry Pi/Linux y Windows con un flujo guiado de cinco pasos.

> **Hardware real.** DCNConect no tiene modo simulación y no controla ejes, homing, spindle, offsets, herramientas, refrigerante, ciclo ni ejecución. El envío de bytes no prueba que el control haya almacenado el programa. Lee [`OPERACION_SEGURA.md`](OPERACION_SEGURA.md) antes de conectar hardware.

## Mejoras para archivos extensos

- La transmisión procesa el programa por líneas; no carga el archivo completo en memoria.
- Antes de abrir el puerto, crea en segundo plano una copia temporal por bloques de 1 MiB y compara su SHA-256 con el archivo revisado. Si cambió o la copia falla, cancela antes de abrir el puerto.
- La comparación posterior usa exactamente la copia transmitida, no una ruta de origen que pudo cambiar.
- El progreso visual se actualiza como máximo cuatro veces por segundo, en vez de encolar una actualización por cada línea.
- Se aplica un retardo mínimo conservador de 35 ms por bloque, ajustable hasta 100 ms si el control necesita más margen.
- Comprueba escrituras parciales, comunica errores de lectura XON/XOFF y permite solicitar detención. La detención no retira bytes ya entregados al adaptador.
- No hay reanudación desde la mitad: ante una interrupción, revisa el estado del control y reinicia solo conforme al procedimiento autorizado.

Estas medidas hacen más controlado el manejo del archivo dentro de la aplicación, pero **no garantizan** que una máquina, adaptador, cable o enlace físico no pierda comunicación. La prueba del canal solo informa si se recibieron datos después de XON/DC1; no identifica la máquina ni confirma que esté lista.

## Perfiles seriales

El perfil TA implementa 7E1 y control XON/XOFF explícito. La velocidad se selecciona dentro de la tabla documentada de códigos `CD,#`. DNC/PU se muestra como transporte no persistente y no declara que el programa esté almacenado. DNCX/XMODEM permanece deshabilitado mientras no se implemente y valide ese protocolo específico.

La aplicación guía al operador por cinco pasos: confirmar el procedimiento, seleccionar el archivo, revisar identidad y formato, preparar el transporte y comparar una lectura posterior. Solo la coincidencia de esa lectura puede mostrar **PROGRAMA VERIFICADO**.

## Instalación desde el código fuente

Los paquetes portables para Windows x64 y Linux x86_64 se publican en la [página de descargas](https://dcnconect.github.io/DCNConect/) y en [GitHub Releases](https://github.com/dcnconect/DCNConect/releases). Para Raspberry Pi/Linux ARM64 se ofrece un paquete nativo para Raspberry Pi OS de 64 bits; el código fuente también sigue disponible. Consulta [`BUILD.md`](BUILD.md) para compilar.

![CNC](cnc.png)

Para ejecutar desde el código fuente se necesita Python 3, Tkinter y un adaptador RS-232 compatible. Esta edición funciona con HARDWARE REAL y no incluye modo de simulación.

### Windows

Instala Python con Tcl/Tk incluido y ejecuta en PowerShell desde la carpeta del proyecto:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python dcnconect.py
```

### Raspberry Pi / Debian / Ubuntu

```bash
sudo apt install python3-tk python3-venv
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python dcnconect.py
```

La aplicación abre en una ventana redimensionable; `F11` alterna pantalla completa. En Linux, autoriza el puerto serie según la política del sistema y del taller.

## Pruebas automáticas

Las pruebas usan datos locales y puertos simulados; no transmiten a hardware real.

```bash
python -m unittest discover -s tests -v
```

El archivo `programa_prueba_extenso.nc` contiene bloques `G04 P0.001` para pruebas de laboratorio. **No debe ejecutarse en producción**; cualquier prueba de transmisión real debe seguir el procedimiento autorizado del taller.

## Registro

La auditoría se guarda en `~/.local/share/DCNConect/auditoria.jsonl` en Linux/Raspberry Pi y en `%APPDATA%/DCNConect/auditoria.jsonl` en Windows.

Consulta [OPERACION_SEGURA.md](OPERACION_SEGURA.md) antes de usar el perfil HARDWARE.
