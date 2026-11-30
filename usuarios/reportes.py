"""Reportar a un usuario (RF-18, CU "Reportar usuario").

No hay tabla nueva: el reporte es una Incidencia de tipo "reporte de usuario"
con el usuario reportado, el motivo y, si viene de un chat, esa conversación.
Soporte la atiende desde su panel o la escala al Administrador.

Reglas (las revisa reportar(), dentro de una transacción):
- Nadie puede reportarse a sí mismo.
- Máximo MAX_REPORTES_POR_DIA reportes por persona en el mismo día (hora de México).
- Solo UN reporte abierto a la vez por la misma pareja (quien reporta y reportado).
  "Abierto" = todavía no está resuelto (abierta, en atención o escalada).
- La persona reportada no recibe aviso ni puede ver el reporte (no es suyo).
- Soporte ve a quién se reporta, el motivo y si viene de un chat, pero NUNCA el
  contenido del chat. Si necesita revisarlo, la escala al Administrador.
"""
from datetime import datetime, time

from django.db import transaction
from django.utils import timezone

from . import notificaciones
from .models import ImagenIncidencia, Incidencia, Usuario

MAX_REPORTES_POR_DIA = 5
AVISO_A_SI_MISMO = 'No puedes reportarte a ti mismo.'
AVISO_LIMITE_DIA = (f'Ya enviaste {MAX_REPORTES_POR_DIA} reportes hoy. Si es urgente, '
                    'escríbenos desde Ayuda.')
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
    """Reportes de usuario que la persona envió hoy (desde las 0:00, hora de México)."""
    inicio = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
    return Incidencia.objects.filter(tipo=Incidencia.Tipo.REPORTE_USUARIO,
                                     reportante=reportante, fecha_creacion__gte=inicio)


def revisar(reportante, reportado):
    """Lanza NoSePuedeReportar si no se puede. Se usa al abrir el formulario (aviso
    temprano) y otra vez al guardar, dentro de la transacción."""
    if reportante.pk == reportado.pk:
        raise NoSePuedeReportar(AVISO_A_SI_MISMO)
    abierto = reportes_abiertos(reportante, reportado).first()
    if abierto:
        raise NoSePuedeReportar(AVISO_REPETIDO.format(folio=abierto.folio))
    if reportes_de_hoy(reportante).count() >= MAX_REPORTES_POR_DIA:
        raise LimiteDeReportes(AVISO_LIMITE_DIA)


def reportar(reportante, reportado, motivo, descripcion, conversacion=None, imagenes=()):
    """Guarda el reporte como Incidencia y la devuelve (ya con su folio).

    motivo y descripcion ya vienen revisados por el formulario.
    conversacion: si se reporta desde un chat (la vista ya revisó que el
    reportante participa en ella y que el reportado es la otra persona).
    imagenes: fotos de evidencia que el formulario ya revisó y re-guardó (limpiar_imagen).
    Se guardan en la carpeta PRIVADA como ImagenIncidencia, en la misma transacción.
    """
    with transaction.atomic():
        # "Aparta" la cuenta de quien reporta: si manda dos reportes a la vez, el
        # segundo espera y ya ve el primero (así no se pasa de los límites).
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
        notificaciones.incidencia_nueva(incidencia)  # aviso a Soporte (sin decir quién reportó)
        return incidencia
