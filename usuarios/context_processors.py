from django.conf import settings

from . import agenda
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
