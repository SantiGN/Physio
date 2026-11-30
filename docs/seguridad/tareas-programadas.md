# Tareas programadas en Windows

Dos tareas, cada una con su script en `scripts/`:

| Tarea | Script | Cuándo |
| --- | --- | --- |
| Recordatorios de citas de mañana | `scripts\tarea_recordatorios.ps1` | Una vez al día, por ejemplo 9:00 |
| Respaldo de base y carpeta privada | `scripts\tarea_respaldo.ps1` | Una vez al día, por ejemplo 2:00 (o cuando la computadora esté prendida) |

Los dos agregan lo que pasó a `registros\tareas.log` (carpeta ignorada por git).

**Recordatorios sin duplicados:** si la tarea corre dos veces el mismo día (o la corres a
mano), nadie recibe el recordatorio repetido. Cada cita guarda, por separado para el
paciente y el especialista, para qué fecha y hora ya se avisó, y el envío se "aparta" con
un `UPDATE` condicional antes de mandar el correo (`usuarios/notificaciones.py`). Hay
pruebas de esto (`tests_seguridad_2.RecordatoriosTests`).

## Antes: pruébalos a mano

En PowerShell, desde la carpeta del proyecto:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\tarea_recordatorios.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\tarea_respaldo.ps1
Get-Content .\registros\tareas.log -Tail 20
```

`-ExecutionPolicy Bypass` solo aplica a esa ejecución; no cambia la configuración de Windows.

## Crear la tarea (hazlo una vez por cada script)

1. Pulsa Inicio, escribe **Programador de tareas** y ábrelo.
2. A la derecha: **Crear tarea...** (no "Crear tarea básica").
3. Pestaña **General**:
   - Nombre: `Physio - recordatorios` (o `Physio - respaldo`).
   - Marca **Ejecutar tanto si el usuario inició sesión como si no** (Windows pedirá tu
     contraseña de Windows al guardar).
   - **No** marques "Ejecutar con los privilegios más altos": no hace falta.
4. Pestaña **Desencadenadores** → **Nuevo...**:
   - **Diariamente**, a las 9:00 (recordatorios) o 2:00 (respaldo). Aceptar.
5. Pestaña **Acciones** → **Nuevo...**:
   - Acción: **Iniciar un programa**.
   - Programa o script: `powershell.exe`
   - Agregar argumentos (con las comillas):
     ```
     -NoProfile -ExecutionPolicy Bypass -File "D:\Tareas unitec 7mo cuatri\PROYECTO FISIOTERAPIA\Physio\scripts\tarea_recordatorios.ps1"
     ```
     (para el respaldo, termina en `tarea_respaldo.ps1`)
   - Iniciar en: `D:\Tareas unitec 7mo cuatri\PROYECTO FISIOTERAPIA\Physio`
6. Pestaña **Condiciones**: en una laptop, quita **Iniciar la tarea solo si el equipo está
   conectado a la corriente alterna**.
7. Pestaña **Configuración**:
   - Marca **Ejecutar la tarea lo antes posible después de perder un inicio programado**
     (si la computadora estaba apagada a esa hora).
   - **Detener la tarea si se ejecuta durante más de**: 1 hora.
   - **Si la tarea ya se está ejecutando**: **No iniciar una instancia nueva**.
8. **Aceptar** y escribe tu contraseña de Windows.
9. Pruébala: clic derecho sobre la tarea → **Ejecutar**. La columna "Resultado de la última
   ejecución" debe decir `(0x0)`. Revisa `registros\tareas.log`.

Si cambias la carpeta del proyecto de lugar, edita la acción con la ruta nueva.

## Notas

- El correo sigue saliendo por consola: en `tareas.log` verás el texto del recordatorio.
  Al contratar un proveedor de correo, solo cambia `MAILERS` en `config/settings.py`.
- La tarea usa el `.env` del proyecto como siempre: no hay que copiar nada.
- Para quitar una tarea: clic derecho → **Eliminar**.
