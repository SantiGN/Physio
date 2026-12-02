"""Reglas del chat (RF-09) en un solo lugar. Las usan las vistas (views_chat.py).

Quién puede chatear:
- Un PACIENTE con un especialista VERIFICADO y con la cuenta activa.
- La conversación se crea con el primer mensaje del paciente (empezar()).
- El especialista solo responde conversaciones que ya existen.
- Solo los dos participantes ven y escriben. Cualquier otra persona (otro
  paciente, otro especialista, Soporte, un administrador desde la app) recibe 404.
  El Administrador solo consulta los chats desde el panel, para moderar.

Límites:
- Texto de 1 a 1000 caracteres; vacío o solo espacios no se guarda.
- Máximo 30 mensajes por minuto y 500 al día por usuario (los números están en
  usuarios/limites.py). Se cuentan los mensajes que la persona guardó en esa
  ventana, dentro de una transacción que "aparta" su cuenta: si manda muchos al
  mismo tiempo, se revisan uno por uno.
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
# Cuántos mensajes se muestran al abrir una conversación y cuántos devuelve, como
# mucho, cada consulta de chat.js. Así una conversación muy larga no hace lenta la página.
MENSAJES_EN_PANTALLA = 100
MAX_NUEVOS_POR_CONSULTA = 50
# Conversaciones que muestra la lista /chat/ (las más recientes). Un paciente tiene una
# por especialista; esto protege la página de un especialista con muchísimos pacientes.
CONVERSACIONES_EN_LISTA = 100


class LimiteDeMensajes(Exception):
    """La persona pasó el límite de mensajes por minuto o por día (usuarios/limites.py)."""


class NoSePuedeEscribir(Exception):
    """El especialista ya no está verificado o alguna de las cuentas está desactivada."""


def usa_el_chat(usuario):
    """Solo pacientes y especialistas tienen chat."""
    return usuario.is_authenticated and usuario.rol in (Usuario.Rol.PACIENTE, Usuario.Rol.DOCTOR)


def especialista_disponible(especialista):
    """True si es un especialista verificado con la cuenta activa (con él se puede chatear)."""
    return (especialista.is_active and especialista.rol == Usuario.Rol.DOCTOR
            and PerfilEspecialista.objects.filter(
                usuario=especialista,
                estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO).exists())


def se_puede_escribir(conversacion):
    """En una conversación que ya existe se escribe solo si las dos cuentas siguen
    activas y el especialista sigue verificado. Los mensajes viejos se siguen viendo."""
    return conversacion.paciente.is_active and especialista_disponible(conversacion.especialista)


def conversaciones_de(usuario):
    """Las conversaciones donde participa el usuario, la más reciente primero.

    Cada una trae (calculado por la base de datos, en una sola consulta):
      ultimo_texto  texto del último mensaje
      ultima_fecha  fecha del último mensaje
      no_leidos     mensajes del OTRO que el usuario todavía no ha abierto
    """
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
    """Cuántos mensajes de otras personas tiene sin leer (para el menú, si se agrega)."""
    if not usa_el_chat(usuario):
        return 0
    return (Mensaje.objects
            .filter(Q(conversacion__paciente=usuario) | Q(conversacion__especialista=usuario),
                    leido=False)
            .exclude(remitente=usuario).count())


def conversacion_de(usuario, pk):
    """La conversación número pk SOLO si el usuario participa en ella; si no, None.

    La vista responde 404 con None: igual que si no existiera, así no se revela nada.
    """
    if not usa_el_chat(usuario):
        return None
    return (Conversacion.objects.select_related('paciente', 'especialista')
            .filter(Q(paciente=usuario) | Q(especialista=usuario), pk=pk).first())


def marcar_leidos(conversacion, usuario):
    """Marca como leídos los mensajes del OTRO participante. Devuelve cuántos cambió.

    Solo la llaman las pantallas de los participantes: el panel del
    Administrador nunca la usa (consultar no marca nada).
    También marca como leído el aviso de la campana de esta conversación: así,
    el siguiente mensaje que llegue vuelve a avisar.
    """
    notificaciones.marcar_leidas_de_conversacion(usuario, conversacion)
    return (conversacion.mensajes.filter(leido=False).exclude(remitente=usuario)
            .update(leido=True))


def mensajes_despues_de(conversacion, despues_de, limite=MAX_NUEVOS_POR_CONSULTA):
    """Mensajes de ESTA conversación con número mayor a despues_de (los nuevos)."""
    return list(conversacion.mensajes.filter(pk__gt=despues_de)
                .select_related('remitente').order_by('pk')[:limite])


def ultimos_mensajes(conversacion, cuantos=MENSAJES_EN_PANTALLA):
    """Los últimos `cuantos` mensajes, del más viejo al más nuevo, y si hay más antes."""
    recientes = list(conversacion.mensajes.select_related('remitente')
                     .order_by('-pk')[:cuantos + 1])
    hay_mas = len(recientes) > cuantos
    return list(reversed(recientes[:cuantos])), hay_mas


def _guardar(conversacion, remitente, texto):
    """Revisa los límites (por minuto y por día) y guarda el mensaje. Va DENTRO de una
    transacción.

    select_for_update "aparta" la cuenta del remitente: si llegan varios mensajes
    suyos a la vez, esperan en fila y cada uno ve los que ya se guardaron.
    """
    Usuario.objects.select_for_update().get(pk=remitente.pk)
    suyos = Mensaje.objects.filter(remitente=remitente)
    if limites.cuantos_recientes(suyos, 'fecha_hora', limites.MINUTO) >= MAX_MENSAJES_POR_MINUTO:
        raise LimiteDeMensajes(AVISO_LIMITE)
    if limites.cuantos_recientes(suyos, 'fecha_hora', limites.DIA) >= limites.MENSAJES_POR_DIA:
        raise LimiteDeMensajes(limites.AVISO_MENSAJES_DIA)
    mensaje = Mensaje.objects.create(conversacion=conversacion, remitente=remitente, texto=texto)
    # Aviso en la campana del otro (sin el texto; no se repite si ya tiene uno sin leer)
    notificaciones.mensaje_nuevo(mensaje)
    # Alerta silenciosa para el administrador si trae una palabra marcada. El mensaje ya
    # está guardado y se entrega igual; esto nunca lanza (palabras_marcadas.revisar_mensaje).
    palabras_marcadas.revisar_mensaje(mensaje)
    return mensaje


def enviar(conversacion, remitente, texto):
    """Mensaje en una conversación que YA existe (paciente o especialista).

    El texto ya viene limpio del formulario (sin espacios a los lados, 1 a 1000).
    Lanza NoSePuedeEscribir o LimiteDeMensajes.
    """
    if not conversacion.participa(remitente):
        raise NoSePuedeEscribir  # las vistas ya lo revisan; esto es una segunda protección
    with transaction.atomic():
        if not se_puede_escribir(conversacion):
            raise NoSePuedeEscribir(AVISO_NO_DISPONIBLE)
        return _guardar(conversacion, remitente, texto)


def empezar(paciente, especialista, texto):
    """Primer mensaje del paciente: crea la conversación (si no existía) y el mensaje.

    Si ya existía, el mensaje se agrega a esa misma (nunca hay dos por pareja).
    Devuelve (conversacion, mensaje). Lanza NoSePuedeEscribir o LimiteDeMensajes.
    """
    if paciente.rol != Usuario.Rol.PACIENTE or not paciente.is_active:
        raise NoSePuedeEscribir
    with transaction.atomic():
        if not especialista_disponible(especialista):
            raise NoSePuedeEscribir(AVISO_NO_DISPONIBLE)
        try:
            # Punto de guardado: si otro envío creó la conversación justo ahora,
            # la restricción única lo detecta y usamos la que ya existe.
            with transaction.atomic():
                conversacion, _ = Conversacion.objects.get_or_create(
                    paciente=paciente, especialista=especialista)
        except IntegrityError:
            conversacion = Conversacion.objects.get(paciente=paciente, especialista=especialista)
        return conversacion, _guardar(conversacion, paciente, texto)
