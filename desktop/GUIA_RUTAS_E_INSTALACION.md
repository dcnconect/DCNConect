# Guía de rutas, instalación y validación — DCNConect Desktop

## Alcance y compatibilidad

Desde fuente, la aplicación se ejecuta con Python 3.10 o posterior, Tkinter y pyserial. La disponibilidad de Tkinter/pyserial, permisos del puerto, drivers del adaptador y configuración del sistema condicionan su funcionamiento. Los paquetes Linux se compilan en Ubuntu 22.04 y requieren glibc 2.35 o posterior; Raspberry Pi OS Bullseye/glibc 2.31 queda fuera del baseline. El paquete ARM64 requiere Raspberry Pi OS u otra distribución ARM64 con glibc 2.35 o posterior. Windows está limitado a x64. No se afirma soporte para Win32/x86 ni para “cualquier PC”; cada combinación concreta de sistema, controlador y adaptador requiere validación.

El workflow de releases genera `DCNConect-Desktop-Windows-x64.zip`, `DCNConect-Desktop-Linux-x86_64.tar.gz` y `DCNConect-Desktop-Linux-ARM64.tar.gz`. Los archivos solo deben descargarse desde una release cuyo workflow haya terminado correctamente; cada release publica también hashes SHA-256. No se ha validado aquí una transmisión en una máquina CNC real ni todas las combinaciones de sistema/adaptador.

## Rutas de configuración y registros

La configuración se guarda bajo un nombre exclusivo de esta aplicación (`dcnconect-desktop`) para no reutilizar ni sobrescribir archivos de la aplicación principal DCNConect. Los archivos de configuración se escriben en un temporal único dentro del directorio de destino y se reemplazan atómicamente.

- **Windows:** `%APPDATA%\dcnconect-desktop` o `%LOCALAPPDATA%\dcnconect-desktop`; registros bajo `%LOCALAPPDATA%\dcnconect-desktop\logs`.
- **Linux y otros sistemas tipo Unix:** `$XDG_CONFIG_HOME/dcnconect-desktop` o `~/.config/dcnconect-desktop`; registros bajo `$XDG_STATE_HOME/dcnconect-desktop/logs` o `~/.local/state/dcnconect-desktop/logs`.
- **Respaldo:** `~/.dcnconect-desktop` y, si no se puede escribir en ubicaciones candidatas, un directorio temporal del sistema con nombre propio de la app.

Las rutas efectivas aparecen en el registro de inicio. La carpeta del programa NC es seleccionada por el operador y no se copia a la carpeta de configuración.

## Perfil de comunicación

Para el control Fadal 88HS, la interfaz restringe la velocidad a 2400, 4800, 9600, 19200 o 38400 baudios (9600 predeterminado), formato 7E1 y XON/XOFF. El lector manual de la aplicación procesa los bytes XON/XOFF; el driver serie se abre sin su propio procesamiento XON/XOFF para evitar que consuma esos bytes antes del lector.

La secuencia documentada para `TA,1` es: pulsa **Enviar** en la PC; cuando la app muestre que está esperando XON, introduce `TA,1` en la CNC. Esperar XON es solo una condición de inicio del envío en el software: no acredita recepción completa ni aceptación, inicio de ciclo o ejecución por la CNC.

Se transmite exactamente una línea por bloque, con una pausa ajustable de 5–5000 ms (10 ms predeterminados) y timeout XON/XOFF de 1–120 s (120 s predeterminados). Durante la línea, la app escribe y vacía el driver byte por byte, consultando XOFF antes del siguiente byte. Una espera XOFF sin XON al vencer el timeout produce error. Las escrituras parciales se completan si el driver informa progreso; una respuesta de 0/ningún progreso o una excepción produce error. La detención no puede retirar bytes que ya hayan salido al puerto y un byte ya en tránsito puede ser irreversible.

## Análisis del programa

Antes de enviar, se exige un análisis asociado a la ruta resuelta, SHA-256 del contenido y parámetros relevantes. Al iniciar el envío la app vuelve a leer el archivo. Si cambió la ruta, el contenido o la configuración desde el análisis, no transmite y solicita analizar de nuevo. Dos archivos con el mismo nombre base no se consideran equivalentes.

La interfaz y el log muestran también un segundo SHA-256: el de los bytes ASCII/CRLF normalizados que efectivamente se entregarán al puerto. El primer hash identifica el archivo origen; el segundo identifica la representación TX en memoria. Ninguno acredita recepción, almacenamiento o ejecución en la CNC.

El preflight rechaza datos no ASCII, caracteres de control (incluidos XON/XOFF), tabuladores y líneas de más de 255 caracteres antes del envío. Algunas comprobaciones de G-code ignoran comentarios entre paréntesis y desde `;` hasta fin de línea. Son comprobaciones básicas, no un verificador completo: no garantizan sintaxis, seguridad, recepción, aceptación ni ejecución apropiada en la máquina.

El análisis se ejecuta en la interfaz y el programa/líneas/bloques se cargan en memoria; no es streaming. Se rechazan archivos mayores de 16 MiB o de 250 000 líneas para reducir riesgo de agotamiento de memoria. No se ha medido el consumo exacto, especialmente en Raspberry Pi de poca RAM; no se afirma soporte para tamaños arbitrarios.

## Smoke test y pruebas automatizadas

Desde el directorio `desktop/`, con Python y dependencias instaladas:

```bash
python dcnconect_desktop.py --self-test
```

El smoke test importa Tkinter y pyserial y ejercita algunas funciones puras. No abre GUI, puerto serie o CNC ni transmite. Las pruebas automatizadas de `tests/desktop/` usan fakes y también se ejecutan sin hardware. La consola visual conserva hasta 5 000 líneas y la cola de eventos hasta 10 000; los registros RX/TX de la sesión se escriben en el archivo de log mientras el driver lo permita.

Antes de usar en producción se requiere validar de manera controlada con el modelo/control, cable, adaptador y entorno concretos, confirmando el flujo XON/XOFF y los tiempos en la CNC real. Mantén supervisión del operador y el procedimiento de seguridad local; ni el preflight ni las pruebas sin hardware sustituyen esa validación.
