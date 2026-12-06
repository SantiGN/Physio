"""Reglas de reseñas y comentarios (RF-10, RF-11, RF-13).

Moderación transparente: una reseña oculta sigue en el perfil como "ocultada por
moderación" y su calificación cuenta, salvo con el motivo "spam o reseña falsa".
"""

from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Prefetch, Q

from . import limites
from .models import MOTIVOS_QUE_CUENTAN, Cita, ComentarioResena, Resena, Usuario

RESENAS_POR_PAGINA = 5

# Visibles y ocultas por un motivo que no sea spam. Escrito en positivo para que la
# base lo calcule fila por fila.
CUENTAN = Q(visible=True) | Q(motivo_oculta__in=MOTIVOS_QUE_CUENTAN)


class CitaNoCalificable(Exception):
    """La cita no está completada o ya tiene reseña."""


class ComentarioRepetido(Exception):
    """El paciente ya comentó esa reseña."""


class LimiteDeResenas(Exception):
    """Pasó el límite de reseñas o de comentarios (usuarios/limites.py). Trae el aviso."""


def resenas_publicas(especialista):
    """Reseñas del especialista, más recientes primero, con autores y comentarios precargados.

    Incluye las ocultas: la plantilla las muestra sin texto ni nombre.
    """
    comentarios = ComentarioResena.objects.select_related('paciente').order_by('fecha', 'pk')
    return (Resena.objects.filter(cita__especialista=especialista)
            .select_related('cita__paciente')
            .prefetch_related(Prefetch('comentarios', queryset=comentarios,
                                       to_attr='comentarios_lista'))
            .order_by('-fecha', '-pk'))


def resumen(especialista):
    """{'promedio': 4.6, 'total': 12} con las reseñas que cuentan."""
    datos = (Resena.objects.filter(CUENTAN, cita__especialista=especialista)
             .aggregate(promedio=Avg('calificacion'), total=Count('pk')))
    promedio = datos['promedio']
    return {'promedio': round(float(promedio), 1) if promedio is not None else None,
            'total': datos['total']}


_RESENA = 'usuario__citas_como_especialista__resena'
_CUENTAN_DESDE_PERFIL = (Q(**{f'{_RESENA}__visible': True})
                         | Q(**{f'{_RESENA}__motivo_oculta__in': MOTIVOS_QUE_CUENTAN}))


def con_calificacion(perfiles):
    """Agrega perfil.promedio y perfil.total_resenas en la misma consulta."""
    return perfiles.annotate(
        promedio=Avg(f'{_RESENA}__calificacion', filter=_CUENTAN_DESDE_PERFIL),
        total_resenas=Count(f'{_RESENA}', filter=_CUENTAN_DESDE_PERFIL),
    )


def tiene_cita_completada(paciente, especialista):
    return Cita.objects.filter(paciente=paciente, especialista=especialista,
                               estado=Cita.Estado.COMPLETADA).exists()


def puede_comentar(usuario, especialista):
    """True si es paciente con una cita completada con ese especialista (RF-11)."""
    return (usuario.is_authenticated and usuario.rol == Usuario.Rol.PACIENTE
            and tiene_cita_completada(usuario, especialista))


def calificar(paciente, cita_pk, calificacion, comentario='', anonima=False):
    """Guarda la reseña de una cita del paciente.

    Revisa otra vez dentro de la transacción que la cita sea suya, completada y sin reseña;
    select_for_update evita duplicados por doble envío. Lanza Cita.DoesNotExist,
    CitaNoCalificable o LimiteDeResenas.
    """
    with transaction.atomic():
        Usuario.objects.select_for_update().get(pk=paciente.pk)
        cita = Cita.objects.select_for_update().get(pk=cita_pk, paciente=paciente)
        if cita.estado != Cita.Estado.COMPLETADA or Resena.objects.filter(cita=cita).exists():
            raise CitaNoCalificable
        suyas = Resena.objects.filter(cita__paciente=paciente)
        if limites.cuantos_recientes(suyas, 'fecha', limites.DIA) >= limites.RESENAS_POR_DIA:
            raise LimiteDeResenas(limites.AVISO_RESENAS)
        try:
            # Si la base rechaza un duplicado, solo se deshace esto
            with transaction.atomic():
                return Resena.objects.create(
                    cita=cita, calificacion=calificacion, comentario=comentario,
                    anonima=anonima)
        except IntegrityError:
            raise CitaNoCalificable


def comentar(paciente, resena, texto):
    """Guarda el comentario. La restricción única evita duplicados. Lanza LimiteDeResenas."""
    try:
        with transaction.atomic():
            Usuario.objects.select_for_update().get(pk=paciente.pk)
            suyos = ComentarioResena.objects.filter(paciente=paciente)
            if (limites.cuantos_recientes(suyos, 'fecha', limites.HORA)
                    >= limites.COMENTARIOS_POR_HORA):
                raise LimiteDeResenas(limites.AVISO_COMENTARIOS)
            return ComentarioResena.objects.create(
                resena=resena, paciente=paciente, comentario=texto)
    except IntegrityError:
        raise ComentarioRepetido
