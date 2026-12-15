# Manual de pruebas de DCNConect — hardware real y archivos grandes

## Alcance

Esta versión no tiene modo simulación. Las pruebas de transmisión deben hacerse con una Fadal autorizada, el cable correcto y un programa de prueba que no active movimiento peligroso. DCNConect no controla movimiento, spindle, offsets, herramientas ni ciclo.

## Prueba básica TA

1. Conecta el adaptador USB-RS232 y confirma el puerto detectado.
2. Abre DCNConect y confirma el procedimiento del taller.
3. Selecciona un archivo `.nc`, `.cnc`, `.tap` o `.txt` desde Descargas, Escritorio, DCNC o una unidad USB.
4. Revisa `%`, `Oxxxx`, `M2/M30`, tamaño, líneas y SHA-256.
5. Selecciona el puerto USB autorizado, baudios y el perfil `TA · programa almacenado`.
6. Introduce la memoria libre del CNC en KB si se conoce. TA se bloqueará si el archivo excede ese valor.
7. Ajusta el retardo inicial a 35 ms por bloque.
8. Prepara el control según el procedimiento aprobado y pulsa `TRANSMITIR TA`.
9. Confirma que la aplicación espere XON/DC1 antes de enviar.
10. Comprueba el progreso por bytes, líneas, velocidad y tiempo restante.
11. Ejecuta una lectura posterior PU y usa `IMPORTAR LECTURA POSTERIOR`.
12. Solo acepta `PROGRAMA VERIFICADO` si los hashes coinciden.

## Prueba de XON/XOFF

Para una prueba controlada, provoca una pausa desde el control o usa un equipo de laboratorio que envíe XOFF. La interfaz debe mostrar `TRANSPORTE PAUSADO`. Al enviar XON debe mostrar `TRANSPORTE EN CURSO` y continuar. Si no llega XON en 60 segundos, el transporte debe terminar con error.

## Prueba de archivos grandes

Crea un programa de prueba grande, válido y seguro. Antes de transmitir:

- Comprueba que la vista previa no se congele y que el programa no se cargue completo en memoria.
- Confirma que el tamaño y número de líneas sean razonables.
- Introduce la memoria libre del control.
- Usa 50–100 ms si aparece `BUFFER OVERFLOW`.
- Reduce la velocidad a 9600 si el control pierde bloques.
- No uses reanudación desde la mitad: una interrupción debe reiniciarse desde el principio.

## Prueba DNC

El perfil `DNC/PU · flujo o lectura` envía el archivo por streaming sin declararlo almacenado. Antes de usarlo, prepara el control en modo DNC conforme a su manual exacto. El resultado esperado es:

```text
DNC COMPLETADO · integridad persistente no verificable
```

DNC no debe mostrar `PROGRAMA VERIFICADO` mediante PU porque no garantiza que exista una copia persistente completa. `DNCX · XMODEM` permanece bloqueado hasta validar el protocolo específico.

## Evidencia que debe conservarse

La auditoría registra modo, archivo, hash, puerto, baudios, perfil, retardo, inicio, fin, pausas XOFF/XON, errores y resultado. Ante pérdida de comunicación, discrepancia de hash o estado desconocido: detener, conservar el original y no ejecutar.
