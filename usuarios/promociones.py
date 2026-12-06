"""Códigos de descuento (RF-19, RF-20).

- Marketing crea el código para un especialista verificado y solo ve sus códigos y
cuántas veces se usaron.
- Un paciente lo usa solo si es de ese especialista, está aceptado, su vigencia ya
empezó y la cita cabe en ella. citas.agendar lo vuelve a revisar en la transacción.
- Si una cita se reprograma fuera de la vigencia, el código se quita.
- Negociación: propuesto <-> contrapropuesta hasta aceptado o rechazado (finales). Cada
paso queda en PropuestaCodigo.
- Límite de intentos fallidos por cuenta y un aviso siempre igual, para que nadie
adivine códigos ni sepa si existen para otro especialista.
"""
import re

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.formats import date_format

from .models import (
    CAMPOS_NEGOCIABLES, Cita, CodigoDescuento, PerfilEspecialista, PropuestaCodigo, Usuario,
)

MAX_INTENTOS_FALLIDOS = 5
SEGUNDOS_BLOQUEO = 3600
AVISO_NO_VALIDO = ('Ese código no es válido para esta cita. Revisa que esté bien escrito, '
                   'que sea de este especialista y que la fecha de la cita esté dentro de '
                   'su vigencia.')
AVISO_DEMASIADOS_INTENTOS = ('Escribiste muchos códigos no válidos. Intenta de nuevo en una '
                             'hora o confirma tu cita sin código.')

# Letras sin acentos, números y guiones (VERANO-2026)
FORMATO_CODIGO = re.compile(r'^[A-Z0-9-]+$')


ESTADOS_QUE_CUENTAN_USO = (Cita.Estado.SOLICITADA, Cita.Estado.CONFIRMADA,
                           Cita.Estado.COMPLETADA)


def contar_usos():
    """Para .annotate(usos=contar_usos()). Solo un número, sin datos de citas ni pacientes."""
    return Count('citas', filter=Q(citas__estado__in=ESTADOS_QUE_CUENTAN_USO))


class CodigoNoValido(Exception):
    """El código no cumple alguna de las 4 reglas. El mensaje es el aviso que se muestra."""


class DemasiadosIntentos(CodigoNoValido):
    """La cuenta ya escribió MAX_INTENTOS_FALLIDOS códigos no válidos en la última hora."""


def normalizar_codigo(texto):
    """' verano 2026 ' -> 'VERANO2026': sin espacios y en mayúsculas."""
    return ''.join((texto or '').split()).upper()


def especialistas_para_codigos():
    """Especialistas verificados con la cuenta activa."""
    return Usuario.objects.filter(
        rol=Usuario.Rol.DOCTOR, is_active=True,
        perfil_especialista__estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO,
    ).select_related('perfil_especialista').order_by('first_name', 'last_name', 'pk')


def codigo_valido(texto, especialista, fecha_cita):
    """El CodigoDescuento si `texto` vale para esa cita; si no, CodigoNoValido. No cuenta intentos."""
    texto = normalizar_codigo(texto)
    if not (CodigoDescuento.LARGO_MIN <= len(texto) <= CodigoDescuento.LARGO_MAX
            and FORMATO_CODIGO.match(texto)) or fecha_cita is None:
        raise CodigoNoValido(AVISO_NO_VALIDO)
    hoy = timezone.localdate()
    codigo = CodigoDescuento.objects.filter(
        codigo=texto,
        especialista=especialista,                  # regla 1
        estado=CodigoDescuento.Estado.ACEPTADO,     # regla 2
        vigencia_inicio__lte=hoy,                   # regla 3
        vigencia_fin__gte=fecha_cita,               # la cita nunca es antes de hoy
    ).first()
    if codigo is None or codigo.vigencia_inicio > fecha_cita:
        raise CodigoNoValido(AVISO_NO_VALIDO)
    return codigo


def clave_intentos(usuario):
    return f'codigo-descuento:{usuario.pk}'


def intentos_agotados(usuario):
    return cache.get(clave_intentos(usuario), 0) >= MAX_INTENTOS_FALLIDOS


def sumar_intento_fallido(usuario):
    clave = clave_intentos(usuario)
    cache.add(clave, 0, timeout=SEGUNDOS_BLOQUEO)
    cache.incr(clave)


PESTANAS = [
    ('propuestos', 'Propuestos'),
    ('contrapropuestas', 'Contrapropuestas'),
    ('aceptados', 'Aceptados'),
    ('rechazados', 'Rechazados'),
    ('vencidos', 'Vencidos'),
]
PESTANA_INICIAL = 'propuestos'


def filtro_pestana(nombre, hoy):
    """Q de la pestaña. Cada código cae exactamente en una."""
    Estado = CodigoDescuento.Estado
    if nombre == 'rechazados':
        return Q(estado=Estado.RECHAZADO)
    if nombre == 'vencidos':
        return ~Q(estado=Estado.RECHAZADO) & Q(vigencia_fin__lt=hoy)
    estado = {'propuestos': Estado.PROPUESTO, 'contrapropuestas': Estado.CONTRAPROPUESTA,
              'aceptados': Estado.ACEPTADO}[nombre]
    return Q(estado=estado, vigencia_fin__gte=hoy)


def elegir_pestana(valor):
    """Un valor desconocido de ?pestana= da la inicial."""
    return valor if valor in dict(PESTANAS) else PESTANA_INICIAL


# Los enlaces llevan este ancla para que la página no regrese hasta arriba (sin JavaScript).
ANCLA_CODIGOS = 'codigos'


def pestanas_con_conteo(codigos, actual, url, hoy):
    """Datos para dibujar las pestañas; los cinco conteos salen en una consulta."""
    conteos = codigos.aggregate(**{nombre: Count('pk', filter=filtro_pestana(nombre, hoy))
                                   for nombre, _ in PESTANAS})
    return [{'nombre': nombre, 'texto': texto, 'cuenta': conteos[nombre],
             'url': f'{url}?pestana={nombre}#{ANCLA_CODIGOS}', 'actual': nombre == actual}
            for nombre, texto in PESTANAS]


# Negociación

class NoSePuedeNegociar(Exception):
    """El código ya no está en el estado que hace falta (o venció). El mensaje es el aviso."""


AVISO_NO_NEGOCIABLE = ('Este código ya no se puede negociar: ya se aceptó, se rechazó, '
                       'está esperando la respuesta de la otra parte o su vigencia terminó.')
NOMBRES_CAMPOS = {'beneficio': 'Beneficio', 'dirigido_a': 'Dirigido a',
                  'vigencia_inicio': 'Vigente desde', 'vigencia_fin': 'Vigente hasta'}


def texto_de_termino(campo, valor):
    if campo in ('vigencia_inicio', 'vigencia_fin'):
        return date_format(valor, 'j \\d\\e F \\d\\e Y').lower()
    return valor or '(sin especificar)'


def describir_cambios(antes, ahora):
    """'Beneficio: antes "10%", ahora "15%"' (un renglón por campo que cambió)."""
    return '\n'.join(
        f'{NOMBRES_CAMPOS[campo]}: antes "{texto_de_termino(campo, antes[campo])}", '
        f'ahora "{texto_de_termino(campo, ahora[campo])}"'
        for campo in CAMPOS_NEGOCIABLES if antes[campo] != ahora[campo])


def _cambiar_terminos(actual, terminos, estado, tipo, autor, nota):
    """Pone los términos nuevos y el estado, y anota el paso. Fila ya apartada."""
    cambios = describir_cambios(actual.terminos(), terminos)
    for campo in CAMPOS_NEGOCIABLES:
        setattr(actual, campo, terminos[campo])
    actual.estado = estado
    actual.save(update_fields=[*CAMPOS_NEGOCIABLES, 'estado'])
    PropuestaCodigo.anotar(actual, tipo, autor, cambios=cambios, nota=nota)
    return actual


def contraproponer(codigo, especialista, terminos, nota, hoy):
    """"Proponer cambios" del especialista. Lanza NoSePuedeNegociar.

    select_for_update: si Marketing u otra pestaña cambian el código a la vez, se revisa de nuevo.
    """
    with transaction.atomic():
        actual = CodigoDescuento.objects.select_for_update().get(
            pk=codigo.pk, especialista=especialista)
        if not actual.puede_responderse(hoy):
            raise NoSePuedeNegociar(AVISO_NO_NEGOCIABLE)
        return _cambiar_terminos(actual, terminos, CodigoDescuento.Estado.CONTRAPROPUESTA,
                                 PropuestaCodigo.Tipo.CONTRAPROPUESTA, especialista, nota)


def nueva_propuesta(codigo, marketing, terminos, nota, hoy):
    """"Enviar otra propuesta" de Marketing: vuelve a "propuesto"."""
    with transaction.atomic():
        actual = CodigoDescuento.objects.select_for_update().get(
            pk=codigo.pk, creado_por=marketing)
        if not actual.marketing_puede_responder(hoy):
            raise NoSePuedeNegociar(AVISO_NO_NEGOCIABLE)
        return _cambiar_terminos(actual, terminos, CodigoDescuento.Estado.PROPUESTO,
                                 PropuestaCodigo.Tipo.NUEVA_PROPUESTA, marketing, nota)


def responder_contrapropuesta(codigo, marketing, aceptar, hoy):
    """Marketing acepta (con los cambios del especialista) o rechaza."""
    with transaction.atomic():
        actual = CodigoDescuento.objects.select_for_update().get(
            pk=codigo.pk, creado_por=marketing)
        if not actual.marketing_puede_responder(hoy):
            raise NoSePuedeNegociar(AVISO_NO_NEGOCIABLE)
        actual.cerrar(aceptar, marketing)
    return actual


def revisar_codigo(usuario, texto, especialista, fecha_cita):
    """Revisa el código del paciente y cuenta el intento si falla.

    Lanza DemasiadosIntentos o CodigoNoValido.
    """
    if intentos_agotados(usuario):
        raise DemasiadosIntentos(AVISO_DEMASIADOS_INTENTOS)
    try:
        return codigo_valido(texto, especialista, fecha_cita)
    except CodigoNoValido:
        sumar_intento_fallido(usuario)
        raise
