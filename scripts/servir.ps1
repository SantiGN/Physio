# Modo presentacion: junta los CSS/JS (collectstatic) y sirve Physio con waitress.
# Uso (en PowerShell, desde la carpeta del proyecto):
#
#   .\scripts\servir.ps1                                   # solo en tu computadora
#   .\scripts\servir.ps1 -Tunel algo.trycloudflare.com     # detras del tunel de Cloudflare
#   .\scripts\servir.ps1 -Red                              # celulares en la misma wifi
#
# Se NIEGA a arrancar si DEBUG no es False (en el .env, o en esta ventana con
# $env:DEBUG = 'False'). Los pasos completos estan en PRESENTACION.md.
# Las variables que pone este script ($env:...) solo valen en esta ventana.

param(
    [string]$Tunel = '',
    [switch]$Red,
    [int]$Puerto = 8000
)

$ErrorActionPreference = 'Stop'
$proyecto = Split-Path -Parent $PSScriptRoot
Set-Location $proyecto
$python = Join-Path $proyecto 'venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    Write-Host 'No encuentro venv\Scripts\python.exe. Crea el entorno virtual primero.' -ForegroundColor Red
    exit 1
}

if ($Tunel -and $Red) {
    Write-Host 'Usa -Tunel o -Red, no los dos a la vez.' -ForegroundColor Red
    exit 1
}

if ($Tunel) {
    # Solo en esta ventana: dominio del tunel, IP real de Cloudflare y cookies Secure
    $env:DETRAS_DE_CLOUDFLARE = 'True'
    $env:TUNEL_DOMINIO = $Tunel
} else {
    # Sin -Tunel, aunque el .env diga True: nadie mas puede mandar CF-Connecting-IP
    $env:DETRAS_DE_CLOUDFLARE = 'False'
    Remove-Item Env:TUNEL_DOMINIO -ErrorAction SilentlyContinue
}

if ($Red) {
    # Por la wifi la app va por http: las cookies Secure no llegarian desde el celular
    $env:SESSION_COOKIE_SECURE = 'False'
    $env:CSRF_COOKIE_SECURE = 'False'
}

# 1. Antes de todo: DEBUG debe ser False (lo revisa Django con la configuracion real,
#    leyendo el .env sin mostrarlo). Si no, se detiene aqui sin hacer nada mas.
& $python manage.py servir --solo-revisar
if ($LASTEXITCODE -ne 0) { exit 1 }

# 2. Junta los CSS y JS en staticfiles/ (con DEBUG=False, WhiteNoise los sirve de ahi)
& $python manage.py collectstatic --noinput | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host 'collectstatic fallo.' -ForegroundColor Red
    exit 1
}

# 3. Arranca waitress (el comando se niega si DEBUG no es False)
$argumentos = @('manage.py', 'servir', '--puerto', $Puerto)
if ($Red) { $argumentos += '--red' }
& $python @argumentos
exit $LASTEXITCODE
