"""Límites anti-spam en un solo lugar.

1. Por IP, con contadores en caché (Entrar, Crear cuenta, Recuperar, Ayuda).
2. Por cuenta, contando en la base lo que la persona ya guardó: sobrevive a reinicios
y cambiar de red no sirve. Se revisa dentro de la transacción tras select_for_update.

La caché vive en la memoria del proceso: con varios procesos habría que compartirla.
"""
from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone

from .ip import obtener_ip

MINUTO = 60
HORA = 60 * MINUTO
DIA = 24 * HORA

# ===== Por cuenta (anti-spam) =====

MENSAJES_POR_MINUTO = 30
MENSAJES_POR_DIA = 500

RESENAS_POR_DIA = 5

COMENTARIOS_POR_HORA = 10

# Por día en hora de México (ver reportes.py)
REPORTES_POR_DIA = 5

# Con sesión. Sin sesión aplica AYUDA_MAX_POR_HORA por IP.
INCIDENCIAS_POR_DIA = 5

# Además, nunca hay dos en revisión a la vez.
SOLICITUDES_VERIFICACION_POR_DIA = 3

# ===== Por IP (caché) =====

# Además del límite por IP: nadie usa la app para llenar de correos a otra persona.
RECUPERAR_POR_CORREO_POR_HORA = 3

# Los límites por IP que dependen de cuánta gente comparte la conexión se ajustan
# desde el .env (config/settings.py). La espera por usuario está en espera_login.py.

# Avisos (se muestran tal cual)

AVISO_MENSAJES_MINUTO = ('Enviaste muchos mensajes en poco tiempo. Espera un minuto e '
                         'intenta de nuevo.')
AVISO_MENSAJES_DIA = ('Llegaste al máximo de mensajes por hoy. Podrás seguir escribiendo '
                      'más tarde. Si es urgente, llama al consultorio.')
AVISO_RESENAS = ('Ya publicaste varias reseñas hoy. Podrás calificar esta cita más tarde: '
                 'no se pierde.')
AVISO_COMENTARIOS = ('Publicaste muchos comentarios en poco tiempo. Espera un rato e '
                     'intenta de nuevo.')
AVISO_REPORTES = (f'Ya enviaste {REPORTES_POR_DIA} reportes hoy. Si es urgente, '
                  'escríbenos desde Ayuda.')
AVISO_INCIDENCIAS = ('Ya nos enviaste varios reportes hoy. Los estamos revisando: puedes ver '
                     'su estado en Mis reportes. Intenta de nuevo mañana si necesitas algo más.')
AVISO_SOLICITUDES_VERIFICACION = ('Ya enviaste tus documentos varias veces hoy. Espera a '
                                  'mañana para volver a enviarlos.')


def desde_hace(segundos):
    """Inicio de la ventana de tiempo."""
    return timezone.now() - timedelta(seconds=segundos)


def cuantos_recientes(consulta, campo_fecha, segundos):
    """Filas de `consulta` con `campo_fecha` dentro de los últimos `segundos`."""
    return consulta.filter(**{f'{campo_fecha}__gt': desde_hace(segundos)}).count()


def supero_el_limite(request, nombre, maximo, segundos):
    """Suma un envío al contador de esta IP. True si ya pasó de `maximo`."""
    return supero_el_limite_clave(f'{nombre}:{obtener_ip(request)}', maximo, segundos)


def sumar(clave, segundos):
    """Suma 1 al contador (con vencimiento la primera vez) y devuelve el valor."""
    clave = f'limite:{clave}'
    cache.add(clave, 0, timeout=segundos)
    try:
        return cache.incr(clave)
    except ValueError:
        cache.add(clave, 1, timeout=segundos)
        return 1


def supero_el_limite_clave(clave, maximo, segundos):
    """Igual que supero_el_limite, con una clave propia (por ejemplo, la huella de un correo)."""
    return sumar(clave, segundos) > maximo
