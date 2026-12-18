# DCNConect
 ![CNC](cnc.png)
 🔗 https://gooey.ai/2/keyRb
Herramienta multiplataforma para preparar y transportar programas CNC por RS-232 en una instalación Fadal autorizada. Esta edición está diseñada para Raspberry Pi/Linux y Windows con un flujo guiado de cinco pasos.

> **Hardware real.** DCNConect no tiene modo simulación y no controla ejes, homing, spindle, offsets, herramientas, refrigerante, ciclo ni ejecución. El envío de bytes no prueba que el control haya almacenado el programa. Lee [`OPERACION_SEGURA.md`](OPERACION_SEGURA.md) antes de conectar hardware.

> **Aplicación separada:** el Desktop Kit de [`desktop/`](desktop/) es otra app independiente, con interfaz y flujo de transmisión diferentes. Las afirmaciones siguientes sobre streaming, copia temporal, cinco pasos y comparación posterior corresponden a esta app principal y **no** describen el Desktop Kit. Desktop prepara el archivo en memoria, lo limita a 16 MiB/250 000 líneas, transmite una línea por vez mediante su flujo TA y no compara una lectura posterior ni puede mostrar `PROGRAMA VERIFICADO`. Muestra el SHA-256 del archivo y el de los bytes normalizados que entrega localmente al puerto; ninguno confirma que la CNC los almacenó o ejecutó.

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

El perfil TA implementa 7E1 y control XON/XOFF explícito. La velocidad se selecciona dentro de la tabla documentada de códigos `CD,#`. La app ofrece envío DNC por flujo no persistente, pero no integra receptor serie PU; una lectura externa se importa después para comparar. DNCX/XMODEM permanece deshabilitado mientras no se implemente y valide ese protocolo específico.

La aplicación guía al operador por cinco pasos: confirmar el procedimiento, seleccionar el archivo, revisar identidad y formato, preparar el transporte y comparar una lectura posterior. Solo la coincidencia de esa lectura puede mostrar **PROGRAMA VERIFICADO**.

## Comandos del control · ENTER NEXT COMMAND

Estos comandos se escriben en el control Fadal; DCNConect no los envía ni inicia el ciclo de la máquina.

| Comando | Referencia |
| --- | --- |
| `TA,1` | Recibir en la memoria del CNC un programa enviado desde la PC. |
| `PU,2` | Enviar a la PC el programa activo. Esta versión no recibe por RS-232: usa el procedimiento/software de recepción aprobado y luego importa el archivo en **Verificación**. |
| `DNC` | Ejecutar un programa largo por flujo directo desde la PC, sin almacenarlo completo en memoria. La app no inicia el ciclo y el flujo no es persistente. |
| `DNCX` | Referencia del control para alta velocidad/flujo continuo en Fadal 88HS y posteriores, según el control. El perfil DNCX/XMODEM de DCNConect sigue deshabilitado y no debe usarse desde la app. |
| `MU` | Mostrar memoria disponible y programas cargados. |
| `PR` | Listar programas almacenados. |
| `PA,#` | Activar un programa concreto, por ejemplo `PA,1001`; confirmar el número antes de cambiar el programa activo. |
| `SETP` | Cambiar y guardar parámetros permanentes, incluido BAUD RATE. Verificar los valores con el manual del control antes de guardar. |

La lista es una referencia, no sustituye el manual específico de la revisión del control ni el procedimiento del taller. Para el proceso seguro de transmisión y comparación posterior, consulta [`OPERACION_SEGURA.md`](OPERACION_SEGURA.md).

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
