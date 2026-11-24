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

Cómo evitamos las citas dobles (dos protecciones):
1. Una transacción que "aparta" (select_for_update) las cuentas del especialista
   y del paciente. Si llegan dos solicitudes a la vez, la segunda ESPERA a que
   termine la primera y, al revisar, ya ve la hora ocupada.
2. Las restricciones únicas de la tabla Cita (ver models.Cita.Meta). Si algo se
   escapara del paso 1, la base de datos se niega a guardar la segunda cita
   (IntegrityError) y respondemos igual: "ese horario ya no está disponible".
"""

from django.db import IntegrityError, transaction
from django.utils.formats import date_format

from . import agenda
from .models import Cita, Usuario, formato_hora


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


def revisar_limites(paciente, especialista):
    """Lanza LimiteDeCitas si el paciente ya no puede pedir otra cita a este especialista.

    Solo cuentan las citas FUTURAS: una cita que ya pasó no aparta ninguna hora.
    Las rechazadas y canceladas no cuentan.
    """
    futuras = Cita.objects.filter(paciente=paciente, fecha_hora__gt=agenda.ahora_local())
    con_especialista = futuras.filter(
        especialista=especialista, estado__in=Cita.ESTADOS_QUE_OCUPAN).count()
    if con_especialista >= MAX_CITAS_CON_ESPECIALISTA:
        raise LimiteDeCitas(AVISO_CITA_CON_ESPECIALISTA)
    pendientes = futuras.filter(estado=Cita.Estado.SOLICITADA).count()
    if pendientes >= MAX_SOLICITUDES_PENDIENTES:
        raise LimiteDeCitas(AVISO_SOLICITUDES_PENDIENTES)


def paciente_tiene_cita(paciente, inicio):
    """True si el paciente tiene una cita que ocupa la hora y se encima con `inicio`.

    Como cada cita dura una hora, chocan si empiezan a menos de una hora de distancia
    (9:00 choca con 9:00 y con 9:30, pero no con 10:00).
    """
    return Cita.objects.filter(
        paciente=paciente,
        estado__in=Cita.ESTADOS_QUE_OCUPAN,
        fecha_hora__gt=inicio - agenda.DURACION_CITA,
        fecha_hora__lt=inicio + agenda.DURACION_CITA,
    ).exists()


def agendar(paciente, perfil, fecha, hora):
    """Guarda la cita como "solicitada" y la devuelve.

    Lanza HorarioNoDisponible, PacienteOcupado o LimiteDeCitas si no se puede
    (y no guarda nada).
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
            return Cita.objects.create(
                paciente=paciente, especialista=perfil.usuario, fecha_hora=inicio)
    except IntegrityError:
        # La base de datos rechazó una cita doble (protección 2)
        raise HorarioNoDisponible


def texto_de_cita(cita):
    """'lunes 30 de noviembre a las 9:00' (hora de México), para los mensajes."""
    local = cita.fecha_hora_local
    dia = date_format(local, 'l j \\d\\e F').lower()
    return f'{dia} a las {formato_hora(local)}'
