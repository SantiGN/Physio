"""Etiquetas para las plantillas del panel interno (templates/admin/).

Uso en una plantilla:
    {% load panel %}
    {% pendientes_del_panel as pendientes %}
    {% novedades_del_panel as novedades %}
    {% url_regresar_panel as url_regresar %}
"""
from django import template
from django.urls import NoReverseMatch, reverse

from .. import notificaciones, pendientes

register = template.Library()


@register.simple_tag
def pendientes_del_panel():
    """Los conteos del recuadro "Pendientes" (usuarios/pendientes.py)."""
    return pendientes.pendientes()


@register.simple_tag(takes_context=True)
def novedades_del_panel(context):
    """Las últimas 10 novedades del administrador con sesión, cada una con el enlace
    que la marca como leída (NotificacionAdmin.abrir_novedad). Solo las suyas."""
    usuario = context['request'].user
    return [{'aviso': aviso,
             'url': reverse('admin:usuarios_notificacion_abrir', args=[aviso.pk])}
            for aviso in notificaciones.novedades_del_panel(usuario)]


def lista_del_modelo(request, opts):
    """La lista del modelo de esta página con los filtros que traía
    (_changelist_filters, los que Django guarda al entrar a un detalle).
    '' si la página no es de un modelo o si ya es esa lista."""
    if opts is None:
        return ''
    try:
        lista = reverse(f'admin:{opts.app_label}_{opts.model_name}_changelist')
    except NoReverseMatch:
        return ''
    if lista == request.path:
        return ''
    filtros = request.GET.get('_changelist_filters', '')
    return lista + (f'?{filtros}' if filtros else '')


@register.simple_tag(takes_context=True)
def url_regresar_panel(context):
    """Enlace de RESPALDO del botón "Regresar", por niveles.

    - Detalle de un registro (y sus páginas: historial, eliminar, motivo...):
      la lista de ese modelo, con los filtros con los que se llegó.
    - Una lista, o una página que no es de un modelo: la portada del panel.
    Lo arma el servidor con reverse(): nunca lleva a otro sitio ni a la app.

    Con JavaScript, js/panel-regresar.js usa el "atrás" del navegador si la página
    anterior es del panel; este enlace solo se usa cuando no se puede.
    """
    request = context['request']
    return lista_del_modelo(request, context.get('opts')) or reverse('admin:index')
