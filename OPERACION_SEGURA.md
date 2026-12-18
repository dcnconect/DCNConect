# DCNConect — operación guiada y segura

## Propósito

Esta edición separa cuatro hechos que antes podían confundirse:

1. El adaptador USB existe.
2. El puerto serie está disponible.
3. Los bytes fueron transportados.
4. El control almacenó exactamente el programa.

Solo el cuarto estado puede mostrarse como **PROGRAMA VERIFICADO**. Abrir el puerto, ver TXD/RXD, terminar de escribir bytes o recibir un `ACK` de bloques no equivale por sí solo a que el programa haya sido almacenado correctamente.

La aplicación no controla movimiento, homing, spindle, offsets, cambio de herramienta, refrigerante, ciclo ni ejecución de la máquina.

## Comandos del control · ENTER NEXT COMMAND

La siguiente lista es solo una referencia para comandos escritos directamente en el control Fadal; DCNConect no los introduce en el control.

- `TA,1`: recibir en memoria CNC un programa enviado desde la PC. El perfil TA de la app usa 7E1 y XON/XOFF.
- `PU,2`: enviar el programa activo del CNC a la PC. DCNConect no implementa recepción serie; usa el procedimiento/herramienta de recepción aprobados y después importa el archivo en **Verificación**.
- `DNC`: flujo directo desde la PC sin almacenamiento persistente completo. DCNConect no inicia el ciclo ni certifica que el programa se haya almacenado.
- `DNCX`: comando documentado para alta velocidad/flujo continuo en controles Fadal 88HS y posteriores, según el modelo. El perfil DNCX/XMODEM de DCNConect está deshabilitado y no implementa paquetes, ACK/NAK ni reintentos.
- `MU`: consultar memoria libre y programas cargados; `PR`: listar programas almacenados.
- `PA,#`: seleccionar el programa activo, por ejemplo `PA,1001`. Verifica el número antes de cambiarlo.
- `SETP`: modificar y guardar parámetros permanentes, incluido BAUD RATE. Confirma el valor objetivo en el manual exacto del control antes de guardar.

No interpretes esta referencia como autorización para transmitir o ejecutar un programa. Los comandos, modelos compatibles y parámetros deben confirmarse con la documentación del control y el procedimiento del taller.

## Diseño de uso

La interfaz tiene cinco pasos y un único botón de continuación destacado. El botón que parpadea en azul/cian es el siguiente paso válido:

La interfaz se abre en pantalla completa y con tipografía ampliada. **PROBAR COMUNICACIÓN** envía solamente XON/DC1 para comprobar actividad TX del adaptador y espera una respuesta; no envía bloques CNC ni comandos de movimiento. Solo una respuesta permite mostrar **CONECTADO** en verde. Si no hay respuesta, el operador debe revisar cable, adaptador, puerto y parámetros.

### 1. Modo

- La aplicación opera únicamente en **HARDWARE REAL**.
- No se conserva un modo simulación que pueda confundirse con una transmisión.
- El envío solo se habilita cuando el usuario marca la confirmación de procedimiento aprobado.
- El texto de la pantalla recuerda que DCNConect no inicia movimiento ni ciclo.

### 2. Archivo

- Pulsar **ABRIR ARCHIVO**.
- El selector solo muestra Descargas, Escritorio, carpetas DCNC y unidades USB montadas.
- El archivo original no se sobrescribe.
- La interfaz muestra nombre, tamaño y los primeros caracteres del SHA-256.
- Pulsar **CONTINUAR A REVISIÓN** cuando el archivo correcto aparezca seleccionado.

### 3. Revisión

- La vista es de solo lectura.
- Se muestran las primeras líneas, número total de líneas y hash canónico.
- No se limpian caracteres silenciosamente ni se transforma el original.
- Pulsar **CONTINUAR A ENVÍO** únicamente después de revisar la identidad del archivo.

### 4. Transporte

- Seleccionar puerto y baudios según el procedimiento documentado para el control concreto.
- El programa no declara “CNC conectado” al detectar un puerto.
- En HARDWARE hay que marcar la confirmación del procedimiento aprobado.
- El botón dice **TRANSMITIR (NO VERIFICADO)** para dejar claro el alcance.
- Durante el transporte aparece **TRANSPORTE EN CURSO**.
- Los programas grandes se procesan por streaming línea a línea; la interfaz muestra bytes, líneas, velocidad y tiempo restante.
- Si el control envía XOFF, el transporte se pausa; solo un XON lo reanuda. Si no llega en 60 segundos, se detiene con error.
- TA se bloquea cuando el tamaño supera la memoria CNC declarada. DNC se marca como flujo no persistente y no se presenta como programa almacenado.
- Al terminar aparece **TRANSPORTE COMPLETADO · recepción no verificada**.
- El botón de detener siempre permanece disponible durante el transporte.

### 5. Verificación independiente

- En un perfil de archivo almacenado, obtener una lectura posterior del programa desde el control mediante el procedimiento del taller.
- Guardar esa lectura como archivo.
- Pulsar **IMPORTAR LECTURA POSTERIOR**.
- DCNConect compara la representación canónica del original y de la lectura.
- Si coinciden, aparece **PROGRAMA VERIFICADO**.
- Si no coinciden, aparece **NO COINCIDE · NO EJECUTAR**.

La importación de lectura posterior es una comparación de contenido; no es una orden de movimiento ni una orden de ejecución.

## Modo DNC / drip-feed

Cuando el programa se ejecuta por flujo continuo y no queda almacenado completo en el control, no debe presentarse como verificable mediante lectura posterior. El perfil DNC implementado conserva el mensaje:

> Transporte DNC completado; integridad persistente del programa no verificable.

La recuperación no reanuda desde la mitad: una transferencia interrumpida debe reiniciarse desde el principio para evitar bloques repetidos o faltantes.

Ese perfil requiere un diseño separado y validado contra el manual exacto del control.

## Evidencia registrada

Los eventos se escriben en:

- `~/.local/share/DCNConect/auditoria.jsonl` en Linux/Raspberry Pi.
- `%APPDATA%/DCNConect/auditoria.jsonl` en Windows.

Se registran modo, archivo, inicio, fin, errores, estado de transporte, hash original y hash de lectura posterior.

## Reglas de seguridad

- El hardware real es el único modo de operación y siempre exige confirmación del procedimiento.
- No se improvisan cableados ni señales físicas.
- No se conectan entradas de la Raspberry Pi a circuitos de seguridad, emergencia o movimiento.
- La identificación del control y los parámetros seriales se validan con documentación del taller.
- Una pantalla verde no significa que la máquina esté lista.
- Ante discrepancia de hash, pérdida de comunicación o estado desconocido: detener, conservar el original y no ejecutar.
- Las pruebas de hardware deben realizarlas personas cualificadas y autorizadas.
