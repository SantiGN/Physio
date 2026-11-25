"""Cálculo de los horarios libres del calendario público (RF-14).

Reglas (Fase 3):
- Cada cita dura una hora.
- Solo se pueden pedir horarios dentro de los próximos 28 días, empezando hoy.
- Las horas de hoy que ya pasaron no aparecen.
- Las horas con una cita solicitada o confirmada no aparecen (horas_ocupadas).
Todo se calcula en la zona horaria de México (settings.TIME_ZONE con USE_TZ = True).

Ejemplo: si el especialista atiende los lunes de 9:00 a 13:00, cada lunes
aparecen 9:00, 10:00, 11:00 y 12:00 (la de 12:00 termina a las 13:00).
"""

from datetime import date, datetime, time, timedelta

from django.utils import timezone

from .models import DURACION_CITA, Cita, HorarioAtencion

DIAS_CALENDARIO = 28


def ahora_local():
    """Fecha y hora actuales en México. Las pruebas la reemplazan por una hora fija."""
    return timezone.localtime()


def horas_del_rango(hora_inicio, hora_fin):
    """Parte un rango en bloques de una hora: (9:00, 13:00) -> [9:00, 10:00, 11:00, 12:00].

    Si el último pedazo dura menos de una hora, no se usa: (9:30, 12:00) -> [9:30, 10:30].
    """
    horas = []
    # Usamos una fecha cualquiera solo para poder sumar una hora
    inicio = datetime.combine(date.min, hora_inicio)
    fin = datetime.combine(date.min, hora_fin)
    while inicio + DURACION_CITA <= fin:
        horas.append(inicio.time())
        inicio += DURACION_CITA
    return horas


def inicio_del_dia(fecha):
    """date(2026, 11, 30) -> 30 de noviembre de 2026 a las 0:00, hora de México."""
    return timezone.make_aware(datetime.combine(fecha, time.min))


def fecha_hora_mexico(fecha, hora):
    """(date, time) del calendario -> fecha y hora con zona horaria de México."""
    return timezone.make_aware(datetime.combine(fecha, hora))


def horas_ocupadas(especialista, desde, hasta, sin_contar=None):
    """Horarios que ya NO están libres: conjunto de (fecha, hora) en hora de México.

    Son las citas solicitadas o confirmadas del especialista entre esas fechas
    (las rechazadas, canceladas y completadas liberan la hora). Buscamos por rango
    de fecha y hora completas (no con __date) porque así no dependemos de las
    tablas de zonas horarias de MariaDB.
    sin_contar: número de una cita que NO tapa horas. Al reprogramar, la propia
    cita no debe taparse a sí misma.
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
    """True si una cita de una hora en (fecha, hora) choca con alguna ocupada.

    Normalmente la cita ocupada es a la misma hora. Pero si el especialista
    cambió su horario (por ejemplo, de 9:00 a 9:30), una cita de 9:00 a 10:00
    también tapa la hora 9:30.
    """
    if (fecha, hora) in ocupadas:
        return True
    inicio = datetime.combine(fecha, hora)
    return any(abs(inicio - datetime.combine(dia, otra)) < DURACION_CITA
               for dia, otra in ocupadas if dia == fecha)


LIBRE = 'libre'
RESERVADO = 'reservado'


def calendario_completo(especialista, ahora=None, sin_contar=None):
    """Los próximos 28 días (empezando hoy) con TODOS sus horarios y su estado.

    Devuelve una lista de (fecha, atiende, [(hora, estado), ...]), un renglón por día:
    - atiende: False si ese día de la semana el especialista no tiene horario
      (el calendario lo muestra como "No atiende").
    - estado: LIBRE o RESERVADO (otra cita solicitada o confirmada ocupa esa hora).
      Del estado "Elegido" se encarga el navegador, no el servidor.
    Hoy no se incluyen las horas que ya empezaron.
    Si el especialista no tiene ningún horario, regresa una lista vacía.
    Solo regresa fechas, horas y la palabra libre/reservado: ningún dato de pacientes.
    sin_contar: número de una cita que no tapa horas (ver horas_ocupadas). Al
    reprogramar, la propia cita no debe aparecer como "Reservado".
    """
    ahora = ahora or ahora_local()
    hoy = ahora.date()
    ultimo_dia = hoy + timedelta(days=DIAS_CALENDARIO - 1)

    # Una sola consulta: las horas de cada día de la semana (0 = lunes)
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
            # Hoy solo cuentan las horas que todavía no empiezan
            if fecha == hoy and hora <= ahora.time():
                continue
            estado = RESERVADO if se_encima(fecha, hora, ocupadas) else LIBRE
            horas.append((hora, estado))
        calendario.append((fecha, fecha.weekday() in por_dia_semana, horas))
    return calendario


def horarios_libres(especialista, ahora=None, sin_contar=None):
    """Días de los próximos 28 (empezando hoy) que tienen horas libres.

    Devuelve una lista de (fecha, [horas]) en orden. Los días sin horas libres
    no se incluyen. Solo regresa fechas y horas: ningún dato de pacientes.
    sin_contar: número de una cita que no tapa horas (ver horas_ocupadas).
    """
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
