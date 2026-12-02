# Manda los recordatorios de las citas de mañana (python manage.py enviar_recordatorios).
# Lo corre el Programador de tareas de Windows cada 15 minutos (lo registra
# scripts/registrar_tareas.ps1): pasos en docs/seguridad/tareas-programadas.md
#
# Se puede correr dos veces sin problema: cada cita guarda a quién ya se le avisó y para
# qué hora (usuarios/notificaciones.py), así que nadie recibe el recordatorio repetido.
# La salida se agrega a registros/tareas.log (carpeta ignorada por git).

$ErrorActionPreference = 'Continue'
$proyecto = Split-Path -Parent $PSScriptRoot
Set-Location $proyecto

$registros = Join-Path $proyecto 'registros'
New-Item -ItemType Directory -Force $registros | Out-Null
$bitacora = Join-Path $registros 'tareas.log'
$python = Join-Path $proyecto 'venv\Scripts\python.exe'

function Write-Bitacora([string]$texto) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $texto" | Add-Content -Encoding utf8 $bitacora
}

Write-Bitacora 'enviar_recordatorios: inicio'
& $python manage.py enviar_recordatorios 2>&1 | ForEach-Object { "$_" } | Add-Content -Encoding utf8 $bitacora
$codigo = $LASTEXITCODE
Write-Bitacora "enviar_recordatorios: fin (codigo $codigo)"
exit $codigo
