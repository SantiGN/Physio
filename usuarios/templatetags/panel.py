"""Etiquetas para las plantillas del panel interno (templates/admin/)."""
from django import template
from django.urls import NoReverseMatch, reverse

from .. import notificaciones, pendientes

register = template.Library()


@register.simple_tag
def pendientes_del_panel():
    """Los conteos del recuadro "Pendientes"."""
    return pendientes.pendientes()


@register.simple_tag(takes_context=True)
def novedades_del_panel(context):
    """Las últimas 10 novedades del administrador con sesión (solo las suyas)."""
    usuario = context['request'].user
    return [{'aviso': aviso,
             'url': reverse('admin:usuarios_notificacion_abrir', args=[aviso.pk])}
            for aviso in notificaciones.novedades_del_panel(usuario)]


def lista_del_modelo(request, opts):
    """La lista de este modelo con los filtros que traía; '' si no aplica."""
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
    """Enlace de respaldo del botón "Regresar", por niveles.

    Se arma con reverse(): nunca lleva fuera del panel. js/panel-regresar.js prefiere el
    "atrás" del navegador si la página anterior es del panel.
    """
    request = context['request']
    return lista_del_modelo(request, context.get('opts')) or reverse('admin:index')
