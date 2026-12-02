# Borra del Programador de tareas de Windows las tareas que crea scripts\registrar_tareas.ps1:
#   \Physio\Respaldo diario  y  \Physio\Recordatorios de citas
# Solo esas dos: no toca ninguna otra tarea. No borra respaldos ni la bitacora
# (registros\tareas.log). Si una ya no existe, solo lo avisa.
#
# Uso (PowerShell normal, desde la carpeta del proyecto):
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\quitar_tareas.ps1

$ErrorActionPreference = 'Stop'
$carpetaTareas = '\Physio\'

foreach ($nombre in @('Respaldo diario', 'Recordatorios de citas')) {
    $tarea = Get-ScheduledTask -TaskPath $carpetaTareas -TaskName $nombre -ErrorAction SilentlyContinue
    if ($null -eq $tarea) {
        Write-Host "No existia: ${carpetaTareas}$nombre"
        continue
    }
    Unregister-ScheduledTask -TaskPath $carpetaTareas -TaskName $nombre -Confirm:$false
    Write-Host "Borrada: ${carpetaTareas}$nombre" -ForegroundColor Green
}

# La carpeta "Physio" del Programador de tareas se borra solo si quedo vacia
try {
    $servicio = New-Object -ComObject 'Schedule.Service'
    $servicio.Connect()
    $carpeta = $servicio.GetFolder('\Physio')
    if ($carpeta.GetTasks(1).Count -eq 0 -and $carpeta.GetFolders(0).Count -eq 0) {
        $servicio.GetFolder('\').DeleteFolder('Physio', 0)
        Write-Host 'Borrada la carpeta \Physio del Programador de tareas (estaba vacia).'
    }
} catch {
    # No existe la carpeta o no se pudo borrar: no pasa nada, las tareas ya no estan
}
