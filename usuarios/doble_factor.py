"""Doble factor (TOTP) obligatorio para el panel interno (staff y superusuarios).

1. Se entra con usuario y contraseña como siempre.
2. DobleFactorMiddleware pide activar la app (QR) o escribir el código si esta sesión
todavía no lo hizo.
3. Con el código correcto se marca la sesión y se cambia su id. Las fotos privadas
también exigen la marca para el administrador (verificado()).

Códigos de 6 dígitos (RFC 6238), se acepta un periodo de desfase y cada uno sirve una
sola vez. 10 códigos de respaldo de un solo uso. Límite de intentos por cuenta.
Se apaga solo en las pruebas (settings.DOBLE_FACTOR_ADMIN).
"""
import base64
import hashlib
import io
import logging
import secrets
import time

import pyotp
import qrcode
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from .almacen import cifrar, descifrar
from .models import CodigoRespaldo, DobleFactor
from .registro_seguridad import registrar

CLAVE_SESION = 'doble_factor_ok'                  # id de la cuenta que ya escribió su código
CLAVE_SECRETO_PENDIENTE = 'doble_factor_nuevo'   # semilla mientras se activa (aún no en la base)
CLAVE_CODIGOS_NUEVOS = 'doble_factor_codigos'    # se muestran una sola vez

CODIGOS_DE_RESPALDO = 10
# Sin O/0, I/1/L: se dictan y se copian a mano
ALFABETO_RESPALDO = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
MAX_INTENTOS = 5
VENTANA_SEGUNDOS = 15 * 60
PERIODO = 30


def activo_en_settings():
    return getattr(settings, 'DOBLE_FACTOR_ADMIN', True)


def lo_necesita(usuario):
    """True si la cuenta puede entrar al panel interno."""
    return bool(usuario and usuario.is_authenticated
                and (usuario.is_staff or usuario.is_superuser))


def verificado(request):
    """True si en esta sesión ya se escribió el código (o si no hace falta)."""
    if not activo_en_settings():
        return True
    usuario = request.user
    if not lo_necesita(usuario):
        return True
    return request.session.get(CLAVE_SESION) == usuario.pk


def tiene_doble_factor(usuario):
    return DobleFactor.objects.filter(usuario=usuario).exists()


def marcar_verificado(request):
    """Cambia el id de la sesión y anota que ya pasó."""
    request.session.cycle_key()
    request.session[CLAVE_SESION] = request.user.pk


def nuevo_secreto():
    return pyotp.random_base32()  # 160 bits, lo que pide el RFC


def uri_para_la_app(usuario, secreto):
    """URI otpauth:// que guarda el QR."""
    return pyotp.TOTP(secreto).provisioning_uri(name=usuario.username,
                                               issuer_name=settings.NOMBRE_APP)


def qr_en_linea(texto):
    """El QR como PNG en data:, sin guardarlo en disco (la CSP permite data: en img-src)."""
    imagen = qrcode.make(texto, box_size=6, border=2)
    salida = io.BytesIO()
    imagen.save(salida, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(salida.getvalue()).decode()


def secreto_legible(secreto):
    """La semilla en grupos, para escribirla a mano si la cámara no lee el QR."""
    return ' '.join(secreto[i:i + 4] for i in range(0, len(secreto), 4))


def solo_digitos(codigo):
    return ''.join(c for c in (codigo or '') if c.isdigit())


def normalizar_respaldo(codigo):
    return ''.join(c for c in (codigo or '').upper() if c.isalnum())


def huella_respaldo(codigo):
    return hashlib.sha256(normalizar_respaldo(codigo).encode()).hexdigest()


def paso_valido(secreto, codigo, ultimo_paso, ahora=None):
    """El periodo del código, o None.

    Solo acepta periodos posteriores al último usado: el mismo código no sirve dos veces.
    """
    codigo = solo_digitos(codigo)
    if len(codigo) != 6:
        return None
    totp = pyotp.TOTP(secreto)
    actual = int((ahora if ahora is not None else time.time()) // PERIODO)
    for paso in (actual - 1, actual, actual + 1):
        if paso > ultimo_paso and constant_time_compare(totp.at(paso * PERIODO), codigo):
            return paso
    return None


def generar_codigos_de_respaldo(usuario):
    """Crea códigos de respaldo nuevos. El texto se devuelve solo esta vez; en la base va la huella."""
    codigos = []
    while len(codigos) < CODIGOS_DE_RESPALDO:
        texto = ''.join(secrets.choice(ALFABETO_RESPALDO) for _ in range(10))
        codigo = f'{texto[:5]}-{texto[5:]}'
        if codigo not in codigos:
            codigos.append(codigo)
    with transaction.atomic():
        CodigoRespaldo.objects.filter(usuario=usuario).delete()
        CodigoRespaldo.objects.bulk_create([
            CodigoRespaldo(usuario=usuario, huella=huella_respaldo(c)) for c in codigos])
    return codigos


def activar(usuario, secreto, codigo):
    """Guarda la app si el código es correcto y devuelve los códigos de respaldo nuevos."""
    paso = paso_valido(secreto, codigo, ultimo_paso=0)
    if paso is None:
        return None
    with transaction.atomic():
        DobleFactor.objects.update_or_create(usuario=usuario, defaults={
            'secreto_cifrado': cifrar(secreto.encode()).decode(),
            'ultimo_paso': paso, 'activado_en': timezone.now()})
        codigos = generar_codigos_de_respaldo(usuario)
    registrar('doble_factor_activado', logging.INFO, usuario_id=usuario.pk)
    return codigos


def verificar(usuario, codigo):
    """'app', 'respaldo' o None.

    select_for_update: dos peticiones con el mismo código a la vez no entran las dos.
    """
    with transaction.atomic():
        registro = DobleFactor.objects.select_for_update().filter(usuario=usuario).first()
        if registro is None:
            return None
        secreto = descifrar(registro.secreto_cifrado.encode()).decode()
        paso = paso_valido(secreto, codigo, registro.ultimo_paso)
        if paso is not None:
            registro.ultimo_paso = paso
            registro.save(update_fields=['ultimo_paso'])
            return 'app'
        usado = (CodigoRespaldo.objects
                 .filter(usuario=usuario, huella=huella_respaldo(codigo), usado_en__isnull=True)
                 .update(usado_en=timezone.now()))
        if usado:
            return 'respaldo'
    return None


def respaldos_restantes(usuario):
    return CodigoRespaldo.objects.filter(usuario=usuario, usado_en__isnull=True).count()


def quitar(usuario):
    """Borra la app de autenticación y los códigos (comando quitar_doble_factor)."""
    with transaction.atomic():
        DobleFactor.objects.filter(usuario=usuario).delete()
        CodigoRespaldo.objects.filter(usuario=usuario).delete()


# Límite de intentos por cuenta, no por IP

def _clave_limite(usuario):
    return f'doble_factor:{usuario.pk}'


def bloqueado(usuario):
    return (cache.get(_clave_limite(usuario)) or 0) >= MAX_INTENTOS


def anotar_fallo(usuario):
    clave = _clave_limite(usuario)
    cache.add(clave, 0, timeout=VENTANA_SEGUNDOS)
    return cache.incr(clave)


def reiniciar_fallos(usuario):
    cache.delete(_clave_limite(usuario))
