"""Notificaciones (RF-12): cuándo se crean, qué dicen y a dónde llevan.

- Citas, chat, verificación, foto de perfil, códigos e incidencias avisan a la otra
parte en la campana. Un chat no repite el aviso si ya hay uno sin leer.
- Avisos del panel ("Novedades") para cada administrador: solicitudes nuevas,
escalamientos y palabras marcadas.
- Nunca datos de salud, motivos de rechazo, texto del chat ni a quién se reporta
(excepción: el motivo de quitar la foto). Se muestran escapados, nunca con |safe.
- enviar_recordatorios(): correo un día antes de cada cita confirmada, una vez por persona.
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
    """Nombre completo o un texto genérico (nunca el usuario ni el correo)."""
    return usuario.get_full_name() or NOMBRE_SIN_DATOS


def cuando(cita):
    """Igual que citas.texto_de_cita; no se importa porque citas.py importa este archivo."""
    local = timezone.localtime(cita.fecha_hora)
    dia = date_format(local, 'l j \\d\\e F').lower()
    return f'{dia} a las {formato_hora(local)}'


def crear(usuario, tipo, mensaje, **objeto):
    """Guarda el aviso. objeto: cita=, conversacion= o codigo=."""
    return Notificacion.objects.create(
        usuario=usuario, tipo=tipo, mensaje=mensaje[:Notificacion.MAX_MENSAJE], **objeto)


def cita_solicitada(cita):
    """Avisa al especialista de una cita solicitada."""
    return crear(cita.especialista, Tipo.CITA_SOLICITADA,
                 f'{nombre(cita.paciente)} solicitó una cita para el {cuando(cita)}. '
                 'Confírmala o recházala.', cita=cita)


# (tipo, texto para el paciente)
TEXTOS_AL_PACIENTE = {
    'confirmar': (Tipo.CITA_CONFIRMADA, '{otro} confirmó tu cita del {cuando}.'),
    'rechazar': (Tipo.CITA_RECHAZADA, '{otro} rechazó tu solicitud de cita del {cuando}. '
                                      'Puedes elegir otro horario.'),
    'cancelar': (Tipo.CITA_CANCELADA, '{otro} canceló tu cita del {cuando}.'),
    'completar': (Tipo.CITA_COMPLETADA, 'Tu cita con {otro} del {cuando} quedó completada. '
                                        'Califícala para ayudar a otros pacientes.'),
}


def cita_respondida(cita, accion):
    """El especialista cambió el estado de la cita: avisa al paciente."""
    tipo, texto = TEXTOS_AL_PACIENTE[accion]
    return crear(cita.paciente, tipo,
                 texto.format(otro=nombre(cita.especialista), cuando=cuando(cita)), cita=cita)


def cita_cancelada_por_paciente(cita):
    """El paciente canceló: avisa al especialista."""
    return crear(cita.especialista, Tipo.CITA_CANCELADA,
                 f'{nombre(cita.paciente)} canceló la cita del {cuando(cita)}. '
                 'El horario quedó libre.', cita=cita)


def cita_cancelada_por_suspension(cita, suspendido):
    """Se suspendió una cuenta y su cita se canceló: avisa a la otra persona.

    No dice por qué (puede ser un reporte). No avisa a quien se suspendió ni a cuentas
    desactivadas.
    """
    otra = cita.especialista if suspendido.pk == cita.paciente_id else cita.paciente
    if not otra.is_active:
        return None
    return crear(otra, Tipo.CITA_CANCELADA,
                 f'La cuenta de {nombre(suspendido)} ya no está disponible en Physio y se '
                 f'canceló la cita del {cuando(cita)}. El horario quedó libre.', cita=cita)


def cita_reprogramada(cita, por):
    """Alguien cambió la fecha y hora: avisa a la otra parte."""
    if por == Cita.ReprogramadaPor.PACIENTE:
        return crear(cita.especialista, Tipo.CITA_REPROGRAMADA,
                     f'{nombre(cita.paciente)} cambió su cita al {cuando(cita)}. '
                     'Confírmala o recházala.', cita=cita)
    return crear(cita.paciente, Tipo.CITA_REPROGRAMADA,
                 f'{nombre(cita.especialista)} cambió tu cita al {cuando(cita)}. '
                 'La cita sigue confirmada.', cita=cita)


def mensaje_nuevo(mensaje):
    """Avisa al otro participante si no tiene ya un aviso sin leer. Nunca el texto."""
    conversacion = mensaje.conversacion
    para = conversacion.otro(mensaje.remitente)
    ya_avisado = Notificacion.objects.filter(
        usuario=para, tipo=Tipo.MENSAJE, conversacion=conversacion, leida=False).exists()
    if ya_avisado:
        return None
    return crear(para, Tipo.MENSAJE, f'{nombre(mensaje.remitente)} te envió un mensaje.',
                 conversacion=conversacion)


def marcar_leidas_de_conversacion(usuario, conversacion):
    """Al abrir la conversación, su aviso ya no hace falta."""
    return Notificacion.objects.filter(
        usuario=usuario, tipo=Tipo.MENSAJE, conversacion=conversacion, leida=False,
    ).update(leida=True)


AVISO_VERIFICADO = ('Tu perfil ya está verificado: aparece en la búsqueda y puedes '
                    'recibir citas.')
AVISO_NO_VERIFICADO = ('Tu solicitud de verificación fue rechazada. Revisa el motivo en Mi '
                       'perfil y verificación.')


def verificacion_revisada(solicitud):
    """Aprobada o rechazada. El motivo no va en el aviso: se lee en Mi perfil."""
    if solicitud.estado == solicitud.Estado.APROBADA:
        return crear(solicitud.especialista, Tipo.VERIFICACION_APROBADA, AVISO_VERIFICADO)
    return crear(solicitud.especialista, Tipo.VERIFICACION_RECHAZADA, AVISO_NO_VERIFICADO)


def foto_retirada(especialista, motivo):
    """Foto quitada desde el panel. Excepción: aquí sí va el motivo, para que sepa qué corregir."""
    return crear(especialista, Tipo.FOTO_RETIRADA,
                 f'Retiramos tu foto de perfil. Motivo: {motivo}. Puedes subir otra en Mi '
                 'perfil.')


PasoTipo = PropuestaCodigo.Tipo
# (tipo de paso, ¿lo dio el especialista?) -> texto para el otro lado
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
    """Un paso de la negociación: avisa al otro lado (Marketing que lo creó o el especialista)."""
    codigo = paso.codigo
    del_especialista = paso.autor_id is not None and paso.autor_id == codigo.especialista_id
    texto = TEXTOS_CODIGO.get((paso.tipo, del_especialista))
    para = codigo.creado_por if del_especialista else codigo.especialista
    if texto is None or para is None:
        return None
    return crear(para, Tipo.CODIGO,
                 texto.format(codigo=codigo.codigo, especialista=nombre(codigo.especialista)),
                 codigo=codigo)


# Igual que promociones.filtro_pestana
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


# Avisos para el administrador (portada del panel, "Novedades")

def administradores():
    """Cuentas activas que son "el Administrador", calculado en la base."""
    return Usuario.objects.filter(is_staff=True, is_active=True).exclude(
        rol__in=(Usuario.Rol.DOCTOR, Usuario.Rol.SOPORTE, Usuario.Rol.MARKETING))


def avisar_administradores(tipo, mensaje, **objeto):
    """Un aviso para cada administrador."""
    return Notificacion.objects.bulk_create([
        Notificacion(usuario=admin, tipo=tipo, mensaje=mensaje[:Notificacion.MAX_MENSAJE],
                     **objeto)
        for admin in administradores()])


def solicitud_nueva(solicitud):
    """Solo el nombre: ni la cédula ni las fotos."""
    return avisar_administradores(
        Tipo.SOLICITUD_VERIFICACION,
        f'{nombre(solicitud.especialista)} envió documentos para verificar su perfil.',
        solicitud=solicitud)


def incidencia_escalada(incidencia):
    """Soporte escaló algo. Solo el folio y el motivo de la lista: nunca la descripción ni la nota."""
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


# Incidencias y reportes de usuario (Soporte y quien los envió)

def _descripcion_de(incidencia):
    """Folio y tipo (o motivo de la lista). Nada escrito por la persona."""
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
    """Un aviso para cada cuenta de Soporte. No dice quién la envió."""
    texto = f'Nuevo en Soporte: {_descripcion_de(incidencia)}.'
    return Notificacion.objects.bulk_create([
        Notificacion(usuario=soporte, tipo=Tipo.INCIDENCIA_NUEVA,
                     mensaje=texto[:Notificacion.MAX_MENSAJE], incidencia=incidencia)
        for soporte in cuentas_de_soporte()])


def incidencia_resuelta(incidencia, estado_anterior):
    """La incidencia se resolvió: avisa a quien la escaló y a quien la envió.

    Nunca a la persona reportada ni dice quién reportó.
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
    """Palabras marcadas: solo el número de la conversación, ni texto ni nombres.

    Solo al crear la alerta, para no repetir el aviso.
    """
    return avisar_administradores(
        Tipo.ALERTA_CHAT,
        f'Alerta de chat: la conversación {alerta.conversacion_id} tiene un mensaje con '
        'palabras marcadas. Revísala en el panel.',
        alerta=alerta)


def novedades_del_panel(usuario, cuantas=10):
    """Los últimos avisos del panel de este administrador."""
    return list(Notificacion.objects
                .filter(usuario=usuario, tipo__in=Notificacion.TIPOS_DEL_PANEL)
                .order_by('-fecha_creacion', '-pk')[:cuantas])


def enlace_de(notificacion):
    """Dirección del aviso armada con reverse(), nunca una guardada por alguien.

    Las páginas destino revisan sus propios permisos.
    """
    # Van antes de las del panel: el administrador no las recibe ni puede abrirlas.
    if notificacion.tipo in (Tipo.INCIDENCIA_NUEVA, Tipo.ESCALADA_RESUELTA):
        if notificacion.incidencia_id:
            return reverse('detalle_incidencia', args=[notificacion.incidencia_id])
        return reverse('panel_soporte')
    if notificacion.tipo == Tipo.INCIDENCIA_RESUELTA:
        return reverse('mis_reportes')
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
    """Número de la campana."""
    if not usuario.is_authenticated:
        return 0
    return Notificacion.objects.filter(usuario=usuario, leida=False).count()


# Recordatorio por correo un día antes

def citas_para_recordar(hoy):
    """Citas confirmadas de mañana a las que les falta algún recordatorio."""
    inicio = agenda.inicio_del_dia(hoy + timedelta(days=1))
    return (Cita.objects
            .filter(estado=Cita.Estado.CONFIRMADA, fecha_hora__gte=inicio,
                    fecha_hora__lt=inicio + timedelta(days=1))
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
        from_email=None,
        recipient_list=[para.email],
    )


def _recordar_a(cita, campo, para, otro, es_paciente):
    """Manda el recordatorio a una persona de la cita. True si lo mandó.

    Un UPDATE condicional aparta el envío: si el comando corre dos veces a la vez, solo uno
    lo logra. Si el correo falla se regresa el valor para reintentar solo a esa persona.
    """
    if not (para.is_active and para.email):
        return False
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
    """Recordatorios de las citas de mañana, por separado. Devuelve cuántos correos mandó."""
    hoy = hoy or timezone.localdate()
    enviados = 0
    for cita in citas_para_recordar(hoy):
        enviados += _recordar_a(cita, 'recordatorio_paciente_para',
                                cita.paciente, cita.especialista, es_paciente=True)
        enviados += _recordar_a(cita, 'recordatorio_especialista_para',
                                cita.especialista, cita.paciente, es_paciente=False)
    return enviados
