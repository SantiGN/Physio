"""Ajustes para abrir la app por un túnel de Cloudflare (https://algo.trycloudflare.com).

Se usa desde config/settings.py. Está aparte (y sin importar Django) para que las
pruebas puedan revisar los dos casos, con y sin túnel, sin volver a cargar settings.

Solo cuando DETRAS_DE_CLOUDFLARE=True:
- SECURE_PROXY_SSL_HEADER: cloudflared avisa con X-Forwarded-Proto que la visita llegó
  por https (entre cloudflared y waitress todo es http dentro de tu computadora).
- ALLOWED_HOSTS y CSRF_TRUSTED_ORIGINS: se agrega SOLO el dominio exacto del túnel
  (TUNEL_DOMINIO), nunca ".trycloudflare.com" entero: si no, cualquier otro túnel de
  Cloudflare podría hacerse pasar por Physio en los enlaces de los correos.
- Cookies Secure (solo viajan por https).
- La IP real sale de CF-Connecting-IP (usuarios/ip.py).
Sin la variable, nada de esto se activa y CF-Connecting-IP se ignora: así nadie puede
escribir ese encabezado a mano para cambiar su IP y saltarse los límites.
"""
import re

# Un nombre de dominio normal: letras, números y guiones separados por puntos.
# Sin "*", sin punto al inicio (comodín) y sin puerto.
DOMINIO_VALIDO = re.compile(
    r'(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', re.ASCII)


class TunelMalConfigurado(ValueError):
    """TUNEL_DOMINIO no es un dominio válido."""


def limpiar_dominio(valor):
    """'https://Algo.trycloudflare.com/' -> 'algo.trycloudflare.com'. '' si viene vacío.

    Lanza TunelMalConfigurado si no es un dominio normal (por ejemplo, un comodín).
    """
    dominio = (valor or '').strip().lower()
    for prefijo in ('https://', 'http://'):
        if dominio.startswith(prefijo):
            dominio = dominio[len(prefijo):]
    dominio = dominio.rstrip('/')
    if dominio and not DOMINIO_VALIDO.fullmatch(dominio):
        raise TunelMalConfigurado(
            f'TUNEL_DOMINIO debe ser solo el dominio del túnel, por ejemplo '
            f'algo.trycloudflare.com (sin comodines ni rutas). Se recibió: {valor!r}')
    return dominio


def ajustes_cloudflare(activo, dominio, allowed_hosts, csrf_trusted_origins,
                       session_cookie_secure, csrf_cookie_secure, sitio_url):
    """Los ajustes que cambian según DETRAS_DE_CLOUDFLARE. Devuelve un diccionario.

    sitio_url: la dirección para los enlaces de los correos cuando NO hay túnel
    (por defecto http://127.0.0.1:8000). Con túnel es https://<dominio del túnel>.
    """
    ajustes = {
        'ALLOWED_HOSTS': list(allowed_hosts),
        'CSRF_TRUSTED_ORIGINS': list(csrf_trusted_origins),
        'SESSION_COOKIE_SECURE': session_cookie_secure,
        'CSRF_COOKIE_SECURE': csrf_cookie_secure,
        'SECURE_PROXY_SSL_HEADER': None,
        'SITIO_URL': sitio_url.rstrip('/'),
    }
    if not activo:
        return ajustes
    dominio = limpiar_dominio(dominio)
    ajustes.update(
        SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https'),
        SESSION_COOKIE_SECURE=True,
        CSRF_COOKIE_SECURE=True,
    )
    if dominio:
        if dominio not in ajustes['ALLOWED_HOSTS']:
            ajustes['ALLOWED_HOSTS'].append(dominio)
        origen = f'https://{dominio}'
        if origen not in ajustes['CSRF_TRUSTED_ORIGINS']:
            ajustes['CSRF_TRUSTED_ORIGINS'].append(origen)
        ajustes['SITIO_URL'] = origen
    return ajustes
