"""Reportar a un usuario (RF-18): es una Incidencia de tipo "reporte de usuario".

- Nadie se reporta a sí mismo; máximo MAX_REPORTES_POR_DIA por persona.
- Un solo reporte abierto por pareja.
- La persona reportada no recibe aviso ni ve el reporte.
- Soporte nunca ve el contenido del chat; si hace falta, lo escala al administrador.
"""
from datetime import datetime, time

from django.db import transaction
from django.utils import timezone

from . import limites, notificaciones
from .models import ImagenIncidencia, Incidencia, Usuario

MAX_REPORTES_POR_DIA = limites.REPORTES_POR_DIA
AVISO_A_SI_MISMO = 'No puedes reportarte a ti mismo.'
AVISO_LIMITE_DIA = limites.AVISO_REPORTES
AVISO_REPETIDO = ('Ya tienes un reporte abierto sobre esta persona (folio {folio}). '
                  'Puedes ver su estado en Mis reportes.')


class NoSePuedeReportar(Exception):
    """No se guardó el reporte. El mensaje es el aviso que se muestra."""


class LimiteDeReportes(NoSePuedeReportar):
    """Ya mandó MAX_REPORTES_POR_DIA reportes hoy."""


def reportes_abiertos(reportante, reportado):
    """Reportes de esta pareja que todavía no están resueltos."""
    return Incidencia.objects.filter(
        tipo=Incidencia.Tipo.REPORTE_USUARIO, reportante=reportante,
        usuario_reportado=reportado,
    ).exclude(estado=Incidencia.Estado.RESUELTA)


def reportes_de_hoy(reportante):
    """Reportes de usuario enviados hoy (hora de México)."""
    inicio = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
    return Incidencia.objects.filter(tipo=Incidencia.Tipo.REPORTE_USUARIO,
                                     reportante=reportante, fecha_creacion__gte=inicio)


def revisar(reportante, reportado):
    """Lanza NoSePuedeReportar. Se usa al abrir el formulario y otra vez dentro de la transacción."""
    if reportante.pk == reportado.pk:
        raise NoSePuedeReportar(AVISO_A_SI_MISMO)
    abierto = reportes_abiertos(reportante, reportado).first()
    if abierto:
        raise NoSePuedeReportar(AVISO_REPETIDO.format(folio=abierto.folio))
    if reportes_de_hoy(reportante).count() >= MAX_REPORTES_POR_DIA:
        raise LimiteDeReportes(AVISO_LIMITE_DIA)


def reportar(reportante, reportado, motivo, descripcion, conversacion=None, imagenes=()):
    """Guarda el reporte como Incidencia con sus fotos, en una transacción, y la devuelve.

    La vista ya revisó que el reportante participa en la conversación.
    """
    with transaction.atomic():
        # Aparta la cuenta: dos reportes a la vez no se pasan del límite.
        Usuario.objects.select_for_update().get(pk=reportante.pk)
        revisar(reportante, reportado)
        incidencia = Incidencia.objects.create(
            tipo=Incidencia.Tipo.REPORTE_USUARIO,
            reportante=reportante,
            correo_contacto=reportante.email,
            usuario_reportado=reportado,
            motivo_reporte=motivo,
            descripcion=descripcion,
            conversacion=conversacion,
            origen_reporte=(Incidencia.OrigenReporte.CHAT if conversacion
                            else Incidencia.OrigenReporte.PERFIL),
        )
        for imagen in imagenes:
            ImagenIncidencia.objects.create(incidencia=incidencia, archivo=imagen)
        notificaciones.incidencia_nueva(incidencia)  # sin decir quién reportó
        return incidencia
