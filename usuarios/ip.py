"""IP real del visitante.

CF-Connecting-IP solo se cree con DETRAS_DE_CLOUDFLARE=True y si la conexión viene de
127.0.0.1 o ::1 (donde corre cloudflared). Si no, cualquiera podría escribirlo para
cambiar su IP y saltarse los límites.
"""
from ipaddress import ip_address

from django.conf import settings


def _es_local(valor):
    try:
        return ip_address(valor).is_loopback
    except ValueError:
        return False


def obtener_ip(request):
    conexion = request.META.get('REMOTE_ADDR', '')
    if getattr(settings, 'DETRAS_DE_CLOUDFLARE', False) and _es_local(conexion):
        valor = request.META.get('HTTP_CF_CONNECTING_IP', '').strip()
        try:
            return str(ip_address(valor))
        except ValueError:
            pass  # sin encabezado o con basura: la IP de la conexión
    return conexion
