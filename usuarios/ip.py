"""IP real del visitante.

Si la app está detrás de Cloudflare (DETRAS_DE_CLOUDFLARE=True en .env), todas las
visitas llegan desde cloudflared (el programa del túnel, en tu misma computadora) y
REMOTE_ADDR sería siempre 127.0.0.1. Cloudflare manda la IP verdadera en el encabezado
CF-Connecting-IP. Ese encabezado solo se cree cuando:
  1. DETRAS_DE_CLOUDFLARE es True, y
  2. la conexión viene de la misma computadora (127.0.0.1 o ::1), que es donde corre
     cloudflared. Si alguien llega directo por la red, su encabezado se ignora.
Si no, cualquiera podría escribirlo a mano para cambiar su IP y saltarse los límites
de intentos (axes, Entrar, Recuperar contraseña, Ayuda) o ensuciar el registro.

Usa obtener_ip(request) en cualquier parte de la app que necesite la IP.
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
            pass  # sin encabezado o con basura: se usa la IP de la conexión
    return conexion
