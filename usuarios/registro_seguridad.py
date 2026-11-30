"""Registro de seguridad: el logger "seguridad" (archivo registros/seguridad.log).

Qué se anota (una línea por evento, con fecha y hora):
- Inicio de sesión fallido y correcto, y cierre de sesión.
- Bloqueo de django-axes (5 fallos de la misma pareja usuario + IP).
- Respuestas 400, 403, 413 y 429 (petición inválida, prohibida, demasiado grande o
  demasiados intentos): las anota RegistroSeguridadMiddleware (usuarios/middleware.py).
- Error al descifrar un documento o una imagen (usuarios/almacen.py).
- Cambios del administrador en el panel (LogEntry de Django) y su registro de
  auditoría (RegistroAuditoria).
- Doble factor del administrador: activación, código correcto, código incorrecto y uso
  de un código de respaldo (usuarios/doble_factor.py).

Qué NO se anota nunca: contraseñas, códigos del doble factor, claves, el texto de lo
que se escribió (chat, reseñas, reportes), correos, nombres ni datos de salud.
De la persona solo se guarda su número de cuenta (id). Si alguien intenta entrar con un
usuario que no existe, se guarda una "huella" corta (12 caracteres de SHA-256), no lo
que escribió: así se ve si atacan siempre al mismo usuario sin guardar el texto (que a
veces es una contraseña escrita en la caja equivocada).

La carpeta registros/ está en .gitignore. Dónde se configura: LOGGING en config/settings.py.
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

# Cualquier carácter de control (saltos de línea incluidos): alguien podría meter un
# salto de línea en la dirección para inventar una línea falsa en el registro.
CONTROL = re.compile(r'[\x00-\x1f\x7f]')
LARGO_MAXIMO = 200


def limpiar(valor):
    """El valor como texto de una sola línea, sin caracteres de control y recortado."""
    texto = CONTROL.sub('?', str(valor))
    return texto[:LARGO_MAXIMO] + ('...' if len(texto) > LARGO_MAXIMO else '')


def huella(texto):
    """12 caracteres de SHA-256: sirve para comparar sin guardar el texto."""
    return hashlib.sha256(str(texto).encode('utf-8', 'replace')).hexdigest()[:12]


def registrar(evento, nivel=logging.WARNING, request=None, **datos):
    """Anota "evento clave=valor clave=valor". Los valores pasan por limpiar().

    request (opcional) agrega la IP y el id de la cuenta con sesión (si hay).
    """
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


# ===== Señales: Django y axes avisan, aquí se anota =====

@receiver(user_login_failed)
def inicio_fallido(sender, credentials, request=None, **kwargs):
    # credentials ya viene sin la contraseña (Django la cambia por asteriscos)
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
    """axes tiene su propia señal de bloqueo. Se conecta desde apps.ready()."""
    from axes.signals import user_locked_out

    @receiver(user_locked_out, weak=False)
    def bloqueo_axes(sender, request=None, username=None, ip_address=None, **kwargs):
        registrar('axes_bloqueo', request=request, **cuenta_intentada(username))


@receiver(post_save, sender=LogEntry)
def cambio_en_el_panel(sender, instance, created, **kwargs):
    """Cada alta, cambio o borrado del panel de Django. No se copia object_repr (puede
    traer el nombre de una persona): solo el tipo y el número del objeto.

    Se escribe hasta que la base confirma el cambio (on_commit): si se deshace, no queda
    una línea de algo que no pasó. Ojo: cuando el panel borra VARIOS objetos a la vez,
    Django guarda sus LogEntry con bulk_create (sin señal); esos borrados sí quedan aquí
    por RegistroAuditoria (AuditaBorradoMixin anota uno por uno).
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
