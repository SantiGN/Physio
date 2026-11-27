"""IP real del visitante.

Si la app está detrás de Cloudflare (DETRAS_DE_CLOUDFLARE=True en .env), todas las
visitas llegan desde Cloudflare y REMOTE_ADDR sería siempre la misma. Cloudflare
manda la IP verdadera en el encabezado CF-Connecting-IP. Ese encabezado solo se
cree cuando DETRAS_DE_CLOUDFLARE es True: si no, cualquiera podría escribirlo a
mano para saltarse los límites de intentos.

Usa obtener_ip(request) en cualquier parte de la app que necesite la IP.
"""
from ipaddress import ip_address

from django.conf import settings


def obtener_ip(request):
    if getattr(settings, 'DETRAS_DE_CLOUDFLARE', False):
        valor = request.META.get('HTTP_CF_CONNECTING_IP', '').strip()
        try:
            return str(ip_address(valor))
        except ValueError:
            pass  # sin encabezado o con basura: se usa la IP de la conexión
    return request.META.get('REMOTE_ADDR', '')
