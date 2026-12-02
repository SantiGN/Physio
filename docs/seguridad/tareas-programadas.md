# Tareas programadas en Windows

Dos tareas, cada una con su script en `scripts/`:

| Tarea (en el Programador de tareas) | Script | Cuándo |
| --- | --- | --- |
| `\Physio\Recordatorios de citas` | `scripts\tarea_recordatorios.ps1` | Cada 15 minutos |
| `\Physio\Respaldo diario` | `scripts\tarea_respaldo.ps1` | Todos los días a las 2:30 (cámbialo con `-HoraRespaldo`) |

Los dos usan el Python del `venv` del proyecto y agregan lo que pasó a
`registros\tareas.log` (carpeta ignorada por git).

**Recordatorios sin duplicados:** la tarea corre cada 15 minutos, pero nadie recibe el
recordatorio repetido. Cada cita guarda, por separado para el paciente y el especialista,
para qué fecha y hora ya se avisó, y el envío se "aparta" con un `UPDATE` condicional
antes de mandar el correo (`usuarios/notificaciones.py`). Hay pruebas de esto
(`tests_seguridad_2.RecordatoriosTests`). Correrla seguido sirve para que una cita
confirmada hoy para mañana reciba su recordatorio el mismo día, y para reintentar pronto si
falló el correo.

## 1. Pruébalos a mano

En PowerShell, desde la carpeta del proyecto:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\tarea_recordatorios.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\tarea_respaldo.ps1
Get-Content .\registros\tareas.log -Tail 20
```

`-ExecutionPolicy Bypass` solo aplica a esa ejecución; no cambia la configuración de Windows.
Cada corrida deja en la bitácora una línea `inicio` y otra `fin (codigo N)`: `codigo 0`
quiere decir que salió bien.

## 2. Regístralas con el script

Primero **lee** `scripts\registrar_tareas.ps1` (es corto). Luego, en PowerShell normal
(no hace falta "Ejecutar como administrador"), desde la carpeta del proyecto:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\registrar_tareas.ps1
```

- Crea (o reemplaza, si ya existían) las dos tareas en la carpeta **Physio** del
  Programador de tareas, a nombre de tu usuario de Windows.
- Por defecto corren **solo mientras tienes tu sesión de Windows abierta** (no pide
  contraseña). Para que corran aunque no hayas entrado a Windows:
  `.\scripts\registrar_tareas.ps1 -AunqueNoHayaSesion` (pide tu contraseña de Windows una
  vez; la guarda Windows, no el script).
- Otra hora para el respaldo: `.\scripts\registrar_tareas.ps1 -HoraRespaldo 03:00`.
- Si la laptop estaba apagada a la hora del respaldo, corre en cuanto se prenda.
- Si una corrida sigue en marcha, no se inicia otra encima.
- Si mueves la carpeta del proyecto, vuelve a correr el script.

Para borrarlas: `.\scripts\quitar_tareas.ps1` (solo borra esas dos; no toca respaldos ni la
bitácora).

## 3. Comprueba que corrieron

**En el Programador de tareas** (Inicio → escribe *Programador de tareas*):

1. A la izquierda, abre **Biblioteca del Programador de tareas → Physio**.
2. En la lista, mira cada tarea:
   - **Hora de la última ejecución**: cuándo corrió por última vez.
   - **Resultado de la última ejecución**: `La operación se completó correctamente. (0x0)`
     es éxito. Cualquier otro número es que falló (ver abajo).
   - **Hora de la próxima ejecución**: cuándo vuelve a correr.
3. Para probarla sin esperar: clic derecho sobre la tarea → **Ejecutar**, espera unos
   segundos y presiona **F5** (Actualizar).
4. Pestaña **Historial** (abajo): cada inicio y fin. Si dice *"El historial está
   deshabilitado"*, actívalo en el panel derecho: **Habilitar historial de todas las
   tareas** (pide permisos de administrador; es opcional, la bitácora basta).

**Desde PowerShell:**

```powershell
Get-ScheduledTask -TaskPath '\Physio\' | Get-ScheduledTaskInfo |
    Format-Table TaskName, LastRunTime, LastTaskResult, NextRunTime -AutoSize
Start-ScheduledTask -TaskPath '\Physio\' -TaskName 'Recordatorios de citas'   # correrla ya
Get-Content .\registros\tareas.log -Tail 20
```

`LastTaskResult` igual a `0` es éxito. `267011` (0x41303) quiere decir que todavía no ha
corrido nunca.

## 4. Si falló: dónde ver por qué

1. **`registros\tareas.log`** (lo primero): la salida completa del comando. Busca la línea
   `fin (codigo N)` con N distinto de 0 y lee lo que está justo arriba (por ejemplo, el
   error de la base de datos o de `mariadb-dump`).
2. **Resultado de la última ejecución** en el Programador de tareas:
   - `0x1`: el comando de Django terminó con error → ver `tareas.log`.
   - `0x2` o `0x80070002`: no encontró un archivo → la carpeta del proyecto se movió o
     falta el `venv`; vuelve a correr `registrar_tareas.ps1`.
   - `0x41301`: sigue corriendo. `0x41306`: se detuvo por pasar del tiempo límite
     (1 hora el respaldo, 10 minutos los recordatorios).
3. Si `tareas.log` no tiene ninguna línea nueva a esa hora, la tarea ni siquiera empezó:
   revisa la pestaña **Historial** de la tarea y que la carpeta del proyecto exista.
4. Los errores de correo **no** aparecen como falla de la tarea (la app no se cae si
   Gmail falla): búscalos en `registros\seguridad.log` (`correo_fallido`) y prueba con
   `python manage.py probar_correo tu-correo@ejemplo.com`.

## Notas

- Sin `EMAIL_HOST_USER` y `EMAIL_HOST_PASSWORD` en el `.env`, el correo sale por consola:
  en `tareas.log` verás el texto del recordatorio. Pasos para Gmail en `PRESENTACION.md`.
- La tarea usa el `.env` del proyecto como siempre: no hay que copiar nada.
- Con la opción por defecto (solo con sesión abierta) puede aparecer un instante una
  ventana de PowerShell cada 15 minutos.
