"""Espera creciente entre intentos de inicio de sesión con el MISMO usuario.

El problema: axes bloquea la pareja usuario + IP tras 5 fallos. Quien prueba contraseñas
contra UNA cuenta cambiando de IP nunca se bloquea. Bloquear la cuenta por completo sería
peor: cualquiera que conozca un nombre de usuario podría dejar fuera a su dueño.

La solución: una ESPERA CRECIENTE para ese usuario, sumando los fallos de TODAS las IP.
- Los primeros FALLOS_SIN_ESPERA (10) fallos no tienen espera.
- Después, entre un intento y el siguiente hay que esperar 1, 2, 4, 8, 16, 32... segundos
  (nunca más de ESPERA_MAXIMA). Mientras corre la espera, Entrar no revisa la contraseña
  y dice "espera N segundos". Esos intentos rechazados NO cuentan como fallos.
- Así un atacante hace como mucho un intento por minuto por usuario, y el dueño nunca
  queda fuera más de ESPERA_MAXIMA segundos.
- Dispositivo conocido: el navegador donde la persona ya entró antes con su contraseña
  guarda una cookie firmada (DISPOSITIVO_COOKIE) y NO espera: su dueño entra en cuanto
  da la contraseña correcta (y el administrador, además, su código del doble factor, que
  pide el panel después; eso no cambia). Un atacante no tiene esa cookie ni la puede
  inventar (va firmada con SECRET_KEY) y no le sirve la de su propia cuenta.

Los fallos salen de la tabla de axes (AccessAttempt), que ya guarda cada intento fallido
por usuario e IP. No se guarda nada nuevo. Por eso se puede quitar la espera desde otra
terminal, sin reiniciar el servidor:
    python manage.py axes_reset_username <usuario>
o desde el panel interno: Usuarios > elegir > acción "Quitar la espera de inicio de sesión".
Se aplica en Entrar (EntrarView) y en el inicio de sesión del panel interno (admin.py).
"""
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.db.models import Max, Sum
from django.utils import timezone

# El doble del límite de axes por IP (5): un atacante desde UNA sola IP queda bloqueado
# por axes antes de llegar aquí, y no hace esperar a nadie más. La espera solo entra
# cuando los fallos vienen de varias IP (ataque repartido).
FALLOS_SIN_ESPERA = 10
ESPERA_MAXIMA = 60                    # segundos
# Ventana en la que se suman los fallos: la misma de axes (15 minutos)
VENTANA = settings.AXES_COOLOFF_TIME

DISPOSITIVO_COOKIE = 'physio_dispositivo'
DISPOSITIVO_SAL = 'usuarios.espera_login.dispositivo'
DISPOSITIVO_DIAS = 180
DISPOSITIVO_MAX_CUENTAS = 5           # cuentas recordadas en un mismo navegador


def _normalizar(usuario):
    return (usuario or '')[:150].strip().lower()


def segundos_por_fallos(fallos):
    """0 para los primeros FALLOS_SIN_ESPERA; luego 1, 2, 4... hasta ESPERA_MAXIMA."""
    if fallos < FALLOS_SIN_ESPERA:
        return 0
    return min(2 ** (fallos - FALLOS_SIN_ESPERA), ESPERA_MAXIMA)


def fallos_recientes(usuario):
    """(fallos sumando todas las IP, hora del último) en la ventana de axes."""
    from axes.models import AccessAttempt
    datos = (AccessAttempt.objects
             .filter(username__iexact=_normalizar(usuario),
                     attempt_time__gte=timezone.now() - VENTANA)
             .aggregate(fallos=Sum('failures_since_start'), ultimo=Max('attempt_time')))
    return datos['fallos'] or 0, datos['ultimo']


def segundos_de_espera(request, usuario):
    """Segundos que faltan para poder intentar con este usuario (0 = ya puede)."""
    usuario = _normalizar(usuario)
    if not usuario or es_dispositivo_conocido(request, usuario):
        return 0
    fallos, ultimo = fallos_recientes(usuario)
    espera = segundos_por_fallos(fallos)
    if not espera or ultimo is None:
        return 0
    faltan = (ultimo + timedelta(seconds=espera) - timezone.now()).total_seconds()
    return max(0, int(faltan + 0.999))  # redondeo hacia arriba: "espera 1 segundo"


# ===== Dispositivo conocido =====

def _huella(usuario):
    from .registro_seguridad import huella
    return huella(_normalizar(usuario))


def _cuentas_del_dispositivo(request):
    valor = request.COOKIES.get(DISPOSITIVO_COOKIE, '')
    if not valor:
        return []
    try:
        cuentas = signing.loads(valor, salt=DISPOSITIVO_SAL,
                                max_age=timedelta(days=DISPOSITIVO_DIAS))
    except signing.BadSignature:
        return []  # cookie inventada, cambiada o vencida: no vale
    return [c for c in cuentas if isinstance(c, str)] if isinstance(cuentas, list) else []


def es_dispositivo_conocido(request, usuario):
    return _huella(usuario) in _cuentas_del_dispositivo(request)


def recordar_dispositivo(request, respuesta, usuario):
    """Después de entrar con la contraseña correcta: este navegador queda como conocido.

    La cookie solo guarda la huella (12 caracteres de SHA-256) del usuario, firmada.
    HttpOnly (el JavaScript no la lee), Secure igual que la de sesión y SameSite=Lax.
    """
    huella = _huella(usuario)
    cuentas = [c for c in _cuentas_del_dispositivo(request) if c != huella]
    cuentas = ([huella] + cuentas)[:DISPOSITIVO_MAX_CUENTAS]
    respuesta.set_cookie(
        DISPOSITIVO_COOKIE, signing.dumps(cuentas, salt=DISPOSITIVO_SAL),
        max_age=DISPOSITIVO_DIAS * 24 * 60 * 60, httponly=True,
        secure=settings.SESSION_COOKIE_SECURE, samesite='Lax')
    return respuesta


def quitar_espera(usuario):
    """Borra los fallos de axes de este usuario (todas las IP). Devuelve cuántos registros."""
    from axes.models import AccessAttempt
    borrados, _ = AccessAttempt.objects.filter(username__iexact=_normalizar(usuario)).delete()
    return borrados
