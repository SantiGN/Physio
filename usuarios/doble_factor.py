"""Doble factor (TOTP) obligatorio para el panel interno.

Quién lo necesita: las cuentas de staff o superusuario (las que pueden entrar al panel).
Pacientes, especialistas, Soporte y Marketing NO cambian.

Cómo funciona, paso a paso:
1. La persona entra con usuario y contraseña, como siempre (con axes y los límites).
2. Al abrir el panel (/panel-interno/...), DobleFactorMiddleware revisa si en ESTA sesión
   ya escribió su código. Si no:
   - Si todavía no activó su app de autenticación: la manda a "Activar" (código QR).
   - Si ya la activó: la manda a "Verificar" (código de 6 dígitos o de respaldo).
3. Con el código correcto se marca la sesión (CLAVE_SESION) y se cambia el id de la
   sesión. Al cerrar sesión, o cuando vence por inactividad, se borra la marca.
También las fotos privadas (documentos, imágenes de incidencias, fotos de perfil sin
publicar) exigen la marca para entrar como administrador (verificado()).

Códigos de 6 dígitos: TOTP estándar (RFC 6238, cada 30 segundos), compatible con Google
Authenticator, Microsoft Authenticator, Authy, etc. Se acepta un periodo antes y uno
después por si el reloj del celular está un poco desfasado. Cada código sirve UNA vez.
Códigos de respaldo: 10, de un solo uso, por si se pierde el celular.
Límite: MAX_INTENTOS códigos incorrectos por cuenta cada VENTANA_SEGUNDOS.
Se apaga solo en las pruebas (settings.DOBLE_FACTOR_ADMIN); sus pruebas lo encienden.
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

# Datos guardados en la sesión
CLAVE_SESION = 'doble_factor_ok'                  # id de la cuenta que ya escribió su código
CLAVE_SECRETO_PENDIENTE = 'doble_factor_nuevo'   # semilla mientras se activa (aún no en la base)
CLAVE_CODIGOS_NUEVOS = 'doble_factor_codigos'    # códigos de respaldo para mostrarlos UNA vez

CODIGOS_DE_RESPALDO = 10
# Sin letras que se confunden (O/0, I/1/L): se dictan y se copian a mano
ALFABETO_RESPALDO = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
MAX_INTENTOS = 5
VENTANA_SEGUNDOS = 15 * 60
PERIODO = 30


def activo_en_settings():
    return getattr(settings, 'DOBLE_FACTOR_ADMIN', True)


def lo_necesita(usuario):
    """True si la cuenta puede entrar al panel interno (staff o superusuario)."""
    return bool(usuario and usuario.is_authenticated
                and (usuario.is_staff or usuario.is_superuser))


def verificado(request):
    """True si en ESTA sesión ya se escribió el código (o si no hace falta)."""
    if not activo_en_settings():
        return True
    usuario = request.user
    if not lo_necesita(usuario):
        return True
    return request.session.get(CLAVE_SESION) == usuario.pk


def tiene_doble_factor(usuario):
    return DobleFactor.objects.filter(usuario=usuario).exists()


def marcar_verificado(request):
    """Cambia el id de la sesión (como al iniciar sesión) y anota que ya pasó."""
    request.session.cycle_key()
    request.session[CLAVE_SESION] = request.user.pk


# ===== Semilla y código QR =====

def nuevo_secreto():
    return pyotp.random_base32()  # 32 caracteres = 160 bits, lo que pide el RFC


def uri_para_la_app(usuario, secreto):
    """otpauth://totp/Physio:usuario?secret=...&issuer=Physio (lo que guarda el QR)."""
    return pyotp.TOTP(secreto).provisioning_uri(name=usuario.username,
                                               issuer_name=settings.NOMBRE_APP)


def qr_en_linea(texto):
    """El QR como imagen PNG dentro de la página (data:), sin guardarlo en el disco.

    Se usa en <img src="...">: no hace falta |safe y la CSP ya permite data: en img-src.
    """
    imagen = qrcode.make(texto, box_size=6, border=2)
    salida = io.BytesIO()
    imagen.save(salida, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(salida.getvalue()).decode()


def secreto_legible(secreto):
    """'ABCD EFGH ...' para escribirlo a mano si la cámara no lee el QR."""
    return ' '.join(secreto[i:i + 4] for i in range(0, len(secreto), 4))


# ===== Códigos =====

def solo_digitos(codigo):
    return ''.join(c for c in (codigo or '') if c.isdigit())


def normalizar_respaldo(codigo):
    return ''.join(c for c in (codigo or '').upper() if c.isalnum())


def huella_respaldo(codigo):
    return hashlib.sha256(normalizar_respaldo(codigo).encode()).hexdigest()


def paso_valido(secreto, codigo, ultimo_paso, ahora=None):
    """El periodo de 30 s al que corresponde el código, o None.

    Solo acepta periodos POSTERIORES al último usado: el mismo código no sirve dos veces.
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
    """Borra los anteriores y crea CODIGOS_DE_RESPALDO nuevos. Devuelve el texto (solo
    esta vez: en la base queda la huella)."""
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
    """Guarda la app de autenticación si el código es correcto. Devuelve los códigos de
    respaldo nuevos, o None si el código no corresponde."""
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
    """'app' (código de 6 dígitos), 'respaldo' (código de un solo uso) o None.

    select_for_update: si llegan dos peticiones con el mismo código al mismo tiempo, la
    segunda espera y ve ultimo_paso ya cambiado, así que no entra dos veces.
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


# ===== Límite de intentos (por cuenta, no por IP) =====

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
