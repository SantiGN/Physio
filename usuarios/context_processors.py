from django.conf import settings


def nombre_app(request):
    """Hace que {{ NOMBRE_APP }}, {{ LOGO_APP }} y {{ SESION_INACTIVIDAD_MINUTOS }}
    estén disponibles en todas las plantillas."""
    return {
        'NOMBRE_APP': settings.NOMBRE_APP,
        'LOGO_APP': settings.LOGO_APP,
        'SESION_INACTIVIDAD_MINUTOS': settings.SESION_INACTIVIDAD_MINUTOS,
    }
