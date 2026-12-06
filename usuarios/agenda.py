"""Horarios libres del calendario público (RF-14).

Cada cita dura una hora; solo se ofrecen los próximos 28 días, sin horas pasadas
ni horas con una cita solicitada o confirmada. Todo en hora de México.
"""

from datetime import date, datetime, time, timedelta

from django.utils import timezone

from .models import DURACION_CITA, Cita, HorarioAtencion

DIAS_CALENDARIO = 28


def ahora_local():
    """Hora actual en México. Las pruebas la reemplazan por una hora fija."""
    return timezone.localtime()


def horas_del_rango(hora_inicio, hora_fin):
    """(9:00, 13:00) -> [9:00, 10:00, 11:00, 12:00]. Un pedazo menor a una hora no se usa."""
    horas = []
    inicio = datetime.combine(date.min, hora_inicio)
    fin = datetime.combine(date.min, hora_fin)
    while inicio + DURACION_CITA <= fin:
        horas.append(inicio.time())
        inicio += DURACION_CITA
    return horas


def inicio_del_dia(fecha):
    """date -> medianoche en hora de México."""
    return timezone.make_aware(datetime.combine(fecha, time.min))


def fecha_hora_mexico(fecha, hora):
    """(date, time) -> fecha y hora con zona de México."""
    return timezone.make_aware(datetime.combine(fecha, hora))


def horas_ocupadas(especialista, desde, hasta, sin_contar=None):
    """Conjunto de (fecha, hora) ocupados por citas solicitadas o confirmadas.

    Se busca por rango completo y no con __date para no depender de las tablas de zonas
    horarias de MariaDB. sin_contar: al reprogramar, la propia cita no se tapa a sí misma.
    """
    citas = Cita.objects.filter(
        especialista=especialista,
        estado__in=Cita.ESTADOS_QUE_OCUPAN,
        fecha_hora__gte=inicio_del_dia(desde),
        fecha_hora__lt=inicio_del_dia(hasta + timedelta(days=1)),
    )
    if sin_contar is not None:
        citas = citas.exclude(pk=sin_contar)
    fechas = citas.values_list('fecha_hora', flat=True)
    ocupadas = set()
    for fecha_hora in fechas:
        local = timezone.localtime(fecha_hora)
        ocupadas.add((local.date(), local.time().replace(tzinfo=None)))
    return ocupadas


def se_encima(fecha, hora, ocupadas):
    """True si una cita en (fecha, hora) se encima con alguna ocupada.

    Si el especialista cambió su horario (de 9:00 a 9:30), la cita de 9:00 también tapa la de 9:30.
    """
    if (fecha, hora) in ocupadas:
        return True
    inicio = datetime.combine(fecha, hora)
    return any(abs(inicio - datetime.combine(dia, otra)) < DURACION_CITA
               for dia, otra in ocupadas if dia == fecha)


LIBRE = 'libre'
RESERVADO = 'reservado'


def calendario_completo(especialista, ahora=None, sin_contar=None):
    """Próximos 28 días con todos sus horarios: [(fecha, atiende, [(hora, estado)])].

    El estado "Elegido" lo maneja el navegador. No devuelve datos de pacientes.
    """
    ahora = ahora or ahora_local()
    hoy = ahora.date()
    ultimo_dia = hoy + timedelta(days=DIAS_CALENDARIO - 1)

    por_dia_semana = {}
    for rango in HorarioAtencion.objects.filter(especialista=especialista):
        por_dia_semana.setdefault(rango.dia_semana, []).extend(
            horas_del_rango(rango.hora_inicio, rango.hora_fin))
    if not por_dia_semana:
        return []

    ocupadas = horas_ocupadas(especialista, hoy, ultimo_dia, sin_contar)
    calendario = []
    for numero in range(DIAS_CALENDARIO):
        fecha = hoy + timedelta(days=numero)
        horas = []
        for hora in sorted(por_dia_semana.get(fecha.weekday(), [])):
            if fecha == hoy and hora <= ahora.time():
                continue
            estado = RESERVADO if se_encima(fecha, hora, ocupadas) else LIBRE
            horas.append((hora, estado))
        calendario.append((fecha, fecha.weekday() in por_dia_semana, horas))
    return calendario


def horarios_libres(especialista, ahora=None, sin_contar=None):
    """Días de los próximos 28 con horas libres: [(fecha, [horas])]. Sin datos de pacientes."""
    libres = []
    for fecha, _atiende, horas in calendario_completo(especialista, ahora, sin_contar):
        horas_libres = [hora for hora, estado in horas if estado == LIBRE]
        if horas_libres:
            libres.append((fecha, horas_libres))
    return libres


def leer_fecha(texto):
    """'2026-11-24' -> date, o None si no tiene exactamente ese formato."""
    if not (isinstance(texto, str) and len(texto) == 10 and texto.isascii()):
        return None
    try:
        return date.fromisoformat(texto)
    except ValueError:
        return None


def leer_hora(texto):
    """'09:00' -> time, o None si no tiene exactamente el formato HH:MM."""
    if not (isinstance(texto, str) and len(texto) == 5 and texto.isascii()):
        return None
    try:
        return time.fromisoformat(texto)
    except ValueError:
        return None


def es_horario_libre(especialista, fecha, hora, ahora=None, sin_contar=None):
    """True solo si (fecha, hora) es un horario libre real del calendario de hoy."""
    for dia, horas in horarios_libres(especialista, ahora, sin_contar):
        if dia == fecha:
            return hora in horas
    return False
