"""Recuadro "Pendientes" de la portada del panel interno (templates/admin/index.html).

Cuenta lo que espera al administrador y arma el enlace a la lista del panel ya
filtrada. Es SOLO LECTURA: las acciones (aprobar, ocultar, resolver...) se hacen
en cada lista del panel, que revisa permisos y deja el historial.
Solo da NÚMEROS: ningún nombre, correo ni dato personal.
La usa la etiqueta {% pendientes_del_panel %} (usuarios/templatetags/panel.py).
"""
from datetime import datetime, time, timedelta
from urllib.parse import urlencode

from django.urls import reverse
from django.utils import timezone

from .models import CodigoDescuento, Incidencia, Resena, SolicitudVerificacion

# "Recientes" en las reseñas ocultas: las ocultadas en estos últimos días
DIAS_RESENAS_RECIENTES = 7


def url_panel(nombre_modelo, **filtros):
    """Dirección de la lista de un modelo en el panel interno, con sus filtros.

    nombre_modelo: 'incidencia', 'resena'... (admin:usuarios_<modelo>_changelist).
    reverse() arma la ruta (sale del ADMIN_URL del .env) y urlencode escapa los filtros.
    """
    url = reverse(f'admin:usuarios_{nombre_modelo}_changelist')
    return f'{url}?{urlencode(filtros)}' if filtros else url


def inicio_resenas_recientes():
    """Medianoche (hora de México) de hace DIAS_RESENAS_RECIENTES días."""
    dia = timezone.localdate() - timedelta(days=DIAS_RESENAS_RECIENTES)
    return timezone.make_aware(datetime.combine(dia, time.min))


def pendientes():
    """Una fila por pendiente: título, número, explicación y enlace al panel filtrado."""
    escaladas = Incidencia.objects.filter(estado=Incidencia.Estado.ESCALADA)
    reporte = Incidencia.Tipo.REPORTE_USUARIO
    desde = inicio_resenas_recientes()
    return [
        {
            'titulo': 'Solicitudes de verificación',
            'total': SolicitudVerificacion.objects.filter(
                estado=SolicitudVerificacion.Estado.PENDIENTE).count(),
            'detalle': 'Pendientes de revisar (título y cédula).',
            'url': url_panel('solicitudverificacion',
                             estado=SolicitudVerificacion.Estado.PENDIENTE),
        },
        {
            'titulo': 'Incidencias escaladas',
            'total': escaladas.exclude(tipo=reporte).count(),
            'detalle': 'Soporte las mandó al administrador.',
            'url': url_panel('incidencia', estado=Incidencia.Estado.ESCALADA,
                             tipo__in=','.join(t for t in Incidencia.Tipo.values if t != reporte)),
        },
        {
            'titulo': 'Reportes de usuario escalados',
            'total': escaladas.filter(tipo=reporte).count(),
            'detalle': 'Reportes de usuario que Soporte escaló.',
            'url': url_panel('incidencia', estado=Incidencia.Estado.ESCALADA, tipo__exact=reporte),
        },
        {
            'titulo': 'Reseñas ocultas recientes',
            'total': Resena.objects.filter(visible=False, oculta_en__gte=desde).count(),
            'detalle': f'Ocultadas en los últimos {DIAS_RESENAS_RECIENTES} días.',
            'url': url_panel('resena', visible__exact=0, oculta_en__gte=desde.isoformat()),
        },
        {
            'titulo': 'Códigos en contrapropuesta',
            'total': CodigoDescuento.objects.filter(
                estado=CodigoDescuento.Estado.CONTRAPROPUESTA).count(),
            'detalle': 'El especialista propuso cambios a Marketing.',
            'url': url_panel('codigodescuento',
                             estado__exact=CodigoDescuento.Estado.CONTRAPROPUESTA),
        },
    ]
