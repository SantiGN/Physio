"""Agendar una cita (RF-08, CU-09) revisando todas las reglas en el servidor.

Reglas:
- La hora debe ser un horario libre real del calendario del especialista: dentro
  de los próximos 28 días, que no haya pasado y sin otra cita solicitada o
  confirmada (lo revisa agenda.es_horario_libre).
- El paciente no puede tener dos citas a la misma hora, aunque sean con
  especialistas distintos.
- Dos pacientes que confirman al mismo tiempo: solo uno se queda con la hora.
- Límites por paciente: 1 cita futura con el mismo especialista y 3 solicitudes
  pendientes en total (revisar_limites).
- Código de descuento opcional: solo se guarda si vale para esa cita (reglas en
  usuarios/promociones.py).

Cómo evitamos las citas dobles (dos protecciones):
1. Una transacción que "aparta" (select_for_update) las cuentas del especialista
   y del paciente. Si llegan dos solicitudes a la vez, la segunda ESPERA a que
   termine la primera y, al revisar, ya ve la hora ocupada.
2. Las restricciones únicas de la tabla Cita (ver models.Cita.Meta). Si algo se
   escapara del paso 1, la base de datos se niega a guardar la segunda cita
   (IntegrityError) y respondemos igual: "ese horario ya no está disponible".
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


# Límites por paciente (evitan que una sola persona aparte muchas horas):
# - Una cita futura (solicitada o confirmada) con el mismo especialista.
# - Tres solicitudes pendientes (futuras y sin respuesta) en total.
MAX_CITAS_CON_ESPECIALISTA = 1
MAX_SOLICITUDES_PENDIENTES = 3
AVISO_CITA_CON_ESPECIALISTA = 'Ya tienes una cita con este especialista.'
AVISO_SOLICITUDES_PENDIENTES = (
    f'Tienes {MAX_SOLICITUDES_PENDIENTES} solicitudes pendientes; espera a que te '
    'respondan o cancela alguna.')


def revisar_limites(paciente, especialista, sin_contar=None):
    """Lanza LimiteDeCitas si el paciente ya no puede pedir otra cita a este especialista.

    Solo cuentan las citas FUTURAS: una cita que ya pasó no aparta ninguna hora.
    Las rechazadas y canceladas no cuentan.
    sin_contar: número de una cita que no se cuenta (al reprogramar, la propia cita).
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
    """True si el paciente tiene una cita que ocupa la hora y se encima con `inicio`.

    Como cada cita dura una hora, chocan si empiezan a menos de una hora de distancia
    (9:00 choca con 9:00 y con 9:30, pero no con 10:00).
    sin_contar: número de una cita que no cuenta (al reprogramar, la propia cita).
    """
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

    codigo: texto del código de descuento que escribió el paciente ('' = sin código).
    Se revisa otra vez aquí, dentro de la transacción (promociones.codigo_valido),
    aunque la vista ya lo haya revisado.
    Lanza HorarioNoDisponible, PacienteOcupado, LimiteDeCitas o
    promociones.CodigoNoValido si no se puede (y no guarda nada).
    """
    inicio = agenda.fecha_hora_mexico(fecha, hora)
    try:
        with transaction.atomic():
            # Aparta las dos cuentas, siempre en el mismo orden (id menor primero):
            # así dos solicitudes nunca se quedan esperándose una a la otra.
            list(Usuario.objects.select_for_update()
                 .filter(pk__in=[paciente.pk, perfil.usuario_id]).order_by('pk'))
            if not agenda.es_horario_libre(perfil.usuario, fecha, hora):
                raise HorarioNoDisponible
            if paciente_tiene_cita(paciente, inicio):
                raise PacienteOcupado
            # Con la cuenta del paciente apartada, dos envíos al mismo tiempo
            # (doble clic, dos pestañas) no pueden pasarse del límite juntos.
            revisar_limites(paciente, perfil.usuario)
            descuento = codigo_valido(codigo, perfil.usuario, fecha) if codigo else None
            cita = Cita.objects.create(
                paciente=paciente, especialista=perfil.usuario, fecha_hora=inicio,
                codigo=descuento)
            # Aviso al especialista, en la misma transacción: si algo falla, no queda
            # un aviso de una cita que no existe
            notificaciones.cita_solicitada(cita)
            return cita
    except IntegrityError:
        # La base de datos rechazó una cita doble (protección 2)
        raise HorarioNoDisponible


def cancelar_por_suspension(usuario):
    """Cancela las citas FUTURAS (solicitadas o confirmadas) de una cuenta suspendida,
    del paciente o del especialista, y avisa a la otra persona de cada una.

    La llama el panel interno al desactivar una cuenta (UsuarioAdmin.save_model).
    Cada cita se cancela con Cita.cancelar (revisa otra vez el estado con la fila
    apartada) y su aviso se crea en la misma transacción: o pasan los dos o ninguno.
    Las completadas, rechazadas o canceladas y las que ya pasaron no se tocan.
    Devuelve cuántas citas canceló.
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
    """'lunes 30 de noviembre a las 9:00' (hora de México), para los mensajes."""
    return texto_de_fecha_hora(cita.fecha_hora)


def texto_de_fecha_hora(fecha_hora):
    """Cualquier fecha y hora -> 'lunes 30 de noviembre a las 9:00' (hora de México)."""
    local = timezone.localtime(fecha_hora)
    dia = date_format(local, 'l j \\d\\e F').lower()
    return f'{dia} a las {formato_hora(local)}'


# ===== Reprogramar una cita (RF-08, CU-10) =====
#
# Reprogramar NO crea otra cita: cambia fecha_hora de la MISMA cita.
# - Paciente:     queda "solicitada" (el especialista debe confirmarla otra vez) y
#                 aplican sus límites, sin contar la propia cita.
# - Especialista: queda "confirmada" (él mismo eligió la hora). Los límites del
#                 paciente no aplican, pero el paciente no puede quedar con dos
#                 citas a la misma hora.
# En los dos casos la hora nueva debe ser un horario libre real del calendario
# (28 días, que no haya pasado y sin otra cita). La propia cita no tapa horas
# para sí misma: si el horario cambió de 9:00 a 9:30, puede pasar de 9:00 a 9:30.

class CitaNoReprogramable(Exception):
    """La cita ya pasó o ya no está solicitada ni confirmada."""


class MismoHorario(Exception):
    """La hora nueva es la misma que ya tenía la cita."""


def horarios_para_reprogramar(cita):
    """Calendario para elegir la hora nueva: [(fecha, [horas]), ...].

    Son las horas libres del especialista (su propia cita no tapa ninguna) sin la
    hora que la cita ya tiene. Los días que se quedan sin horas no se incluyen.
    """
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
    """Revisa todas las reglas sin guardar nada. Lanza la excepción que toque.

    Se usa para mostrar la confirmación (GET) y otra vez dentro de la
    transacción de reprogramar() (POST).
    """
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
    """El código de la cita si la fecha nueva queda fuera de su vigencia; si no, None.

    Lo usa la pantalla de confirmar el cambio (para avisar antes) y reprogramar()
    (para quitarlo). El primer y el último día de la vigencia cuentan.
    """
    codigo = cita.codigo
    if codigo is None or codigo.vigente(fecha):
        return None
    return codigo


def reprogramar(cita, fecha, hora, por):
    """Cambia la fecha y hora de la cita y la devuelve actualizada.

    por: Cita.ReprogramadaPor.PACIENTE o .ESPECIALISTA.
    Código de descuento: si la fecha nueva queda fuera de su vigencia, se quita de
    la cita. La cita devuelta trae `codigo_quitado` (el código que se quitó, o None)
    para que la vista lo avise.
    Lanza CitaNoReprogramable, MismoHorario, HorarioNoDisponible, PacienteOcupado
    o LimiteDeCitas si no se puede (y no guarda nada).
    Usa las mismas dos protecciones que agendar(): cuentas apartadas dentro de
    una transacción y las restricciones únicas de la tabla.
    """
    nuevo_estado = (Cita.Estado.SOLICITADA if por == Cita.ReprogramadaPor.PACIENTE
                    else Cita.Estado.CONFIRMADA)
    try:
        with transaction.atomic():
            list(Usuario.objects.select_for_update()
                 .filter(pk__in=[cita.paciente_id, cita.especialista_id]).order_by('pk'))
            # Leemos la cita otra vez, apartada: si el otro lado la canceló o la
            # cambió hace un instante, aquí ya vemos el cambio.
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
            notificaciones.cita_reprogramada(actual, por)  # aviso a la otra parte
    except IntegrityError:
        raise HorarioNoDisponible
    actual.codigo_quitado = codigo_quitado
    return actual
