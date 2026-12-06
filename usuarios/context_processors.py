import os

from django.conf import settings

from . import agenda, chat, notificaciones
from .models import Cita, Usuario


def nombre_app(request):
    """NOMBRE_APP, LOGO_APP y SESION_INACTIVIDAD_MINUTOS en todas las plantillas."""
    return {
        'NOMBRE_APP': settings.NOMBRE_APP,
        'LOGO_APP': settings.LOGO_APP,
        'SESION_INACTIVIDAD_MINUTOS': settings.SESION_INACTIVIDAD_MINUTOS,
    }


def solicitudes_pendientes(request):
    """Solicitudes futuras que esperan respuesta del especialista: "Citas (2)".

    Es una función para que solo se consulte la base en las páginas que la usan.
    """
    def contar():
        usuario = getattr(request, 'user', None)
        if not (usuario and usuario.is_authenticated and usuario.rol == Usuario.Rol.DOCTOR):
            return 0
        return Cita.objects.filter(
            especialista=usuario, estado=Cita.Estado.SOLICITADA,
            fecha_hora__gt=agenda.ahora_local()).count()
    return {'SOLICITUDES_PENDIENTES': contar}


def mensajes_sin_leer(request):
    """Mensajes sin leer del usuario: "Chat (3)". Función, para consultar solo si se usa."""
    def contar():
        usuario = getattr(request, 'user', None)
        if not (usuario and usuario.is_authenticated):
            return 0
        return chat.total_no_leidos(usuario)
    return {'MENSAJES_SIN_LEER': contar}


def notificaciones_sin_leer(request):
    """Avisos sin leer de la campana. Función, para consultar solo si se usa."""
    def contar():
        usuario = getattr(request, 'user', None)
        if usuario is None:
            return 0
        return notificaciones.sin_leer(usuario)
    return {'NOTIFICACIONES_SIN_LEER': contar}


EXTENSIONES_VERSIONADAS = ('.css', '.js')


def ultima_modificacion_estaticos():
    """Fecha de modificación más reciente de los CSS y JS de static/."""
    ultima = 0
    for carpeta in settings.STATICFILES_DIRS:
        for raiz, _carpetas, archivos in os.walk(carpeta):
            for nombre in archivos:
                if nombre.endswith(EXTENSIONES_VERSIONADAS):
                    ultima = max(ultima, os.path.getmtime(os.path.join(raiz, nombre)))
    return int(ultima)


def version_estaticos(request):
    """'?v=<número>' en desarrollo para que el navegador baje el CSS o JS nuevo.

    Con DEBUG=False vale '' porque el nombre ya lleva huella. Si una página ya tenía su
    ?v=, usar |default para no repetirlo.
    """
    if not settings.DEBUG:
        return {'VERSION_ESTATICOS': ''}
    return {'VERSION_ESTATICOS': f'?v={ultima_modificacion_estaticos()}'}
