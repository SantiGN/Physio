"""Agendar y reprogramar citas (RF-08, CU-09, CU-10) con todas las reglas en el servidor.

- La hora debe ser un horario libre real (agenda.es_horario_libre).
- El paciente no puede tener dos citas a la misma hora.
- Límites: 1 cita futura con el mismo especialista y 3 solicitudes pendientes en total.
- El código de descuento solo se guarda si vale para esa cita (usuarios/promociones.py).

Contra citas dobles hay dos protecciones:
1. Una transacción con select_for_update sobre especialista y paciente: la segunda
solicitud espera y ya ve la hora ocupada.
2. Las restricciones únicas de Cita: si algo se escapa, la base rechaza la segunda.
"""

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.formats import date_format

from . import agenda, notificaciones
from .models import Cita, Usuario, formato_hora
from .promociones import codigo_valido


class HorarioNoDisponible(Exception):
    """La hora ya se ocupó, ya pasó o no es del calendario del especialista."""


class PacienteOcupado(Exception):
    """El paciente ya tiene otra cita (solicitada o confirmada) a esa hora."""


class LimiteDeCitas(Exception):
    """El paciente llegó a un límite de citas. El mensaje es el aviso que se le muestra."""


# Evitan que una sola persona aparte muchas horas.
MAX_CITAS_CON_ESPECIALISTA = 1
MAX_SOLICITUDES_PENDIENTES = 3
AVISO_CITA_CON_ESPECIALISTA = 'Ya tienes una cita con este especialista.'
AVISO_SOLICITUDES_PENDIENTES = (
    f'Tienes {MAX_SOLICITUDES_PENDIENTES} solicitudes pendientes; espera a que te '
    'respondan o cancela alguna.')


def revisar_limites(paciente, especialista, sin_contar=None):
    """Lanza LimiteDeCitas si el paciente ya no puede pedir otra cita a este especialista.

    Solo cuentan citas futuras no rechazadas ni canceladas. sin_contar: la propia cita al
    reprogramar.
    """
    futuras = Cita.objects.filter(paciente=paciente, fecha_hora__gt=agenda.ahora_local())
    if sin_contar is not None:
        futuras = futuras.exclude(pk=sin_contar)
    con_especialista = futuras.filter(
        especialista=especialista, estado__in=Cita.ESTADOS_QUE_OCUPAN).count()
    if con_especialista >= MAX_CITAS_CON_ESPECIALISTA:
        raise LimiteDeCitas(AVISO_CITA_CON_ESPECIALISTA)
    pendientes = futuras.filter(estado=Cita.Estado.SOLICITADA).count()
    if pendientes >= MAX_SOLICITUDES_PENDIENTES:
        raise LimiteDeCitas(AVISO_SOLICITUDES_PENDIENTES)


def paciente_tiene_cita(paciente, inicio, sin_contar=None):
    """True si el paciente ya tiene una cita que empieza a menos de una hora de `inicio`."""
    citas = Cita.objects.filter(
        paciente=paciente,
        estado__in=Cita.ESTADOS_QUE_OCUPAN,
        fecha_hora__gt=inicio - agenda.DURACION_CITA,
        fecha_hora__lt=inicio + agenda.DURACION_CITA,
    )
    if sin_contar is not None:
        citas = citas.exclude(pk=sin_contar)
    return citas.exists()


def agendar(paciente, perfil, fecha, hora, codigo=''):
    """Guarda la cita como "solicitada" y la devuelve.

    El código se revisa otra vez dentro de la transacción aunque la vista ya lo haya hecho.
    Lanza HorarioNoDisponible, PacienteOcupado, LimiteDeCitas o CodigoNoValido sin guardar nada.
    """
    inicio = agenda.fecha_hora_mexico(fecha, hora)
    try:
        with transaction.atomic():
            # Siempre en el mismo orden (id menor primero) para que dos solicitudes no se
            # queden esperándose una a la otra.
            list(Usuario.objects.select_for_update()
                 .filter(pk__in=[paciente.pk, perfil.usuario_id]).order_by('pk'))
            if not agenda.es_horario_libre(perfil.usuario, fecha, hora):
                raise HorarioNoDisponible
            if paciente_tiene_cita(paciente, inicio):
                raise PacienteOcupado
            # Con la cuenta apartada, un doble clic o dos pestañas no pasan juntos el límite.
            revisar_limites(paciente, perfil.usuario)
            descuento = codigo_valido(codigo, perfil.usuario, fecha) if codigo else None
            cita = Cita.objects.create(
                paciente=paciente, especialista=perfil.usuario, fecha_hora=inicio,
                codigo=descuento)
            # En la misma transacción: si algo falla, no queda un aviso de una cita que no existe.
            notificaciones.cita_solicitada(cita)
            return cita
    except IntegrityError:
        # Protección 2: la base rechazó una cita doble
        raise HorarioNoDisponible


def cancelar_por_suspension(usuario):
    """Cancela las citas futuras de una cuenta suspendida y avisa a la otra persona.

    Cada cancelación y su aviso van en la misma transacción. Devuelve cuántas canceló.
    """
    ahora = agenda.ahora_local()
    futuras = (Cita.objects
               .filter(Q(paciente=usuario) | Q(especialista=usuario),
                       estado__in=Cita.ESTADOS_QUE_OCUPAN, fecha_hora__gt=ahora)
               .select_related('paciente', 'especialista')
               .order_by('fecha_hora', 'pk'))
    canceladas = 0
    with transaction.atomic():
        for cita in futuras:
            if cita.cancelar(ahora):
                notificaciones.cita_cancelada_por_suspension(cita, usuario)
                canceladas += 1
    return canceladas


def texto_de_cita(cita):
    """'lunes 30 de noviembre a las 9:00' (hora de México)."""
    return texto_de_fecha_hora(cita.fecha_hora)


def texto_de_fecha_hora(fecha_hora):
    """Cualquier fecha y hora -> 'lunes 30 de noviembre a las 9:00' (hora de México)."""
    local = timezone.localtime(fecha_hora)
    dia = date_format(local, 'l j \\d\\e F').lower()
    return f'{dia} a las {formato_hora(local)}'


# Reprogramar (RF-08, CU-10): cambia la fecha de la MISMA cita.
# Si reprograma el paciente queda "solicitada" y aplican sus límites; si reprograma el
# especialista queda "confirmada". La propia cita no tapa horas para sí misma.

class CitaNoReprogramable(Exception):
    """La cita ya pasó o ya no está solicitada ni confirmada."""


class MismoHorario(Exception):
    """La hora nueva es la misma que ya tenía la cita."""


def horarios_para_reprogramar(cita):
    """Horas libres para reprogramar, sin la hora que la cita ya tiene."""
    actual = cita.fecha_hora_local
    dia_actual, hora_actual = actual.date(), actual.time().replace(tzinfo=None)
    calendario = []
    for fecha, horas in agenda.horarios_libres(cita.especialista, sin_contar=cita.pk):
        if fecha == dia_actual:
            horas = [hora for hora in horas if hora != hora_actual]
        if horas:
            calendario.append((fecha, horas))
    return calendario


def revisar_reprogramar(cita, fecha, hora, por):
    """Revisa las reglas sin guardar. Se usa en la confirmación (GET) y dentro de reprogramar()."""
    if not cita.puede_reprogramarse(agenda.ahora_local()):
        raise CitaNoReprogramable
    inicio = agenda.fecha_hora_mexico(fecha, hora)
    if inicio == cita.fecha_hora:
        raise MismoHorario
    if not agenda.es_horario_libre(cita.especialista, fecha, hora, sin_contar=cita.pk):
        raise HorarioNoDisponible
    if paciente_tiene_cita(cita.paciente, inicio, sin_contar=cita.pk):
        raise PacienteOcupado
    if por == Cita.ReprogramadaPor.PACIENTE:
        revisar_limites(cita.paciente, cita.especialista, sin_contar=cita.pk)
    return inicio


def codigo_fuera_de_vigencia(cita, fecha):
    """El código de la cita si la fecha nueva queda fuera de su vigencia; si no, None."""
    codigo = cita.codigo
    if codigo is None or codigo.vigente(fecha):
        return None
    return codigo


def reprogramar(cita, fecha, hora, por):
    """Cambia la fecha y hora de la cita y la devuelve.

    Si la fecha nueva queda fuera de la vigencia del código, se quita y se devuelve en
    `codigo_quitado`. Usa las mismas dos protecciones que agendar().
    """
    nuevo_estado = (Cita.Estado.SOLICITADA if por == Cita.ReprogramadaPor.PACIENTE
                    else Cita.Estado.CONFIRMADA)
    try:
        with transaction.atomic():
            list(Usuario.objects.select_for_update()
                 .filter(pk__in=[cita.paciente_id, cita.especialista_id]).order_by('pk'))
            # Se lee otra vez apartada: si el otro lado la canceló hace un instante, aquí se ve.
            actual = (Cita.objects.select_for_update()
                      .select_related('paciente', 'especialista', 'codigo').get(pk=cita.pk))
            inicio = revisar_reprogramar(actual, fecha, hora, por)
            codigo_quitado = codigo_fuera_de_vigencia(actual, fecha)
            actual.fecha_hora_anterior = actual.fecha_hora
            actual.fecha_hora = inicio
            actual.estado = nuevo_estado
            actual.reprogramada_por = por
            if codigo_quitado:
                actual.codigo = None
            actual.save(update_fields=[
                'fecha_hora_anterior', 'fecha_hora', 'estado', 'reprogramada_por', 'codigo'])
            notificaciones.cita_reprogramada(actual, por)
    except IntegrityError:
        raise HorarioNoDisponible
    actual.codigo_quitado = codigo_quitado
    return actual
