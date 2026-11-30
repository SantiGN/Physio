import os

from django.conf import settings

from . import agenda, chat, notificaciones
from .models import Cita, Usuario


def nombre_app(request):
    """Hace que {{ NOMBRE_APP }}, {{ LOGO_APP }} y {{ SESION_INACTIVIDAD_MINUTOS }}
    estén disponibles en todas las plantillas."""
    return {
        'NOMBRE_APP': settings.NOMBRE_APP,
        'LOGO_APP': settings.LOGO_APP,
        'SESION_INACTIVIDAD_MINUTOS': settings.SESION_INACTIVIDAD_MINUTOS,
    }


def solicitudes_pendientes(request):
    """{{ SOLICITUDES_PENDIENTES }}: cuántas solicitudes futuras esperan respuesta del
    especialista con sesión. Lo usa el menú: "Citas (2)".

    Es una función, no un número: Django la llama SOLO si la plantilla la usa
    (el menú del especialista), así las demás páginas no consultan la base.
    Solo cuenta citas del propio usuario: nunca datos de otros.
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
    """{{ MENSAJES_SIN_LEER }}: cuántos mensajes de otras personas tiene sin leer el
    usuario con sesión. Lo usa el menú: "Chat (3)".

    Igual que solicitudes_pendientes: es una función, así solo se consulta la base
    en las páginas que muestran el menú. Solo cuenta mensajes de SUS conversaciones
    (chat.total_no_leidos); sin sesión o sin chat (Soporte, admin), 0.
    """
    def contar():
        usuario = getattr(request, 'user', None)
        if not (usuario and usuario.is_authenticated):
            return 0
        return chat.total_no_leidos(usuario)
    return {'MENSAJES_SIN_LEER': contar}


def notificaciones_sin_leer(request):
    """{{ NOTIFICACIONES_SIN_LEER }}: cuántos avisos sin leer tiene el usuario con
    sesión. Lo usa la campana del menú.

    Igual que los anteriores: es una función, así solo se consulta la base en las
    páginas que muestran la campana. Solo cuenta SUS avisos; sin sesión, 0.
    """
    def contar():
        usuario = getattr(request, 'user', None)
        if usuario is None:
            return 0
        return notificaciones.sin_leer(usuario)
    return {'NOTIFICACIONES_SIN_LEER': contar}


# Solo se toman en cuenta estos archivos para la versión
EXTENSIONES_VERSIONADAS = ('.css', '.js')


def ultima_modificacion_estaticos():
    """Fecha (en segundos) del CSS o JS de static/ que se modificó más recientemente."""
    ultima = 0
    for carpeta in settings.STATICFILES_DIRS:
        for raiz, _carpetas, archivos in os.walk(carpeta):
            for nombre in archivos:
                if nombre.endswith(EXTENSIONES_VERSIONADAS):
                    ultima = max(ultima, os.path.getmtime(os.path.join(raiz, nombre)))
    return int(ultima)


def version_estaticos(request):
    """{{ VERSION_ESTATICOS }}: se pega después de {% static %} para que el navegador
    descargue el CSS o JS nuevo sin Ctrl+F5.

    - En desarrollo (DEBUG=True) vale '?v=<número>'. El número es la fecha del último
      cambio en un .css o .js de static/: al guardar un archivo cambia solo, y el
      navegador lo ve como una dirección nueva (no usa la copia vieja).
    - Con DEBUG=False vale '' (vacío): ahí ManifestStaticFilesStorage
      (config/settings.py) ya pone una huella en el nombre de cada archivo
      (estilos.3f2a1b.css), que cambia cuando cambia el archivo.

    Uso: <link href="{% static 'css/estilos.css' %}{{ VERSION_ESTATICOS }}">
    Si una página ya tenía su propio número (?v=3), usa
    {{ VERSION_ESTATICOS|default:'?v=3' }}: nunca quedan dos ?v= juntos.
    """
    if not settings.DEBUG:
        return {'VERSION_ESTATICOS': ''}
    return {'VERSION_ESTATICOS': f'?v={ultima_modificacion_estaticos()}'}
