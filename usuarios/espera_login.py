"""Espera creciente entre intentos con el mismo usuario, sumando todas las IP.

axes bloquea usuario + IP, así que quien cambia de IP nunca se bloquearía; bloquear la
cuenta entera dejaría fuera a su dueño. Tras FALLOS_SIN_ESPERA fallos hay que esperar
1, 2, 4... segundos hasta ESPERA_MAXIMA, y los intentos durante la espera no cuentan.

Un navegador donde la persona ya entró guarda una cookie firmada (DISPOSITIVO_COOKIE)
y no espera. Los fallos salen de la tabla de axes, así que se quitan con
axes_reset_username o la acción del panel.
"""
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.db.models import Max, Sum
from django.utils import timezone

# El doble del límite de axes: un atacante desde una sola IP lo bloquea axes antes.
# La espera solo entra con fallos desde varias IP.
FALLOS_SIN_ESPERA = 10
ESPERA_MAXIMA = 60
# La misma ventana de axes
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
    """(fallos de todas las IP, hora del último) en la ventana de axes."""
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
    return max(0, int(faltan + 0.999))  # hacia arriba: "espera 1 segundo"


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
        return []  # inventada, cambiada o vencida
    return [c for c in cuentas if isinstance(c, str)] if isinstance(cuentas, list) else []


def es_dispositivo_conocido(request, usuario):
    return _huella(usuario) in _cuentas_del_dispositivo(request)


def recordar_dispositivo(request, respuesta, usuario):
    """Marca este navegador como conocido tras entrar con la contraseña correcta.

    La cookie solo lleva la huella del usuario, firmada, HttpOnly y SameSite=Lax.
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
    """Borra los fallos de axes de este usuario en todas las IP."""
    from axes.models import AccessAttempt
    borrados, _ = AccessAttempt.objects.filter(username__iexact=_normalizar(usuario)).delete()
    return borrados
