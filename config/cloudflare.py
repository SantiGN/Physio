"""Ajustes para abrir la app por un túnel de Cloudflare (solo con DETRAS_DE_CLOUDFLARE=True).

Está aparte y sin importar Django para poder probar los dos casos sin recargar settings.
Se agrega solo el dominio exacto del túnel, nunca ".trycloudflare.com" entero: cualquier
otro túnel podría hacerse pasar por Physio en los enlaces de los correos. Sin la variable,
CF-Connecting-IP se ignora para que nadie cambie su IP escribiendo ese encabezado.
"""
import re

# Sin "*", sin punto al inicio (comodín) y sin puerto.
DOMINIO_VALIDO = re.compile(
    r'(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', re.ASCII)


class TunelMalConfigurado(ValueError):
    """TUNEL_DOMINIO no es un dominio válido."""


def limpiar_dominio(valor):
    """'https://Algo.trycloudflare.com/' -> 'algo.trycloudflare.com'. Rechaza comodines."""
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
    """Ajustes que cambian según DETRAS_DE_CLOUDFLARE."""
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
