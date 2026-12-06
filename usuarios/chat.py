"""Reglas del chat (RF-09).

- Un paciente escribe primero a un especialista verificado y activo; el especialista solo
responde conversaciones existentes.
- Solo los dos participantes ven y escriben; cualquier otra persona recibe 404. El
administrador solo consulta desde el panel.
- Límites por minuto y por día (usuarios/limites.py), revisados dentro de una transacción
que aparta la cuenta, para que envíos simultáneos no se cuelen.
"""
from django.db import IntegrityError, transaction
from django.db.models import Count, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce

from . import limites, notificaciones, palabras_marcadas
from .models import Conversacion, Mensaje, PerfilEspecialista, Usuario

MAX_MENSAJES_POR_MINUTO = limites.MENSAJES_POR_MINUTO
AVISO_LIMITE = limites.AVISO_MENSAJES_MINUTO
AVISO_NO_DISPONIBLE = ('Este especialista no está disponible por ahora: no se pueden '
                       'enviar mensajes en esta conversación.')
# Así una conversación muy larga no hace lenta la página.
MENSAJES_EN_PANTALLA = 100
MAX_NUEVOS_POR_CONSULTA = 50
# Protege la lista de un especialista con muchísimos pacientes.
CONVERSACIONES_EN_LISTA = 100


class LimiteDeMensajes(Exception):
    """La persona pasó el límite de mensajes por minuto o por día (usuarios/limites.py)."""


class NoSePuedeEscribir(Exception):
    """El especialista ya no está verificado o alguna de las cuentas está desactivada."""


def usa_el_chat(usuario):
    """Solo pacientes y especialistas tienen chat."""
    return usuario.is_authenticated and usuario.rol in (Usuario.Rol.PACIENTE, Usuario.Rol.DOCTOR)


def especialista_disponible(especialista):
    """True si es un especialista verificado con la cuenta activa."""
    return (especialista.is_active and especialista.rol == Usuario.Rol.DOCTOR
            and PerfilEspecialista.objects.filter(
                usuario=especialista,
                estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO).exists())


def se_puede_escribir(conversacion):
    """Solo se escribe si las dos cuentas siguen activas y el especialista verificado."""
    return conversacion.paciente.is_active and especialista_disponible(conversacion.especialista)


def conversaciones_de(usuario):
    """Conversaciones del usuario, la más reciente primero, con último mensaje y no leídos."""
    ultimo = Mensaje.objects.filter(conversacion=OuterRef('pk')).order_by('-fecha_hora', '-pk')
    return (
        Conversacion.objects
        .filter(Q(paciente=usuario) | Q(especialista=usuario))
        .select_related('paciente', 'especialista')
        .annotate(
            ultimo_texto=Subquery(ultimo.values('texto')[:1]),
            ultima_fecha=Coalesce(Subquery(ultimo.values('fecha_hora')[:1]), 'fecha_creacion'),
            no_leidos=Count('mensajes', filter=Q(mensajes__leido=False)
                            & ~Q(mensajes__remitente=usuario)),
        )
        .order_by('-ultima_fecha', '-pk')
    )


def total_no_leidos(usuario):
    """Mensajes sin leer de otras personas."""
    if not usa_el_chat(usuario):
        return 0
    return (Mensaje.objects
            .filter(Q(conversacion__paciente=usuario) | Q(conversacion__especialista=usuario),
                    leido=False)
            .exclude(remitente=usuario).count())


def conversacion_de(usuario, pk):
    """La conversación pk solo si el usuario participa; si no, None (la vista da 404)."""
    if not usa_el_chat(usuario):
        return None
    return (Conversacion.objects.select_related('paciente', 'especialista')
            .filter(Q(paciente=usuario) | Q(especialista=usuario), pk=pk).first())


def marcar_leidos(conversacion, usuario):
    """Marca como leídos los mensajes del otro y el aviso de la campana.

    El panel del administrador nunca la usa: consultar no marca nada.
    """
    notificaciones.marcar_leidas_de_conversacion(usuario, conversacion)
    return (conversacion.mensajes.filter(leido=False).exclude(remitente=usuario)
            .update(leido=True))


def mensajes_despues_de(conversacion, despues_de, limite=MAX_NUEVOS_POR_CONSULTA):
    """Mensajes de esta conversación posteriores a despues_de."""
    return list(conversacion.mensajes.filter(pk__gt=despues_de)
                .select_related('remitente').order_by('pk')[:limite])


def ultimos_mensajes(conversacion, cuantos=MENSAJES_EN_PANTALLA):
    """Los últimos `cuantos` mensajes en orden y si hay más antes."""
    recientes = list(conversacion.mensajes.select_related('remitente')
                     .order_by('-pk')[:cuantos + 1])
    hay_mas = len(recientes) > cuantos
    return list(reversed(recientes[:cuantos])), hay_mas


def _guardar(conversacion, remitente, texto):
    """Revisa los límites y guarda el mensaje. Va dentro de una transacción.

    select_for_update aparta la cuenta: envíos simultáneos esperan en fila y cada uno ve
    los que ya se guardaron.
    """
    Usuario.objects.select_for_update().get(pk=remitente.pk)
    suyos = Mensaje.objects.filter(remitente=remitente)
    if limites.cuantos_recientes(suyos, 'fecha_hora', limites.MINUTO) >= MAX_MENSAJES_POR_MINUTO:
        raise LimiteDeMensajes(AVISO_LIMITE)
    if limites.cuantos_recientes(suyos, 'fecha_hora', limites.DIA) >= limites.MENSAJES_POR_DIA:
        raise LimiteDeMensajes(limites.AVISO_MENSAJES_DIA)
    mensaje = Mensaje.objects.create(conversacion=conversacion, remitente=remitente, texto=texto)
    # Sin el texto; no se repite si ya hay uno sin leer
    notificaciones.mensaje_nuevo(mensaje)
    # El mensaje se entrega igual; la alerta para el administrador nunca lanza.
    palabras_marcadas.revisar_mensaje(mensaje)
    return mensaje


def enviar(conversacion, remitente, texto):
    """Mensaje en una conversación existente. Lanza NoSePuedeEscribir o LimiteDeMensajes."""
    if not conversacion.participa(remitente):
        raise NoSePuedeEscribir  # segunda protección; las vistas ya lo revisan
    with transaction.atomic():
        if not se_puede_escribir(conversacion):
            raise NoSePuedeEscribir(AVISO_NO_DISPONIBLE)
        return _guardar(conversacion, remitente, texto)


def empezar(paciente, especialista, texto):
    """Primer mensaje del paciente: crea la conversación si no existía (nunca dos por pareja)."""
    if paciente.rol != Usuario.Rol.PACIENTE or not paciente.is_active:
        raise NoSePuedeEscribir
    with transaction.atomic():
        if not especialista_disponible(especialista):
            raise NoSePuedeEscribir(AVISO_NO_DISPONIBLE)
        try:
            # Si otro envío creó la conversación justo ahora, la restricción única lo detecta.
            with transaction.atomic():
                conversacion, _ = Conversacion.objects.get_or_create(
                    paciente=paciente, especialista=especialista)
        except IntegrityError:
            conversacion = Conversacion.objects.get(paciente=paciente, especialista=especialista)
        return conversacion, _guardar(conversacion, paciente, texto)
