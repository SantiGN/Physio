# Registra en el Programador de tareas de Windows, para TU usuario, las dos tareas de Physio:
#   - "Respaldo diario":         scripts\tarea_respaldo.ps1, todos los días de madrugada.
#   - "Recordatorios de citas":  scripts\tarea_recordatorios.ps1, cada 15 minutos.
# Las dos quedan en la carpeta "Physio" del Programador de tareas y usan el venv del proyecto
# (lo hacen los scripts tarea_*.ps1). Para borrarlas: scripts\quitar_tareas.ps1.
# Explicación completa: docs\seguridad\tareas-programadas.md
#
# Uso (PowerShell normal, NO hace falta "Ejecutar como administrador"), desde la carpeta
# del proyecto:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\registrar_tareas.ps1
# Opciones:
#   -HoraRespaldo 03:00     otra hora para el respaldo (por defecto 02:30)
#   -AunqueNoHayaSesion     que corran aunque no hayas iniciado sesión en Windows. Pide tu
#                           contraseña de Windows UNA vez (Windows la guarda cifrada para
#                           la tarea; este script no la guarda ni la muestra).
# Si las tareas ya existían, se reemplazan con esta configuración (se puede correr de nuevo).

param(
    [string]$HoraRespaldo = '02:30',
    [switch]$AunqueNoHayaSesion
)

$ErrorActionPreference = 'Stop'
$proyecto = Split-Path -Parent $PSScriptRoot
$carpetaTareas = '\Physio\'
$python = Join-Path $proyecto 'venv\Scripts\python.exe'
$scriptRespaldo = Join-Path $PSScriptRoot 'tarea_respaldo.ps1'
$scriptRecordatorios = Join-Path $PSScriptRoot 'tarea_recordatorios.ps1'

# --- Revisiones antes de registrar nada ---
foreach ($archivo in @($python, $scriptRespaldo, $scriptRecordatorios)) {
    if (-not (Test-Path $archivo)) {
        Write-Host "No se encontro $archivo. No se registro ninguna tarea." -ForegroundColor Red
        exit 1
    }
}
try {
    $inicioRespaldo = [datetime]::ParseExact($HoraRespaldo, 'HH:mm', $null)
} catch {
    Write-Host "La hora '$HoraRespaldo' no es valida. Usa el formato HH:mm, por ejemplo 02:30." -ForegroundColor Red
    exit 1
}

# --- Con que cuenta corren ---
$usuario = "$env:USERDOMAIN\$env:USERNAME"
if ($AunqueNoHayaSesion) {
    $credencial = Get-Credential -UserName $usuario -Message 'Tu contrasena de Windows (solo la usa el Programador de tareas)'
    $registro = @{ User = $usuario; Password = $credencial.GetNetworkCredential().Password }
} else {
    # Solo mientras tengas tu sesion de Windows abierta. No pide contrasena.
    $principal = New-ScheduledTaskPrincipal -UserId $usuario -LogonType Interactive -RunLevel Limited
    $registro = @{ Principal = $principal }
}

function New-AccionPhysio([string]$script) {
    # -WindowStyle Hidden: no deja una ventana abierta (puede parpadear un instante)
    $argumentos = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
    New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $argumentos -WorkingDirectory $proyecto
}

# --- 1. Respaldo diario de madrugada ---
$ajustesRespaldo = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskPath $carpetaTareas -TaskName 'Respaldo diario' `
    -Description 'Physio: python manage.py respaldar (scripts\tarea_respaldo.ps1). Bitacora: registros\tareas.log' `
    -Action (New-AccionPhysio $scriptRespaldo) `
    -Trigger (New-ScheduledTaskTrigger -Daily -At $inicioRespaldo) `
    -Settings $ajustesRespaldo -Force @registro | Out-Null
Write-Host "Registrada: ${carpetaTareas}Respaldo diario (todos los dias a las $HoraRespaldo)" -ForegroundColor Green

# --- 2. Recordatorios cada 15 minutos ---
# Empieza en el siguiente cuarto de hora y se repite cada 15 minutos sin fin.
$ahora = Get-Date
$inicioRecordatorios = $ahora.Date.AddMinutes([math]::Ceiling(($ahora.TimeOfDay.TotalMinutes + 1) / 15) * 15)
$disparador = New-ScheduledTaskTrigger -Once -At $inicioRecordatorios -RepetitionInterval (New-TimeSpan -Minutes 15)
$ajustesRecordatorios = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskPath $carpetaTareas -TaskName 'Recordatorios de citas' `
    -Description 'Physio: python manage.py enviar_recordatorios (scripts\tarea_recordatorios.ps1). Bitacora: registros\tareas.log' `
    -Action (New-AccionPhysio $scriptRecordatorios) `
    -Trigger $disparador `
    -Settings $ajustesRecordatorios -Force @registro | Out-Null
Write-Host "Registrada: ${carpetaTareas}Recordatorios de citas (cada 15 minutos desde las $($inicioRecordatorios.ToString('HH:mm')))" -ForegroundColor Green

Write-Host ''
Get-ScheduledTask -TaskPath $carpetaTareas | Format-Table TaskName, State -AutoSize
Write-Host 'Para probarlas ya:  Start-ScheduledTask -TaskPath "\Physio\" -TaskName "Recordatorios de citas"'
Write-Host 'Bitacora:           Get-Content .\registros\tareas.log -Tail 20'
Write-Host 'Para quitarlas:     .\scripts\quitar_tareas.ps1'
