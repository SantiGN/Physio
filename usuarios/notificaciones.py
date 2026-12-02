"""Notificaciones (RF-12) en un solo lugar: cuándo se crean, qué dicen y a dónde llevan.

Avisos dentro de la app (tabla Notificacion, la campana del menú):
- Citas: se solicita (al especialista); se confirma, se rechaza o se cancela (a la
  otra parte); se reprograma (a la otra parte); se marca completada (al paciente,
  invitándolo a calificar); se cancela porque se suspendió una de las cuentas (a la
  otra persona; no se dice el motivo de la suspensión).
- Chat: llega un mensaje nuevo (al otro participante). Si ya tiene un aviso SIN LEER
  de esa conversación, no se crea otro: así 10 mensajes seguidos no llenan la lista.
  Al abrir la conversación, su aviso se marca como leído (marcar_leidas_de_conversacion).
- Verificación: el administrador aprueba o rechaza la solicitud (al especialista).
- Foto de perfil: el administrador la quita desde el panel (al especialista, con el
  motivo y enlace a Mi perfil).
- Códigos de descuento: cada paso de la negociación (al otro lado: Marketing o el
  especialista). Lo llama PropuestaCodigo.anotar, por donde pasan todos los pasos.

Incidencias y reportes de usuario (campana de la app; solo folio y, en un reporte, el
motivo de la lista cerrada: nunca la descripción, la nota, el chat ni a quién se reporta):
- Llega una nueva: a cada cuenta activa de Soporte.
- El administrador resuelve una que Soporte escaló: a quien la escaló (escalada_por).
- Se resuelve (Soporte o administrador): a quien la envió, solo si tenía cuenta.
La persona reportada nunca recibe aviso.

Avisos del panel interno (para cada Administrador, sección "Novedades" de la portada):
- Un especialista envía documentos (solicitud de verificación nueva).
- Soporte escala una incidencia o un reporte de usuario.
- Un mensaje de chat coincide con la lista de palabras marcadas (palabras_marcadas.py):
  solo el número de la conversación, nunca el mensaje ni las palabras ni los nombres.

Reglas del texto: solo nombres, fechas y el código. NUNCA datos de salud, el
motivo del rechazo ni el texto del chat (excepción: el motivo de quitar la foto). El texto lo arma el servidor; en la
plantilla se muestra escapado (nunca |safe).

Recordatorio por correo: enviar_recordatorios() (comando de gestión del mismo
nombre, una vez al día) avisa a paciente y especialista un día antes de cada cita
confirmada, una sola vez por persona y por fecha y hora de la cita.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import F
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from . import agenda
from .models import Cita, CodigoDescuento, Notificacion, PropuestaCodigo, Usuario, formato_hora

logger = logging.getLogger(__name__)

Tipo = Notificacion.Tipo
NOMBRE_SIN_DATOS = 'Usuario de Physio'


def nombre(usuario):
    """Nombre completo; si no tiene, un texto genérico (nunca el usuario ni el correo)."""
    return usuario.get_full_name() or NOMBRE_SIN_DATOS


def cuando(cita):
    """'lunes 30 de noviembre a las 9:00' (hora de México).

    Es igual a citas.texto_de_cita. No la importamos de ahí porque citas.py ya
    importa este archivo (se harían un círculo).
    """
    local = timezone.localtime(cita.fecha_hora)
    dia = date_format(local, 'l j \\d\\e F').lower()
    return f'{dia} a las {formato_hora(local)}'


def crear(usuario, tipo, mensaje, **objeto):
    """Guarda el aviso. objeto: cita=, conversacion= o codigo= (de qué trata)."""
    return Notificacion.objects.create(
        usuario=usuario, tipo=tipo, mensaje=mensaje[:Notificacion.MAX_MENSAJE], **objeto)


# ===== Citas =====

def cita_solicitada(cita):
    """El paciente pidió una cita: avisa al especialista."""
    return crear(cita.especialista, Tipo.CITA_SOLICITADA,
                 f'{nombre(cita.paciente)} solicitó una cita para el {cuando(cita)}. '
                 'Confírmala o recházala.', cita=cita)


# Lo que hace el especialista desde su pestaña Citas -> (tipo, texto para el paciente)
TEXTOS_AL_PACIENTE = {
    'confirmar': (Tipo.CITA_CONFIRMADA, '{otro} confirmó tu cita del {cuando}.'),
    'rechazar': (Tipo.CITA_RECHAZADA, '{otro} rechazó tu solicitud de cita del {cuando}. '
                                      'Puedes elegir otro horario.'),
    'cancelar': (Tipo.CITA_CANCELADA, '{otro} canceló tu cita del {cuando}.'),
    'completar': (Tipo.CITA_COMPLETADA, 'Tu cita con {otro} del {cuando} quedó completada. '
                                        'Califícala para ayudar a otros pacientes.'),
}


def cita_respondida(cita, accion):
    """El especialista confirmó, rechazó, canceló o completó la cita: avisa al paciente.

    accion: una clave de TEXTOS_AL_PACIENTE (las mismas de views.ACCIONES_ESPECIALISTA).
    """
    tipo, texto = TEXTOS_AL_PACIENTE[accion]
    return crear(cita.paciente, tipo,
                 texto.format(otro=nombre(cita.especialista), cuando=cuando(cita)), cita=cita)


def cita_cancelada_por_paciente(cita):
    """El paciente canceló desde Mis citas: avisa al especialista."""
    return crear(cita.especialista, Tipo.CITA_CANCELADA,
                 f'{nombre(cita.paciente)} canceló la cita del {cuando(cita)}. '
                 'El horario quedó libre.', cita=cita)


def cita_cancelada_por_suspension(cita, suspendido):
    """Se suspendió una cuenta y su cita se canceló: avisa a la OTRA persona.

    suspendido: el paciente o el especialista de la cita cuya cuenta se suspendió.
    El texto NO dice por qué (puede ser por un reporte): solo que la cuenta ya no está
    disponible y que el horario quedó libre. A quien se suspendió no se le avisa aquí:
    ya no puede entrar. Si la otra cuenta está desactivada, tampoco (no lo vería).
    Usa el tipo CITA_CANCELADA, así el enlace ya lleva a Mis citas o a Citas.
    """
    otra = cita.especialista if suspendido.pk == cita.paciente_id else cita.paciente
    if not otra.is_active:
        return None
    return crear(otra, Tipo.CITA_CANCELADA,
                 f'La cuenta de {nombre(suspendido)} ya no está disponible en Physio y se '
                 f'canceló la cita del {cuando(cita)}. El horario quedó libre.', cita=cita)


def cita_reprogramada(cita, por):
    """Alguien cambió la fecha y hora: avisa a la OTRA parte.

    por: Cita.ReprogramadaPor.PACIENTE o .ESPECIALISTA (quién la cambió).
    """
    if por == Cita.ReprogramadaPor.PACIENTE:
        return crear(cita.especialista, Tipo.CITA_REPROGRAMADA,
                     f'{nombre(cita.paciente)} cambió su cita al {cuando(cita)}. '
                     'Confírmala o recházala.', cita=cita)
    return crear(cita.paciente, Tipo.CITA_REPROGRAMADA,
                 f'{nombre(cita.especialista)} cambió tu cita al {cuando(cita)}. '
                 'La cita sigue confirmada.', cita=cita)


# ===== Chat =====

def mensaje_nuevo(mensaje):
    """Avisa al otro participante, salvo que ya tenga un aviso sin leer de esa conversación.

    Solo dice QUIÉN escribió: nunca el texto del mensaje.
    """
    conversacion = mensaje.conversacion
    para = conversacion.otro(mensaje.remitente)
    ya_avisado = Notificacion.objects.filter(
        usuario=para, tipo=Tipo.MENSAJE, conversacion=conversacion, leida=False).exists()
    if ya_avisado:
        return None
    return crear(para, Tipo.MENSAJE, f'{nombre(mensaje.remitente)} te envió un mensaje.',
                 conversacion=conversacion)


def marcar_leidas_de_conversacion(usuario, conversacion):
    """Al abrir la conversación, su aviso de mensajes nuevos ya no hace falta."""
    return Notificacion.objects.filter(
        usuario=usuario, tipo=Tipo.MENSAJE, conversacion=conversacion, leida=False,
    ).update(leida=True)


# ===== Verificación del especialista =====

AVISO_VERIFICADO = ('Tu perfil ya está verificado: aparece en la búsqueda y puedes '
                    'recibir citas.')
AVISO_NO_VERIFICADO = ('Tu solicitud de verificación fue rechazada. Revisa el motivo en Mi '
                       'perfil y verificación.')


def verificacion_revisada(solicitud):
    """El administrador aprobó o rechazó la solicitud. El motivo NO va en el aviso:
    el especialista lo lee en Mi perfil y verificación."""
    if solicitud.estado == solicitud.Estado.APROBADA:
        return crear(solicitud.especialista, Tipo.VERIFICACION_APROBADA, AVISO_VERIFICADO)
    return crear(solicitud.especialista, Tipo.VERIFICACION_RECHAZADA, AVISO_NO_VERIFICADO)


def foto_retirada(especialista, motivo):
    """El Administrador quitó la foto de perfil desde el panel (moderacion.quitar_foto_de_perfil).

    Excepción a "nunca el motivo": aquí el motivo SÍ va en el aviso, para que sepa qué
    corregir. Es el texto de la lista cerrada o, con "Otro", lo que escribió el
    Administrador (se muestra escapado). El enlace lleva a Mi perfil, para subir otra.
    """
    return crear(especialista, Tipo.FOTO_RETIRADA,
                 f'Retiramos tu foto de perfil. Motivo: {motivo}. Puedes subir otra en Mi '
                 'perfil.')


# ===== Códigos de descuento =====

PasoTipo = PropuestaCodigo.Tipo
# (tipo de paso, ¿lo dio el especialista?) -> texto para el OTRO lado
TEXTOS_CODIGO = {
    (PasoTipo.CREADO, False): 'Marketing te propuso el código {codigo}.',
    (PasoTipo.NUEVA_PROPUESTA, False): 'Marketing envió otra propuesta del código {codigo}.',
    (PasoTipo.ACEPTADO, False): 'Marketing aceptó tus cambios al código {codigo}.',
    (PasoTipo.RECHAZADO, False): 'Marketing rechazó tu contrapropuesta del código {codigo}.',
    (PasoTipo.CONTRAPROPUESTA, True): '{especialista} propuso cambios al código {codigo}.',
    (PasoTipo.ACEPTADO, True): '{especialista} aceptó el código {codigo}.',
    (PasoTipo.RECHAZADO, True): '{especialista} rechazó el código {codigo}.',
}


def codigo_cambio(paso):
    """Un paso de la negociación (PropuestaCodigo): avisa al otro lado.

    Si lo dio el especialista, avisa a la cuenta de Marketing que creó el código
    (si ya no existe, a nadie); si no, al especialista.
    """
    codigo = paso.codigo
    del_especialista = paso.autor_id is not None and paso.autor_id == codigo.especialista_id
    texto = TEXTOS_CODIGO.get((paso.tipo, del_especialista))
    para = codigo.creado_por if del_especialista else codigo.especialista
    if texto is None or para is None:
        return None
    return crear(para, Tipo.CODIGO,
                 texto.format(codigo=codigo.codigo, especialista=nombre(codigo.especialista)),
                 codigo=codigo)


# Estado del código -> pestaña de la lista (igual que promociones.filtro_pestana)
PESTANA_DE_ESTADO = {
    CodigoDescuento.Estado.PROPUESTO: 'propuestos',
    CodigoDescuento.Estado.CONTRAPROPUESTA: 'contrapropuestas',
    CodigoDescuento.Estado.ACEPTADO: 'aceptados',
    CodigoDescuento.Estado.RECHAZADO: 'rechazados',
}


def pestana_de_codigo(codigo, hoy):
    if codigo.estado != CodigoDescuento.Estado.RECHAZADO and codigo.vencido(hoy):
        return 'vencidos'
    return PESTANA_DE_ESTADO[codigo.estado]


# ===== Avisos para el Administrador (portada del panel interno, "Novedades") =====

def administradores():
    """Cuentas activas que son "el Administrador" (Usuario.es_administrador): staff
    sin rol de especialista, Soporte ni Marketing. Se calcula en la base de datos."""
    return Usuario.objects.filter(is_staff=True, is_active=True).exclude(
        rol__in=(Usuario.Rol.DOCTOR, Usuario.Rol.SOPORTE, Usuario.Rol.MARKETING))


def avisar_administradores(tipo, mensaje, **objeto):
    """Un aviso para CADA administrador (cada quien marca como leídos los suyos)."""
    return Notificacion.objects.bulk_create([
        Notificacion(usuario=admin, tipo=tipo, mensaje=mensaje[:Notificacion.MAX_MENSAJE],
                     **objeto)
        for admin in administradores()])


def solicitud_nueva(solicitud):
    """Un especialista envió documentos. Solo su nombre: ni la cédula ni las fotos."""
    return avisar_administradores(
        Tipo.SOLICITUD_VERIFICACION,
        f'{nombre(solicitud.especialista)} envió documentos para verificar su perfil.',
        solicitud=solicitud)


def incidencia_escalada(incidencia):
    """Soporte escaló una incidencia o un reporte de usuario.

    Solo el folio (y, en un reporte, el motivo de la lista cerrada): nunca la
    descripción ni la nota, que pueden tener datos de salud, ni nada del chat.
    """
    if incidencia.tipo == incidencia.Tipo.REPORTE_USUARIO:
        tipo = Tipo.REPORTE_ESCALADO
        texto = f'Soporte escaló el reporte de usuario {incidencia.folio}'
        if incidencia.motivo_reporte:
            texto += f' (motivo: {incidencia.get_motivo_reporte_display().lower()})'
        texto += '.'
    else:
        tipo = Tipo.INCIDENCIA_ESCALADA
        texto = (f'Soporte escaló la incidencia {incidencia.folio} '
                 f'({incidencia.get_tipo_display().lower()}).')
    return avisar_administradores(tipo, texto, incidencia=incidencia)


# ===== Incidencias y reportes de usuario (Soporte y quien los envió) =====

def _descripcion_de(incidencia):
    """'incidencia INC-2026-000007 (fallo de la aplicación)' o, en un reporte de usuario,
    'reporte de usuario INC-... (motivo: acoso u ofensas)'. Solo datos de listas
    cerradas: nada escrito por la persona."""
    if incidencia.tipo == incidencia.Tipo.REPORTE_USUARIO:
        texto = f'reporte de usuario {incidencia.folio}'
        if incidencia.motivo_reporte:
            texto += f' (motivo: {incidencia.get_motivo_reporte_display().lower()})'
        return texto
    return f'incidencia {incidencia.folio} ({incidencia.get_tipo_display().lower()})'


def cuentas_de_soporte():
    """Cuentas activas con rol soporte."""
    return Usuario.objects.filter(rol=Usuario.Rol.SOPORTE, is_active=True)


def incidencia_nueva(incidencia):
    """Llegó una incidencia o un reporte de usuario: un aviso para CADA cuenta de Soporte.

    No dice quién la envió. Se llama una sola vez, al crearla.
    """
    texto = f'Nuevo en Soporte: {_descripcion_de(incidencia)}.'
    return Notificacion.objects.bulk_create([
        Notificacion(usuario=soporte, tipo=Tipo.INCIDENCIA_NUEVA,
                     mensaje=texto[:Notificacion.MAX_MENSAJE], incidencia=incidencia)
        for soporte in cuentas_de_soporte()])


def incidencia_resuelta(incidencia, estado_anterior):
    """La incidencia pasó a resuelta (la llama Incidencia.cambiar_estado, una vez por cambio).

    - Si estaba escalada, la resolvió el administrador: avisa a Soporte que la escaló
      (escalada_por), si esa cuenta sigue activa con rol soporte.
    - Avisa a quien la envió, solo si tenía cuenta (reportante). Un administrador no
      recibe: no usa la app, así que no vería el aviso.
    Nunca avisa a la persona reportada ni dice quién reportó.
    """
    avisos = []
    escalo = incidencia.escalada_por
    if (estado_anterior == incidencia.Estado.ESCALADA and escalo is not None
            and escalo.is_active and escalo.rol == Usuario.Rol.SOPORTE):
        avisos.append(crear(
            escalo, Tipo.ESCALADA_RESUELTA,
            f'El administrador resolvió lo que escalaste: {_descripcion_de(incidencia)}.',
            incidencia=incidencia))
    autor = incidencia.reportante
    if autor is not None and autor.is_active and not autor.es_administrador:
        avisos.append(crear(
            autor, Tipo.INCIDENCIA_RESUELTA,
            f'Quedó resuelto tu envío: {_descripcion_de(incidencia)}.',
            incidencia=incidencia))
    return avisos


def alerta_de_chat(alerta):
    """Un mensaje de chat coincidió con la lista de palabras marcadas.

    Solo dice el número de la conversación: ni el texto del mensaje, ni la palabra que
    coincidió, ni los nombres de quienes chatean (se ven en el panel, con enlace a la
    conversación). La llama palabras_marcadas.registrar solo al CREAR la alerta, así una
    conversación sin revisar no repite el aviso.
    """
    return avisar_administradores(
        Tipo.ALERTA_CHAT,
        f'Alerta de chat: la conversación {alerta.conversacion_id} tiene un mensaje con '
        'palabras marcadas. Revísala en el panel.',
        alerta=alerta)


def novedades_del_panel(usuario, cuantas=10):
    """Los últimos avisos del panel de ESTE administrador (los de nadie más)."""
    return list(Notificacion.objects
                .filter(usuario=usuario, tipo__in=Notificacion.TIPOS_DEL_PANEL)
                .order_by('-fecha_creacion', '-pk')[:cuantas])


# ===== A dónde lleva cada aviso =====

def enlace_de(notificacion):
    """Dirección interna a la que lleva el aviso. La arma el servidor con reverse():
    nunca se guarda ni se lee una dirección escrita por alguien.

    Esas páginas revisan sus propios permisos (la cita de otro da 404).
    """
    # Incidencias en la app: Soporte ve el detalle; quien la envió, Mis reportes (solo
    # muestra folio, tipo, fecha y estado). Van ANTES de las del panel (el administrador
    # no los recibe y no puede abrir estas páginas).
    if notificacion.tipo in (Tipo.INCIDENCIA_NUEVA, Tipo.ESCALADA_RESUELTA):
        if notificacion.incidencia_id:
            return reverse('detalle_incidencia', args=[notificacion.incidencia_id])
        return reverse('panel_soporte')
    if notificacion.tipo == Tipo.INCIDENCIA_RESUELTA:
        return reverse('mis_reportes')
    # Avisos del panel: el registro dentro del panel interno
    if notificacion.solicitud_id:
        return reverse('admin:usuarios_solicitudverificacion_change',
                       args=[notificacion.solicitud_id])
    if notificacion.incidencia_id:
        return reverse('admin:usuarios_incidencia_change', args=[notificacion.incidencia_id])
    if notificacion.alerta_id:
        return reverse('admin:usuarios_alertachat_change', args=[notificacion.alerta_id])
    if notificacion.tipo in Notificacion.TIPOS_DEL_PANEL:
        return reverse('admin:index')  # ya no existe de qué hablaba
    rol = notificacion.usuario.rol
    if notificacion.cita_id:
        if notificacion.tipo == Tipo.CITA_COMPLETADA and rol == Usuario.Rol.PACIENTE:
            return reverse('calificar_cita', args=[notificacion.cita_id])
        ruta = 'mis_citas' if rol == Usuario.Rol.PACIENTE else 'citas_especialista'
        return f'{reverse(ruta)}#cita-{notificacion.cita_id}'
    if notificacion.conversacion_id:
        return reverse('chat_conversacion', args=[notificacion.conversacion_id])
    if notificacion.tipo in (Tipo.VERIFICACION_APROBADA, Tipo.VERIFICACION_RECHAZADA,
                             Tipo.FOTO_RETIRADA):
        return reverse('mi_perfil')
    if notificacion.codigo_id:
        ruta = 'panel_marketing' if rol == Usuario.Rol.MARKETING else 'mis_promociones'
        pestana = pestana_de_codigo(notificacion.codigo, timezone.localdate())
        return f'{reverse(ruta)}?pestana={pestana}#codigos'
    return reverse('notificaciones')


def sin_leer(usuario):
    """Cuántos avisos sin leer tiene (el número de la campana)."""
    if not usuario.is_authenticated:
        return 0
    return Notificacion.objects.filter(usuario=usuario, leida=False).count()


# ===== Recordatorio por correo un día antes =====

def citas_para_recordar(hoy):
    """Citas confirmadas de MAÑANA (hora de México) a las que todavía le falta el
    recordatorio a alguna de las dos personas, para su fecha y hora actual."""
    inicio = agenda.inicio_del_dia(hoy + timedelta(days=1))
    return (Cita.objects
            .filter(estado=Cita.Estado.CONFIRMADA, fecha_hora__gte=inicio,
                    fecha_hora__lt=inicio + timedelta(days=1))
            # Fuera solo las que ya tienen los DOS recordatorios para esa hora
            .exclude(recordatorio_paciente_para=F('fecha_hora'),
                     recordatorio_especialista_para=F('fecha_hora'))
            .select_related('paciente', 'especialista')
            .order_by('fecha_hora', 'pk'))


def _correo(para, otro, cita, es_paciente):
    contexto = {'usuario': para, 'otro': nombre(otro), 'cuando': cuando(cita),
                'es_paciente': es_paciente, 'NOMBRE_APP': settings.NOMBRE_APP}
    send_mail(
        subject=render_to_string('usuarios/recordatorio_asunto.txt', contexto).strip(),
        message=render_to_string('usuarios/recordatorio_correo.txt', contexto),
        from_email=None,  # usa DEFAULT_FROM_EMAIL
        recipient_list=[para.email],
    )


def _recordar_a(cita, campo, para, otro, es_paciente):
    """Manda el recordatorio a UNA persona de la cita. Devuelve True si lo mandó.

    campo: 'recordatorio_paciente_para' o 'recordatorio_especialista_para'.
    Para no mandarlo dos veces (si el comando se corre dos veces o en dos
    servidores a la vez), primero "apartamos" el envío con un UPDATE que solo
    cambia la fila si a esa persona todavía no se le avisó para esa hora: la base
    de datos deja que solo uno lo logre. Si el correo falla, se regresa el valor
    anterior SOLO de esa persona, para reintentarle a ella en la siguiente corrida.
    """
    if not (para.is_active and para.email):
        return False  # cuenta desactivada o sin correo: no se le manda
    apartado = (Cita.objects
                .filter(pk=cita.pk, estado=Cita.Estado.CONFIRMADA, fecha_hora=cita.fecha_hora)
                .exclude(**{campo: F('fecha_hora')})
                .update(**{campo: F('fecha_hora')}))
    if not apartado:
        return False  # ya se le avisó, o la cita cambió hace un instante
    try:
        _correo(para, otro, cita, es_paciente)
    except Exception:
        logger.exception('No se pudo enviar el recordatorio de la cita %s (%s)', cita.pk, campo)
        Cita.objects.filter(pk=cita.pk).update(**{campo: getattr(cita, campo)})
        return False
    return True


def enviar_recordatorios(hoy=None):
    """Manda el recordatorio de cada cita confirmada de mañana, a paciente y especialista
    por separado. Devuelve cuántos correos mandó."""
    hoy = hoy or timezone.localdate()
    enviados = 0
    for cita in citas_para_recordar(hoy):
        enviados += _recordar_a(cita, 'recordatorio_paciente_para',
                                cita.paciente, cita.especialista, es_paciente=True)
        enviados += _recordar_a(cita, 'recordatorio_especialista_para',
                                cita.especialista, cita.paciente, es_paciente=False)
    return enviados
