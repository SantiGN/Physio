"""Cálculo de los horarios libres del calendario público (RF-14).

Reglas (Fase 3):
- Cada cita dura una hora.
- Solo se pueden pedir horarios dentro de los próximos 28 días, empezando hoy.
- Las horas de hoy que ya pasaron no aparecen.
Todo se calcula en la zona horaria de México (settings.TIME_ZONE con USE_TZ = True).

Ejemplo: si el especialista atiende los lunes de 9:00 a 13:00, cada lunes
aparecen 9:00, 10:00, 11:00 y 12:00 (la de 12:00 termina a las 13:00).
"""

from datetime import date, datetime, time, timedelta

from django.utils import timezone

from .models import HorarioAtencion

DIAS_CALENDARIO = 28
DURACION_CITA = timedelta(hours=1)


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


def horas_ocupadas(especialista, desde, hasta):
    """Horarios que ya NO están libres: conjunto de (fecha, hora).

    PENDIENTE (siguiente rama, citas): todavía no existe el modelo de citas,
    así que nada está ocupado. Cuando exista, devolver las citas solicitadas o
    confirmadas del especialista entre esas fechas, algo como:

        citas = Cita.objects.filter(
            especialista=especialista, fecha__range=(desde, hasta),
            estado__in=[Cita.Estado.SOLICITADA, Cita.Estado.CONFIRMADA])
        return {(cita.fecha, cita.hora) for cita in citas}

    horarios_libres() ya descuenta lo que regrese esta función.
    """
    return set()


def horarios_libres(especialista, ahora=None):
    """Días de los próximos 28 (empezando hoy) que tienen horas libres.

    Devuelve una lista de (fecha, [horas]) en orden. Los días sin horas libres
    no se incluyen. Solo regresa fechas y horas: ningún dato de pacientes.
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

    ocupadas = horas_ocupadas(especialista, hoy, ultimo_dia)
    calendario = []
    for numero in range(DIAS_CALENDARIO):
        fecha = hoy + timedelta(days=numero)
        horas = []
        for hora in sorted(por_dia_semana.get(fecha.weekday(), [])):
            if (fecha, hora) in ocupadas:
                continue
            # Hoy solo cuentan las horas que todavía no empiezan
            if fecha == hoy and hora <= ahora.time():
                continue
            horas.append(hora)
        if horas:
            calendario.append((fecha, horas))
    return calendario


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


def es_horario_libre(especialista, fecha, hora, ahora=None):
    """True solo si (fecha, hora) es un horario libre real del calendario de hoy."""
    for dia, horas in horarios_libres(especialista, ahora):
        if dia == fecha:
            return hora in horas
    return False
