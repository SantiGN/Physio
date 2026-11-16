from django.conf import settings


def nombre_app(request):
    """Hace que {{ NOMBRE_APP }} y {{ LOGO_APP }} estén disponibles en todas las plantillas."""
    return {
        'NOMBRE_APP': settings.NOMBRE_APP,
        'LOGO_APP': settings.LOGO_APP,
    }
