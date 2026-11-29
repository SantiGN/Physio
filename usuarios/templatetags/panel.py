"""Etiquetas para las plantillas del panel interno (templates/admin/).

Uso en una plantilla:
    {% load panel %}
    {% pendientes_del_panel as pendientes %}
    {% url_regresar_panel as url_regresar %}
"""
from urllib.parse import urlsplit

from django import template
from django.urls import NoReverseMatch, reverse
from django.utils.http import url_has_allowed_host_and_scheme

from .. import pendientes

register = template.Library()


@register.simple_tag
def pendientes_del_panel():
    """Los conteos del recuadro "Pendientes" (usuarios/pendientes.py)."""
    return pendientes.pendientes()


def ruta_del_panel(request, direccion):
    """'/panel-interno/...?filtros' si `direccion` es una página del panel de ESTE
    sitio; si no, ''.

    - url_has_allowed_host_and_scheme rechaza otros dominios, '//otro.com',
      'javascript:' y trucos con barras invertidas.
    - Solo rutas dentro del panel (nunca páginas de la app) y sin '..'.
    - Nunca la pantalla de entrar o salir del panel.
    Devuelve solo la ruta, sin el dominio: el botón no puede llevar a otro sitio.
    """
    direccion = (direccion or '').strip()
    if not direccion or not url_has_allowed_host_and_scheme(
            direccion, allowed_hosts={request.get_host()},
            require_https=request.is_secure()):
        return ''
    partes = urlsplit(direccion)
    panel = reverse('admin:index')
    if (not partes.path.startswith(panel) or '..' in partes.path
            or partes.path in (reverse('admin:login'), reverse('admin:logout'))):
        return ''
    return partes.path + (f'?{partes.query}' if partes.query else '')


def lista_del_modelo(request, opts):
    """La lista del modelo de esta página, con los filtros que traía
    (_changelist_filters, los que Django guarda al entrar a un detalle). '' si no hay."""
    if opts is None:
        return ''
    try:
        lista = reverse(f'admin:{opts.app_label}_{opts.model_name}_changelist')
    except NoReverseMatch:
        return ''
    if lista == request.path:
        return ''  # ya estamos en la lista
    filtros = request.GET.get('_changelist_filters', '')
    return lista + (f'?{filtros}' if filtros else '')


@register.simple_tag(takes_context=True)
def url_regresar_panel(context):
    """A dónde lleva el botón "Regresar" del panel interno.

    1. La página desde donde se llegó (encabezado Referer), con sus filtros,
       pestañas y número de página, si es del panel de este sitio y no es:
       - la misma página (por ejemplo, después de "Guardar y seguir editando"), ni
       - una página "hija" de esta (desde la lista, el detalle de un registro de
         esa lista): así, después de guardar, la lista no regresa al detalle.
    2. Si no: la lista del modelo (con los filtros que traía).
    3. Si no hay lista: la portada del panel.
    """
    request = context['request']
    origen = ruta_del_panel(request, request.META.get('HTTP_REFERER'))
    if origen:
        ruta_origen = urlsplit(origen).path
        if not ruta_origen.startswith(request.path):  # ni la misma ni una hija
            return origen
    return lista_del_modelo(request, context.get('opts')) or reverse('admin:index')
