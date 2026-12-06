"""Registro de seguridad (registros/seguridad.log).

Anota inicios y cierres de sesión, bloqueos de axes, respuestas 400/403/413/429, errores
al descifrar, cambios del panel y eventos del doble factor.

Nunca guarda contraseñas, códigos, claves, textos escritos, correos, nombres ni datos de
salud: solo el id de la cuenta. Un usuario inexistente se guarda como huella SHA-256
corta, porque a veces es una contraseña escrita en la caja equivocada.
"""
import hashlib
import logging
import re

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from .ip import obtener_ip

logger = logging.getLogger('seguridad')

# Un salto de línea en la dirección podría inventar una línea falsa en el registro.
CONTROL = re.compile(r'[\x00-\x1f\x7f]')
LARGO_MAXIMO = 200


def limpiar(valor):
    """El valor en una sola línea, sin caracteres de control y recortado."""
    texto = CONTROL.sub('?', str(valor))
    return texto[:LARGO_MAXIMO] + ('...' if len(texto) > LARGO_MAXIMO else '')


def huella(texto):
    """12 caracteres de SHA-256: sirve para comparar sin guardar el texto."""
    return hashlib.sha256(str(texto).encode('utf-8', 'replace')).hexdigest()[:12]


def registrar(evento, nivel=logging.WARNING, request=None, **datos):
    """Anota "evento clave=valor ..."; request agrega la IP y el id de la cuenta."""
    partes = [evento]
    if request is not None:
        partes.append(f'ip={limpiar(obtener_ip(request))}')
        usuario = getattr(request, 'user', None)
        if usuario is not None and usuario.is_authenticated and 'usuario_id' not in datos:
            partes.append(f'usuario_id={usuario.pk}')
    partes += [f'{clave}={limpiar(valor)}' for clave, valor in datos.items()]
    logger.log(nivel, ' '.join(partes))


def cuenta_intentada(nombre):
    """id de la cuenta si existe; si no, la huella de lo que se escribió."""
    Usuario = get_user_model()
    nombre = (nombre or '').strip()
    cuenta = Usuario.objects.filter(username__iexact=nombre).values_list('pk', flat=True).first()
    if cuenta is not None:
        return {'usuario_id': cuenta}
    return {'usuario': 'inexistente', 'huella': huella(nombre.lower())}


@receiver(user_login_failed)
def inicio_fallido(sender, credentials, request=None, **kwargs):
    # Django ya cambió la contraseña por asteriscos
    datos = cuenta_intentada(credentials.get('username'))
    registrar('login_fallido', request=request, **datos)


@receiver(user_logged_in)
def inicio_correcto(sender, request, user, **kwargs):
    registrar('login_correcto', logging.INFO, request=request, usuario_id=user.pk,
              staff=user.is_staff)


@receiver(user_logged_out)
def cierre_de_sesion(sender, request, user, **kwargs):
    if user is not None:
        registrar('logout', logging.INFO, request=request, usuario_id=user.pk)


def conectar_axes():
    """Señal de bloqueo de axes. Se conecta desde apps.ready()."""
    from axes.signals import user_locked_out

    @receiver(user_locked_out, weak=False)
    def bloqueo_axes(sender, request=None, username=None, ip_address=None, **kwargs):
        registrar('axes_bloqueo', request=request, **cuenta_intentada(username))


@receiver(post_save, sender=LogEntry)
def cambio_en_el_panel(sender, instance, created, **kwargs):
    """Cada alta, cambio o borrado del panel, sin object_repr (puede traer un nombre).

    on_commit: si se deshace, no queda la línea. Los borrados en bloque no tienen señal y
    quedan por RegistroAuditoria.
    """
    if not created:
        return
    acciones = {1: 'alta', 2: 'cambio', 3: 'borrado'}
    datos = {'usuario_id': instance.user_id,
             'accion': acciones.get(instance.action_flag, instance.action_flag),
             'tipo': instance.content_type.model if instance.content_type_id else '-',
             'objeto_id': instance.object_id or '-'}
    transaction.on_commit(lambda: registrar('admin_cambio', logging.INFO, **datos))


def conectar_auditoria():
    """RegistroAuditoria (RNF-11) también se copia aquí. Se conecta desde apps.ready()."""
    from .models import RegistroAuditoria

    @receiver(post_save, sender=RegistroAuditoria, weak=False)
    def auditoria_del_admin(sender, instance, created, **kwargs):
        if created:
            datos = {'usuario_id': instance.admin_id, 'accion': instance.accion,
                     'tipo': instance.tipo_objeto, 'objeto_id': instance.objeto_id}
            transaction.on_commit(lambda: registrar('admin_auditoria', logging.INFO, **datos))
