# Respaldo de la base de datos y de la carpeta privada (python manage.py respaldar).
# Lo corre el Programador de tareas de Windows una vez al día: pasos en
# docs/seguridad/tareas-programadas.md. Cómo restaurar: docs/seguridad/respaldos.md
#
# La carpeta de respaldos sale de RESPALDOS_DIR (ver .env.example) y debe estar FUERA del
# proyecto. Se borran los respaldos de más de 14 días (cámbialo en --dias).
# DOCUMENTOS_CLAVE NO se copia al respaldo: guárdala aparte.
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

Write-Bitacora 'respaldar: inicio'
& $python manage.py respaldar --dias 14 2>&1 | ForEach-Object { "$_" } | Add-Content -Encoding utf8 $bitacora
$codigo = $LASTEXITCODE
Write-Bitacora "respaldar: fin (codigo $codigo)"
exit $codigo
