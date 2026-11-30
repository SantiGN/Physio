"""Límite de envíos por IP con la caché (Entrar y Crear cuenta).

Funciona igual que los límites de Recuperar contraseña y de Ayuda: cada envío del
formulario suma 1 al contador de esa IP; el contador se borra solo al terminar la
ventana de tiempo. Solo se guarda la IP y un número, nunca lo que se escribió.

Nota: la caché por defecto de Django vive en la memoria del proceso. Con runserver
(un solo proceso) el límite es exacto; si algún día se usan varios procesos, hay que
cambiar a una caché compartida (por ejemplo, la de base de datos).
"""
from django.core.cache import cache

from .ip import obtener_ip


def supero_el_limite(request, nombre, maximo, segundos):
    """Suma un envío al contador de esta IP. True si ya pasó de `maximo`."""
    clave = f'limite:{nombre}:{obtener_ip(request)}'
    cache.add(clave, 0, timeout=segundos)  # crea el contador solo la primera vez
    return cache.incr(clave) > maximo
