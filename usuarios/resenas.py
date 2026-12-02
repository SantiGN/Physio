"""Reglas de las reseñas y sus comentarios (RF-10, RF-11, RF-13).

Las vistas usan estas funciones; así cada regla vive en un solo lugar:
- calificar(): guarda la reseña de una cita, revisando todo dentro de una transacción.
- puede_comentar(): quién puede comentar las reseñas de un especialista.
- resumen() y con_calificacion(): promedio y número de reseñas que CUENTAN.

Moderación transparente: una reseña oculta no desaparece del perfil (se muestra
"Reseña ocultada por moderación: <motivo>") y su calificación sigue contando en
el promedio, salvo que el motivo sea "spam o reseña falsa".
"""

from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Prefetch, Q

from . import limites
from .models import MOTIVOS_QUE_CUENTAN, Cita, ComentarioResena, Resena, Usuario

# Reseñas por página en el perfil público y en "Mis reseñas"
RESENAS_POR_PAGINA = 5

# Reseñas que entran en el promedio: las visibles y las ocultas por un motivo
# que no sea spam o reseña falsa. (Se escribe "en positivo", sin negar, para que
# la base lo calcule fila por fila.)
CUENTAN = Q(visible=True) | Q(motivo_oculta__in=MOTIVOS_QUE_CUENTAN)


class CitaNoCalificable(Exception):
    """La cita no está completada o ya tiene reseña."""


class ComentarioRepetido(Exception):
    """El paciente ya comentó esa reseña."""


class LimiteDeResenas(Exception):
    """Pasó el límite de reseñas o de comentarios (usuarios/limites.py). Trae el aviso."""


def resenas_publicas(especialista):
    """Todas las reseñas de un especialista, de la más reciente a la más antigua.

    Incluye las ocultas: la plantilla las muestra como "ocultada por moderación"
    sin texto ni nombre. Trae de una vez al paciente (para su nombre) y los
    comentarios de cada reseña (en resena.comentarios_lista), con su autor.
    """
    comentarios = ComentarioResena.objects.select_related('paciente').order_by('fecha', 'pk')
    return (Resena.objects.filter(cita__especialista=especialista)
            .select_related('cita__paciente')
            .prefetch_related(Prefetch('comentarios', queryset=comentarios,
                                       to_attr='comentarios_lista'))
            .order_by('-fecha', '-pk'))


def resumen(especialista):
    """{'promedio': 4.6, 'total': 12} con las reseñas que cuentan.

    Sin reseñas que cuenten: {'promedio': None, 'total': 0}.
    """
    datos = (Resena.objects.filter(CUENTAN, cita__especialista=especialista)
             .aggregate(promedio=Avg('calificacion'), total=Count('pk')))
    promedio = datos['promedio']
    return {'promedio': round(float(promedio), 1) if promedio is not None else None,
            'total': datos['total']}


# Camino desde un PerfilEspecialista hasta sus reseñas (perfil -> usuario -> citas -> reseña)
_RESENA = 'usuario__citas_como_especialista__resena'
_CUENTAN_DESDE_PERFIL = (Q(**{f'{_RESENA}__visible': True})
                         | Q(**{f'{_RESENA}__motivo_oculta__in': MOTIVOS_QUE_CUENTAN}))


def con_calificacion(perfiles):
    """Agrega a cada perfil su promedio y su número de reseñas que cuentan.

    perfil.promedio (None si no tiene) y perfil.total_resenas. Lo calcula la
    base de datos en la misma consulta (sin SQL crudo).
    """
    return perfiles.annotate(
        promedio=Avg(f'{_RESENA}__calificacion', filter=_CUENTAN_DESDE_PERFIL),
        total_resenas=Count(f'{_RESENA}', filter=_CUENTAN_DESDE_PERFIL),
    )


def tiene_cita_completada(paciente, especialista):
    return Cita.objects.filter(paciente=paciente, especialista=especialista,
                               estado=Cita.Estado.COMPLETADA).exists()


def puede_comentar(usuario, especialista):
    """True si es paciente y tuvo una cita completada con ese especialista (RF-11).

    Además, nadie comenta su propia reseña ni una reseña oculta: eso se revisa
    reseña por reseña.
    """
    return (usuario.is_authenticated and usuario.rol == Usuario.Rol.PACIENTE
            and tiene_cita_completada(usuario, especialista))


def calificar(paciente, cita_pk, calificacion, comentario='', anonima=False):
    """Guarda la reseña de una cita del paciente.

    Revisa otra vez, dentro de una transacción, que la cita sea suya, que esté
    completada y que no tenga reseña. select_for_update "aparta" la cita: si
    el paciente envía el formulario dos veces seguidas, la segunda espera y ve
    que ya existe la reseña.
    Lanza Cita.DoesNotExist si la cita no es suya, CitaNoCalificable si no se puede y
    LimiteDeResenas si ya publicó RESENAS_POR_DIA reseñas en 24 horas.
    """
    with transaction.atomic():
        # Aparta la cuenta: dos reseñas a la vez (de citas distintas) se revisan en fila
        Usuario.objects.select_for_update().get(pk=paciente.pk)
        cita = Cita.objects.select_for_update().get(pk=cita_pk, paciente=paciente)
        if cita.estado != Cita.Estado.COMPLETADA or Resena.objects.filter(cita=cita).exists():
            raise CitaNoCalificable
        suyas = Resena.objects.filter(cita__paciente=paciente)
        if limites.cuantos_recientes(suyas, 'fecha', limites.DIA) >= limites.RESENAS_POR_DIA:
            raise LimiteDeResenas(limites.AVISO_RESENAS)
        try:
            # atomic interno: si la base rechaza un duplicado, solo se deshace esto
            with transaction.atomic():
                return Resena.objects.create(
                    cita=cita, calificacion=calificacion, comentario=comentario,
                    anonima=anonima)
        except IntegrityError:
            raise CitaNoCalificable


def comentar(paciente, resena, texto):
    """Guarda el comentario. La restricción única de la base evita duplicados.

    LimiteDeResenas si ya publicó COMENTARIOS_POR_HORA comentarios en la última hora.
    """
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
