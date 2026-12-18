# DCNConect Desktop

Aplicación de escritorio independiente para enviar programas de código G por RS-232 a una Fadal VMC 4020 con control 88HS. El workflow de releases genera paquetes portables Windows x64, Linux x86_64 y Linux ARM64; solo están disponibles cuando el build y la publicación de la release concluyen correctamente.

## Requisitos y compatibilidad

Para ejecutar desde fuente se requiere Python 3.10 o posterior, Tkinter y `pyserial`. En Linux, Tkinter y pyserial pueden instalarse desde los paquetes de la distribución; en Windows deben estar disponibles en la instalación de Python utilizada. La compatibilidad depende también del adaptador USB–RS-232, su controlador, el cableado y los permisos del puerto.

Los paquetes Linux se compilan en Ubuntu 22.04 y requieren glibc 2.35 o posterior; no se consideran compatibles con sistemas más antiguos como Raspberry Pi OS Bullseye/glibc 2.31. El workflow comprueba el máximo símbolo glibc requerido y las dependencias dinámicas antes de aceptar el artefacto. En Raspberry Pi, se requiere ARM64 y un sistema con glibc 2.35 o posterior. Windows está limitado a x64. No se afirma compatibilidad con Win32/x86 ni con cualquier PC; las combinaciones concretas de sistema, driver y adaptador requieren validación en cada entorno.

## Ejecución desde el código fuente

```bash
pip install -r requirements.txt
python dcnconect_desktop.py
```

En Linux puede ser necesario instalar Tkinter y pyserial con el gestor de paquetes de la distribución.

## Ejecución de paquetes de release

En Windows x64, extrae `DCNConect-Desktop-Windows-x64.zip` y abre `DCNConect-Desktop-Windows-x64.exe`.

En Linux, extrae el archivo en una carpeta y ejecuta desde esa misma carpeta. Los paquetes incluyen el ejecutable y sus bibliotecas auxiliares:

```bash
# Linux x86_64
tar -xzf DCNConect-Desktop-Linux-x86_64.tar.gz
chmod +x DCNConect-Desktop-Linux-x86_64
./DCNConect-Desktop-Linux-x86_64

# Linux ARM64 / Raspberry Pi
tar -xzf DCNConect-Desktop-Linux-ARM64.tar.gz
chmod +x DCNConect-Desktop-Linux-ARM64
./DCNConect-Desktop-Linux-ARM64
```

El directorio `_internal` debe permanecer junto al ejecutable. El paquete ARM64 no funciona en sistemas Raspberry Pi de 32 bits.

## Smoke test sin GUI ni CNC

Después de instalar las dependencias, se puede comprobar que la aplicación importa Tkinter y pyserial y que ciertas funciones puras funcionan, sin abrir la ventana, abrir un puerto ni transmitir:

```bash
python dcnconect_desktop.py --self-test
```

El código de salida es `0` si pasan las comprobaciones y `1` si falla alguna. Este smoke test sirve también como verificación de imports en el entorno de Python que se esté usando, pero no sustituye una prueba de la interfaz ni con hardware.

## Perfil y uso

El perfil serie disponible para 88HS se limita a 2400, 4800, 9600, 19200 o 38400 baudios, 7E1 y XON/XOFF. La aplicación procesa XON/XOFF con su lector serie; el driver no debe consumir esos bytes.

Para la secuencia de `TA,1`, pulsa **Enviar** en la PC y, cuando la aplicación indique que espera XON, introduce `TA,1` en la CNC. Esto no demuestra ni garantiza que la CNC haya aceptado el programa o iniciado un ciclo. Supervisa la máquina y sigue el procedimiento aplicable en el taller.

El análisis es un preflight básico: rechaza contenido no ASCII, caracteres de control (incluidos XON/XOFF), tabuladores y líneas de más de 255 caracteres, y revisa algunas reglas de formato. No valida la seguridad, la sintaxis completa, la cinemática, las herramientas, los offsets ni la idoneidad del programa. Un resultado aprobado no garantiza recepción, aceptación o ejecución correcta.

La app conserva el SHA-256 del archivo origen para invalidar el análisis si cambia la fuente, y muestra por separado el SHA-256 exacto de la representación ASCII/CRLF en bloques que entregará al puerto. Ese hash identifica los bytes TX locales: no demuestra que la CNC los haya recibido, almacenado o ejecutado.

El archivo se analiza en la interfaz y se prepara en memoria; no es streaming. Para evitar agotar memoria, la aplicación rechaza archivos de más de 16 MiB o 250 000 líneas. El consumo y la respuesta de la interfaz no se han medido con todos los equipos, especialmente Raspberry Pi de poca RAM. No se afirma soporte para tamaños arbitrarios.

## Pruebas y límites

Las pruebas automatizadas usan fakes y no necesitan una máquina CNC. La app consulta XON/XOFF entre bytes y espera a que el driver vacíe cada byte; si XON no vuelve dentro del timeout configurado, marca error. Esto limita la cantidad de datos pendientes en el driver, pero no puede retirar un byte que ya salió ni sustituye una prueba real. La transmisión, los tiempos, el cableado y el comportamiento del 88HS deben verificarse de forma controlada con la CNC real y personal cualificado antes de confiar en el flujo.
