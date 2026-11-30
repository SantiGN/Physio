"""Crea pacientes y especialistas de ejemplo para desarrollo.

Uso:
    python manage.py datos_ejemplo           crea o actualiza los datos
    python manage.py datos_ejemplo --borrar  borra solo las cuentas de ejemplo

Solo funciona con DEBUG=True: crea cuentas con una contraseña conocida.

Crea 50 especialistas y 6 pacientes. Todos los datos están ESCRITOS AQUÍ (nada
al azar), así cualquier persona del equipo obtiene exactamente lo mismo.
Excepción: las fechas de las citas se calculan desde hoy (las de ejemplo_ana:
4 futuras y 2 de ayer o antier; las que respaldan las reseñas: hace 9 a 33 días).
También crea reseñas (dos ocultas por moderación y una sin nombre) y comentarios
para varios especialistas verificados, y 3 conversaciones de chat de ejemplo_ana
(con Laura, Carlos y Sofía; las fechas de los mensajes se calculan desde ahora).
Además crea la cuenta ejemplo_soporte (rol Soporte, para atender reportes) y la cuenta
ejemplo_marketing (rol Marketing) con 5 códigos de descuento
(propuesto, contrapropuesta, aceptado, rechazado y vencido, con su historial de
negociación; su vigencia se calcula desde hoy).
Por último crea notificaciones de ejemplo para ejemplo_ana (cita confirmada,
cita completada por calificar, mensaje de Laura y una cita rechazada ya leída) y
ejemplo_laura (solicitud de Ana, código propuesto y verificación ya leída).
Al correrlo otra vez no duplica nada: actualiza las cuentas que ya existen.
"""

import unicodedata
from collections import Counter
from datetime import date, time, timedelta

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from usuarios import notificaciones
from usuarios.agenda import fecha_hora_mexico, horarios_libres
from usuarios.citas import paciente_tiene_cita
from usuarios.promociones import contraproponer
from usuarios.especialidades import ESPECIALIDADES
from usuarios.models import (
    Cita, CodigoDescuento, ComentarioResena, PropuestaCodigo, Conversacion, HorarioAtencion, Mensaje, MotivoOcultar,
    Notificacion, PerfilEspecialista, Resena, Usuario,
)

CONTRASENA_EJEMPLO = 'Physio-Ejemplo-2026'
PREFIJO = 'ejemplo_'  # así se distinguen de las cuentas reales

VERIFICADO = PerfilEspecialista.Verificacion.VERIFICADO
PENDIENTE = PerfilEspecialista.Verificacion.PENDIENTE
RECHAZADO = PerfilEspecialista.Verificacion.RECHAZADO

# Motivos para ocultar (moderación) que usan las reseñas de ejemplo
OFENSIVO = MotivoOcultar.OFENSIVO
SPAM = MotivoOcultar.SPAM_FALSA
DATOS_PERSONALES = MotivoOcultar.DATOS_PERSONALES

# ===== Los 5 especialistas originales (no cambiar: el equipo ya los usa) =====

# usuario, nombre, apellidos, especialidad, ciudad, estado, dirección, teléfono, verificación
ESPECIALISTAS = [
    ('ejemplo_laura', 'Laura', 'Méndez Ruiz', 'Fisioterapia deportiva',
     'Ciudad de México', 'Ciudad de México', 'Av. Insurgentes Sur 1234, Del Valle',
     '55 1234 5678', VERIFICADO),
    ('ejemplo_carlos', 'Carlos', 'Hernández Soto', 'Fisioterapia neurológica',
     'Ciudad de México', 'Ciudad de México', 'Calz. de Tlalpan 456, Coyoacán',
     '55 2345 6789', VERIFICADO),
    ('ejemplo_sofia', 'Sofía', 'Ramírez Ortega', 'Fisioterapia geriátrica',
     'Guadalajara', 'Jalisco', 'Av. Vallarta 789, Arcos Vallarta',
     '33 3456 7890', VERIFICADO),
    ('ejemplo_diego', 'Diego', 'Torres Vega', 'Fisioterapia pediátrica',
     'Monterrey', 'Nuevo León', 'Av. Constitución 321, Centro',
     '81 4567 8901', VERIFICADO),
    ('ejemplo_marta', 'Marta', 'Jiménez Cruz', 'Fisioterapia cardiorrespiratoria',
     'Ciudad de México', 'Ciudad de México', 'Av. Universidad 654, Narvarte',
     '55 5678 9012', PENDIENTE),
]

# Municipio (alcaldía en la CDMX) de cada original, según la colonia de su dirección
MUNICIPIOS_ORIGINALES = {
    'ejemplo_laura': 'Benito Juárez',   # Del Valle
    'ejemplo_carlos': 'Coyoacán',
    'ejemplo_sofia': 'Guadalajara',     # Arcos Vallarta
    'ejemplo_diego': 'Monterrey',       # Centro
    'ejemplo_marta': 'Benito Juárez',   # Narvarte
}

# Datos del perfil público (RF-06), por usuario. Todo inventado.
DETALLES_PERFIL = {
    'ejemplo_laura': {
        'precio_min': 600, 'precio_max': 900,
        'fecha_nacimiento': date(1988, 4, 12),
        'credenciales': 'Licenciada en Fisioterapia (UNAM). '
                        'Certificación en vendaje neuromuscular.',
        'trayectoria': '10 años atendiendo a corredores y futbolistas amateur. '
                       'Fisioterapeuta de un club deportivo en Coyoacán.',
    },
    'ejemplo_carlos': {
        'precio_min': 700, 'precio_max': 1100,
        'fecha_nacimiento': date(1982, 9, 3),
        'credenciales': 'Licenciado en Terapia Física. '
                        'Maestría en Neurorrehabilitación.',
        'trayectoria': '15 años en rehabilitación tras infarto cerebral y lesión medular. '
                       'Trabajó en un hospital público de la CDMX.',
    },
    'ejemplo_sofia': {
        'precio_min': 500, 'precio_max': 800,
        'fecha_nacimiento': date(1991, 1, 27),
        'credenciales': 'Licenciada en Fisioterapia (UdeG). '
                        'Diplomado en Gerontología.',
        'trayectoria': '8 años trabajando con adultos mayores: equilibrio, '
                       'prevención de caídas y artrosis. Atiende también a domicilio.',
    },
    'ejemplo_diego': {
        'precio_min': 550, 'precio_max': 850,
        'fecha_nacimiento': date(1993, 6, 18),
        'credenciales': 'Licenciado en Terapia Física (UANL). '
                        'Certificación en estimulación temprana.',
        'trayectoria': '6 años con niñas y niños con retraso motor y parálisis cerebral.',
    },
    'ejemplo_marta': {
        'precio_min': 650, 'precio_max': 950,
        'fecha_nacimiento': date(1986, 11, 5),
        'credenciales': 'Licenciada en Fisioterapia. '
                        'Especialidad en Fisioterapia Cardiorrespiratoria.',
        'trayectoria': '12 años en rehabilitación pulmonar, asma y recuperación post-COVID.',
    },
}

# ===== 45 especialistas más =====

# Ciudad -> (estado, lada, [(municipio, colonia), ...]).
# Las direcciones se arman con estas piezas. Cada colonia está en ese municipio
# de verdad (alcaldías de la CDMX, municipios de las zonas metropolitanas).
# Varias ciudades tienen más de un municipio para probar los filtros en cascada;
# en otras el municipio se llama igual que la ciudad (se muestra una sola vez).
CIUDADES = {
    'Ciudad de México': ('Ciudad de México', '55', [
        ('Cuauhtémoc', 'Roma Norte'), ('Cuauhtémoc', 'Condesa'),
        ('Miguel Hidalgo', 'Polanco'), ('Coyoacán', 'Del Carmen')]),
    'Guadalajara': ('Jalisco', '33', [
        ('Guadalajara', 'Providencia'), ('Zapopan', 'Ciudad del Sol'),
        ('San Pedro Tlaquepaque', 'Centro')]),
    'Monterrey': ('Nuevo León', '81', [
        ('Monterrey', 'Obispado'), ('San Pedro Garza García', 'Del Valle'),
        ('San Nicolás de los Garza', 'Anáhuac')]),
    'Puebla': ('Puebla', '222', [
        ('Puebla', 'La Paz'), ('San Andrés Cholula', 'Lomas de Angelópolis'),
        ('Puebla', 'El Carmen')]),
    'Querétaro': ('Querétaro', '442', [
        ('Querétaro', 'Centro Sur'), ('Querétaro', 'Jurica'), ('Corregidora', 'El Pueblito')]),
    'Mérida': ('Yucatán', '999', [
        ('Mérida', 'García Ginerés'), ('Mérida', 'Itzimná'), ('Mérida', 'Montejo')]),
    'León': ('Guanajuato', '477', [
        ('León', 'Jardines del Moral'), ('León', 'Del Valle'), ('León', 'Andrade')]),
    'Tijuana': ('Baja California', '664', [
        ('Tijuana', 'Zona Río'), ('Tijuana', 'Chapultepec'), ('Tijuana', 'Otay')]),
    'Toluca': ('Estado de México', '722', [
        ('Toluca', 'Centro'), ('Toluca', 'Universidad'), ('Toluca', 'Morelos')]),
    'Oaxaca': ('Oaxaca', '951', [
        ('Oaxaca de Juárez', 'Reforma'), ('Oaxaca de Juárez', 'Jalatlaco'),
        ('Oaxaca de Juárez', 'Centro')]),
}
CALLES = ['Av. Juárez', 'Calle Hidalgo', 'Calle Morelos', 'Av. Reforma', 'Calle Allende',
          'Av. Independencia', 'Calle Guerrero', 'Calle 5 de Mayo', 'Av. Revolución']

# Especialidad -> (precio mínimo base, certificación, a qué se dedica)
PERFIL_POR_ESPECIALIDAD = {
    'Fisioterapia ortopédica y traumatológica': (
        550, 'Diplomado en rehabilitación de fracturas y prótesis.',
        'rehabilitación de fracturas, esguinces y cirugías de rodilla y cadera'),
    'Fisioterapia neurológica': (
        700, 'Certificación en concepto Bobath.',
        'rehabilitación tras infarto cerebral, Parkinson y esclerosis múltiple'),
    'Fisioterapia cardiorrespiratoria': (
        650, 'Diplomado en rehabilitación cardiaca y pulmonar.',
        'rehabilitación cardiaca, EPOC, asma y recuperación tras COVID'),
    'Fisioterapia uroginecológica y obstétrica (suelo pélvico)': (
        700, 'Certificación en reeducación del suelo pélvico.',
        'embarazo, posparto e incontinencia urinaria'),
    'Fisioterapia oncológica y cuidados paliativos': (
        650, 'Diplomado en fisioterapia oncológica.',
        'acompañamiento de pacientes con cáncer, linfedema y fatiga'),
    'Fisioterapia reumatológica': (
        550, 'Diplomado en enfermedades reumáticas.',
        'artritis, artrosis y fibromialgia'),
    'Fisioterapia en salud mental y psiquiatría': (
        600, 'Certificación en terapia psicomotriz y relajación.',
        'ansiedad, depresión y conciencia corporal'),
    'Fisioterapia deportiva': (
        600, 'Certificación en vendaje neuromuscular.',
        'lesiones de corredores, futbolistas y gimnasio'),
    'Fisioterapia pediátrica': (
        550, 'Certificación en estimulación temprana.',
        'retraso motor, tortícolis y parálisis cerebral infantil'),
    'Fisioterapia geriátrica': (
        500, 'Diplomado en Gerontología.',
        'equilibrio, prevención de caídas y movilidad en adultos mayores'),
    'Fisioterapia laboral, ocupacional y ergonomía': (
        550, 'Certificación en ergonomía laboral.',
        'dolor de espalda por trabajo de oficina y evaluación de puestos'),
    'Fisioterapia comunitaria y atención primaria': (
        400, 'Diplomado en salud pública.',
        'atención en centros de salud y visitas a domicilio'),
    'Fisioterapia manual y musculoesquelética': (
        650, 'Certificación en terapia manual ortopédica.',
        'dolor de cuello, espalda y hombro con técnicas manuales'),
    'Fisioterapia acuática e hidroterapia': (
        600, 'Certificación en método Halliwick.',
        'ejercicio en alberca para dolor crónico y rehabilitación'),
    'Acupuntura y punción seca': (
        600, 'Certificación en punción seca.',
        'puntos gatillo, contracturas y dolor muscular'),
    'Agentes electrofísicos': (
        500, 'Diplomado en electroterapia y ultrasonido terapéutico.',
        'electroterapia, ultrasonido y láser para dolor e inflamación'),
    'Fisioterapia dermatofuncional y estética': (
        650, 'Certificación en drenaje y recuperación posquirúrgica.',
        'cicatrices, quemaduras y recuperación tras cirugía estética'),
    # Especialidades escritas a mano con "Otra" (no están en la lista)
    'Rehabilitación vestibular': (
        650, 'Certificación en rehabilitación vestibular.',
        'mareo, vértigo y problemas de equilibrio'),
    'Drenaje linfático': (
        550, 'Certificación en drenaje linfático manual.',
        'linfedema, retención de líquidos y recuperación posquirúrgica'),
}

# Las 2 que prueban la opción "Otra"
ESPECIALIDADES_OTRA = ('Rehabilitación vestibular', 'Drenaje linfático')

ORTO, NEURO, CARDIO, SUELO, ONCO, REUMA, MENTAL, DEPORTIVA, PEDIA, GERIA, LABORAL, \
    COMUNITARIA, MANUAL, ACUATICA, ACUPUNTURA, ELECTRO, DERMA = ESPECIALIDADES
VESTIBULAR, LINFATICO = ESPECIALIDADES_OTRA

# nombre, apellidos, especialidad, ciudad, verificación, ¿mostrar teléfono?
NUEVOS = [
    ('Alejandro', 'Gutiérrez Morales', ORTO, 'Ciudad de México', VERIFICADO, True),
    ('Fernanda', 'Castillo Reyes', ORTO, 'Puebla', VERIFICADO, True),
    ('Ricardo', 'Navarro Domínguez', ORTO, 'Tijuana', VERIFICADO, False),
    ('Gabriela', 'Vargas Medina', NEURO, 'Guadalajara', VERIFICADO, True),
    ('Javier', 'Romero Aguilar', NEURO, 'Querétaro', VERIFICADO, True),
    ('Daniela', 'Flores Salazar', CARDIO, 'Monterrey', VERIFICADO, True),
    ('Miguel Ángel', 'Cruz Herrera', CARDIO, 'Ciudad de México', VERIFICADO, False),
    ('Valeria', 'Morales Ríos', CARDIO, 'Mérida', VERIFICADO, True),
    ('Paola', 'Ramos Delgado', SUELO, 'Ciudad de México', VERIFICADO, True),
    ('Mariana', 'Ortiz Cabrera', SUELO, 'León', VERIFICADO, True),
    ('Itzel', 'Cervantes Juárez', SUELO, 'Oaxaca', VERIFICADO, False),
    ('Eduardo', 'Sánchez Luna', ONCO, 'Monterrey', VERIFICADO, True),
    ('Alejandra', 'Chávez Núñez', ONCO, 'Puebla', VERIFICADO, True),
    ('Andrés', 'Mendoza Ibarra', REUMA, 'Guadalajara', VERIFICADO, True),
    ('Lucía', 'Herrera Campos', REUMA, 'Toluca', VERIFICADO, False),
    ('Fernando', 'Guzmán Rosales', MENTAL, 'Ciudad de México', VERIFICADO, True),
    ('Ximena', 'Rojas Peña', MENTAL, 'Querétaro', VERIFICADO, True),
    ('Roberto', 'Estrada Fuentes', DEPORTIVA, 'Guadalajara', VERIFICADO, True),
    ('Jorge', 'Pacheco Villalobos', DEPORTIVA, 'Monterrey', VERIFICADO, False),
    ('Arturo', 'Valdez Montes', DEPORTIVA, 'Tijuana', VERIFICADO, True),
    ('Regina', 'Espinoza Barrera', PEDIA, 'Mérida', VERIFICADO, True),
    ('Héctor', 'Lozano Arriaga', PEDIA, 'León', VERIFICADO, True),
    ('Óscar', 'Figueroa Trejo', GERIA, 'Puebla', VERIFICADO, False),
    ('Renata', 'Quintero Solís', GERIA, 'Oaxaca', VERIFICADO, True),
    ('Raúl', 'Sandoval Ochoa', LABORAL, 'Monterrey', VERIFICADO, True),
    ('Camila', 'Benítez Lara', LABORAL, 'Ciudad de México', VERIFICADO, True),
    ('Sergio', 'Acosta Zamora', COMUNITARIA, 'Toluca', VERIFICADO, True),
    ('Natalia', 'Robles Garza', COMUNITARIA, 'Oaxaca', VERIFICADO, False),
    ('Emilio', 'Carrillo Vázquez', MANUAL, 'Querétaro', VERIFICADO, True),
    ('Andrea', 'Mejía Cortés', MANUAL, 'Guadalajara', VERIFICADO, True),
    ('Rodrigo', 'Galindo Paredes', MANUAL, 'León', VERIFICADO, True),
    ('Karla', 'Velázquez Pineda', ACUATICA, 'Mérida', VERIFICADO, True),
    ('Mauricio', 'Téllez Bravo', ACUATICA, 'Ciudad de México', VERIFICADO, False),
    ('Brenda', 'Orozco Silva', ACUPUNTURA, 'Tijuana', VERIFICADO, True),
    ('Ernesto', 'Escobar Rangel', ACUPUNTURA, 'Puebla', VERIFICADO, True),
    ('Montserrat', 'Cuevas Arellano', ACUPUNTURA, 'Toluca', VERIFICADO, True),
    ('Iván', 'Bautista Soto', ELECTRO, 'León', VERIFICADO, True),
    ('Guadalupe', 'Hernández Torres', ELECTRO, 'Mérida', VERIFICADO, False),
    ('Rafael', 'Contreras Maldonado', DERMA, 'Guadalajara', VERIFICADO, True),
    ('Diana', 'Palacios Ventura', DERMA, 'Querétaro', VERIFICADO, True),
    ('Tomás', 'Zúñiga Olvera', VESTIBULAR, 'Ciudad de México', VERIFICADO, True),
    ('Abril', 'Saucedo Miranda', LINFATICO, 'Monterrey', VERIFICADO, True),
    ('Gerardo', 'Ávila Esquivel', ORTO, 'Toluca', PENDIENTE, True),
    ('Elena', 'Cárdenas Mora', REUMA, 'Tijuana', PENDIENTE, True),
    ('Pablo', 'Treviño Leal', ACUPUNTURA, 'Oaxaca', RECHAZADO, True),
]

# ===== Horarios de atención (RF-14), solo para los VERIFICADOS =====
# Días: 0 = lunes ... 5 = sábado, 6 = domingo (como HorarioAtencion.DiaSemana).
# Cada plantilla es una lista de (días, hora de inicio, hora de fin).
LUNES_A_VIERNES = (0, 1, 2, 3, 4)
PLANTILLAS_HORARIO = [
    # Solo mañanas
    [(LUNES_A_VIERNES, 9, 13)],
    # Solo tardes
    [(LUNES_A_VIERNES, 15, 20)],
    # Mañana y tarde el mismo día (dos rangos)
    [(LUNES_A_VIERNES, 9, 13), (LUNES_A_VIERNES, 16, 19)],
    # Mañanas, también el sábado
    [(LUNES_A_VIERNES, 8, 12), ((5,), 9, 14)],
    # Tardes de martes y jueves, y sábado en la mañana
    [((1, 3), 14, 19), ((5,), 10, 14)],
    # Lunes, miércoles y viernes todo el día (con descanso a mediodía)
    [((0, 2, 4), 10, 14), ((0, 2, 4), 15, 18)],
]


def horario_de(posicion):
    """Rangos (día, inicio, fin) del especialista verificado número `posicion`.

    Se reparten las plantillas en orden (no al azar): siempre da lo mismo.
    """
    plantilla = PLANTILLAS_HORARIO[posicion % len(PLANTILLAS_HORARIO)]
    return [(dia, time(inicio), time(fin))
            for dias, inicio, fin in plantilla for dia in dias]


# ===== Citas de ejemplo para ejemplo_ana (RF-08, RF-15) =====
# Las fechas NO están escritas aquí: se toman del calendario real del especialista
# a partir de HOY (horas libres), así siempre son futuras y válidas.
# especialista, en qué día libre de su calendario (0 = el primero), estado
CITAS_DE_ANA = [
    ('ejemplo_laura', 1, Cita.Estado.SOLICITADA),
    ('ejemplo_carlos', 2, Cita.Estado.CONFIRMADA),
    ('ejemplo_sofia', 3, Cita.Estado.RECHAZADA),
    ('ejemplo_diego', 4, Cita.Estado.CANCELADA),
]

# Citas que YA PASARON (ayer o antier): una confirmada, para probar "Por marcar
# como completadas" del especialista, y una completada, para "Anteriores" de Ana.
# especialista, estado
CITAS_PASADAS_DE_ANA = [
    ('ejemplo_laura', Cita.Estado.CONFIRMADA),
    ('ejemplo_carlos', Cita.Estado.COMPLETADA),
]

# usuario, nombre, apellidos
PACIENTES = [
    ('ejemplo_ana', 'Ana', 'López García'),
    ('ejemplo_luis', 'Luis', 'Martínez Flores'),
    # Estos 4 existen para que las reseñas de ejemplo tengan autores distintos
    ('ejemplo_maria', 'María', 'Gómez Pérez'),
    ('ejemplo_jose', 'José', 'Ruiz Díaz'),
    ('ejemplo_carmen', 'Carmen', 'Soto Lima'),
    ('ejemplo_pedro', 'Pedro', 'Navarro Cruz'),
]

# ===== Reseñas de ejemplo (RF-10, RF-11, RF-13) =====
# Cada reseña se apoya en una cita COMPLETADA que se crea aquí (hace N días).
# ejemplo_ana no escribe reseñas: su cita completada queda sin calificar para
# probar el botón "Calificar" en Mis citas.
# paciente, especialista, hace cuántos días fue la cita, estrellas, comentario,
# motivo para ocultarla ('' = visible)
RESENAS = [
    ('ejemplo_luis', 'ejemplo_laura', 10, 5,
     'Muy profesional. Me explicó cada ejercicio y mi rodilla mejoró mucho.', ''),
    ('ejemplo_maria', 'ejemplo_laura', 18, 4,
     'Buena atención y puntual. El consultorio es algo pequeño.', ''),
    ('ejemplo_jose', 'ejemplo_laura', 25, 5, '', ''),
    # Oculta por lenguaje ofensivo: en el perfil sale "ocultada por moderación" y su
    # calificación SÍ cuenta en el promedio de Laura (la opinión era real)
    ('ejemplo_carmen', 'ejemplo_laura', 33, 1,
     'Reseña de ejemplo con lenguaje ofensivo que el administrador ocultó.', OFENSIVO),
    ('ejemplo_luis', 'ejemplo_carlos', 12, 5,
     'Excelente trato y mucha paciencia durante la rehabilitación.', ''),
    ('ejemplo_pedro', 'ejemplo_carlos', 20, 4, 'Me ayudó a recuperar movilidad en la mano.', ''),
    # Oculta por spam o reseña falsa: NO cuenta en el promedio de Carlos
    ('ejemplo_jose', 'ejemplo_carlos', 30, 1,
     'Reseña de ejemplo que el administrador marcó como falsa.', SPAM),
    ('ejemplo_maria', 'ejemplo_sofia', 9, 5, 'Atendió a mi mamá con mucho cariño y respeto.', ''),
    ('ejemplo_jose', 'ejemplo_sofia', 15, 3,
     'Buena terapeuta, aunque tuve que esperar veinte minutos.', ''),
    ('ejemplo_carmen', 'ejemplo_diego', 11, 4,
     'Mi hijo se sintió cómodo desde la primera sesión.', ''),
    ('ejemplo_pedro', 'ejemplo_alejandro', 14, 5,
     'Recuperación rápida después de mi esguince.', ''),
    ('ejemplo_luis', 'ejemplo_gabriela', 16, 3,
     'Sabe mucho, pero las sesiones se sintieron cortas.', ''),
    ('ejemplo_maria', 'ejemplo_daniela', 21, 4, '', ''),
]

# Publicadas sin nombre: en el perfil salen como "Paciente de Physio"
RESENAS_ANONIMAS = {('ejemplo_pedro', 'ejemplo_alejandro')}

# Comentarios: quien comenta, (autor de la reseña, especialista), texto,
# motivo para ocultarlo ('' = visible)
# Quien comenta tiene una cita completada con ese especialista y no es el autor.
COMENTARIOS = [
    ('ejemplo_maria', ('ejemplo_luis', 'ejemplo_laura'),
     'Coincido, a mí también me ayudó con la rodilla.', ''),
    ('ejemplo_luis', ('ejemplo_maria', 'ejemplo_laura'),
     'En las tardes me tocó un consultorio más amplio.', ''),
    # ejemplo_ana tiene una cita completada con Carlos (CITAS_PASADAS_DE_ANA)
    ('ejemplo_ana', ('ejemplo_luis', 'ejemplo_carlos'), 'Totalmente de acuerdo, muy paciente.', ''),
    ('ejemplo_jose', ('ejemplo_maria', 'ejemplo_sofia'),
     'Comentario de ejemplo con un teléfono que el administrador ocultó.', DATOS_PERSONALES),
]

# Pacientes que escriben reseñas: sus citas completadas se rehacen cada vez
AUTORES_RESENAS = sorted({fila[0] for fila in RESENAS})

# ===== Chat de ejemplo (RF-09) =====
# Conversaciones de ejemplo_ana con especialistas VERIFICADOS. Cada mensaje:
# (¿lo escribe Ana?, hace cuántos minutos, ¿ya lo leyó el otro?, texto).
# Algunos quedan sin leer para ver "N sin leer" en la lista de Ana (Laura) y en
# la de la especialista (Sofía). Las fechas se calculan desde ahora.
HORA = 60
DIA = 24 * HORA
CONVERSACIONES_DE_ANA = {
    'ejemplo_laura': [
        (True, 26 * HORA, True, 'Hola, Laura. Me lastimé la rodilla corriendo. '
                                '¿Atiendes los sábados?'),
        (False, 25 * HORA, True, 'Hola, Ana. Por ahora solo atiendo entre semana. '
                                 '¿Te duele al bajar escaleras?'),
        (True, 25 * HORA - 10, True, 'Sí, un poco. Ya te mandé una solicitud de cita.'),
        (False, 30, False, 'Perfecto, la reviso hoy. Trae ropa cómoda.'),
        (False, 28, False, 'Si puedes, también un short.'),
    ],
    'ejemplo_carlos': [
        (True, 3 * DIA, True, 'Buenas tardes. ¿Cuántas sesiones suelen hacer falta '
                              'para rehabilitar la mano?'),
        (False, 3 * DIA - 45, True, 'Depende de cada caso. En la primera cita lo valoramos '
                                    'y te doy un plan.'),
        (True, 3 * DIA - 50, True, 'Gracias, nos vemos en la cita.'),
    ],
    'ejemplo_sofia': [
        (True, 2 * HORA, False, 'Hola, Sofía. ¿Atiendes a domicilio? Es para mi abuela, '
                                'vive en Guadalajara.'),
    ],
}


# ===== Promociones (RF-19, RF-20) =====
# Una cuenta de Marketing y códigos en todos los estados. Las fechas de vigencia se
# calculan desde HOY (días antes con número negativo).
# usuario, nombre, apellidos
MARKETING = ('ejemplo_marketing', 'Mónica', 'Mercado Ruiz')

# Cuenta de Soporte (panel de incidencias y reportes). NO hay cuenta de administrador de
# ejemplo: el administrador se crea con createsuperuser.
SOPORTE = ('ejemplo_soporte', 'Sofía', 'Soria Vega')

# código, especialista, beneficio, dirigido a, vigencia desde (días), hasta (días), estado
PROPUESTO = CodigoDescuento.Estado.PROPUESTO
ACEPTADO = CodigoDescuento.Estado.ACEPTADO
CODIGOS = [
    # Aceptado y vigente: se aplica a la cita solicitada de ejemplo_ana con Laura
    ('LAURA-INVIERNO', 'ejemplo_laura', '15% de descuento en la primera consulta',
     'Primera consulta', -5, 60, ACEPTADO),
    # Propuesto: Laura lo ve en "Mis promociones" con Aceptar, Rechazar y Proponer cambios
    ('LAURA-PRIMAVERA', 'ejemplo_laura', '2 sesiones por el precio de 1', '',
     30, 120, PROPUESTO),
    # Carlos propone cambios (ver CONTRAPROPUESTAS): queda en "Contrapropuestas"
    ('CARLOS-VALORACION', 'ejemplo_carlos', 'Valoración inicial sin costo', '',
     0, 45, PROPUESTO),
    ('SOFIA-ADULTOS', 'ejemplo_sofia', '10% de descuento para adultos mayores',
     'Adultos mayores', 0, 90, CodigoDescuento.Estado.RECHAZADO),
    # Aceptado pero ya vencido: sale en "Vencidos" y no se puede usar
    ('DIEGO-VERANO', 'ejemplo_diego', '20% de descuento en la segunda sesión', '',
     -60, -10, ACEPTADO),
]
# Contrapropuestas del especialista: código -> (cambios, nota). Fechas en días desde hoy.
CONTRAPROPUESTAS = {
    'CARLOS-VALORACION': (
        {'dirigido_a': 'Primera consulta', 'vigencia_fin': 30},
        'Prefiero que sea solo para la primera consulta y por un mes.'),
}
# El que se aplica a la cita solicitada de ejemplo_ana con Laura
CODIGO_DE_ANA = ('LAURA-INVIERNO', 'ejemplo_laura')


def hora_de_atencion(especialista, fecha):
    """Primera hora de atención del especialista ese día; si no atiende, a las 10:00."""
    rango = (HorarioAtencion.objects.filter(especialista=especialista,
                                            dia_semana=fecha.weekday())
             .order_by('hora_inicio').first())
    return fecha_hora_mexico(fecha, rango.hora_inicio if rango else time(10))


def hora_pasada(especialista):
    """Primera hora de atención del especialista ayer o, si ayer no atendía, antier.

    Si no atendía ninguno de los dos días (por ejemplo, domingo y sábado), usa
    ayer a las 10:00. Así la cita siempre es de ayer o antier y ya terminó.
    """
    hoy = timezone.localdate()
    for dias_atras in (1, 2):
        fecha = hoy - timedelta(days=dias_atras)
        rango = (HorarioAtencion.objects.filter(especialista=especialista,
                                                dia_semana=fecha.weekday())
                 .order_by('hora_inicio').first())
        if rango:
            return fecha_hora_mexico(fecha, rango.hora_inicio)
    return fecha_hora_mexico(hoy - timedelta(days=1), time(10))


def nombre_de_usuario(nombre):
    """'Miguel Ángel' -> 'ejemplo_miguel_angel' (sin acentos ni espacios)."""
    sin_acentos = unicodedata.normalize('NFD', nombre).encode('ascii', 'ignore').decode()
    return PREFIJO + sin_acentos.lower().replace(' ', '_')


def datos_nuevo(i, nombre, apellidos, especialidad, ciudad, verificacion, mostrar):
    """Arma todos los datos de un especialista nuevo a partir de su posición i.

    Las "variaciones" (número de calle, años, precio...) salen de cuentas con i,
    no del azar: así siempre dan lo mismo.
    """
    estado, lada, colonias = CIUDADES[ciudad]
    municipio, colonia = colonias[i % len(colonias)]
    precio_base, certificacion, enfoque = PERFIL_POR_ESPECIALIDAD[especialidad]
    anios = 3 + (i * 7) % 18                     # de 3 a 20 años de experiencia
    precio_min = precio_base + (i % 4) * 50
    # Teléfono de 10 dígitos: lada + el resto (que empieza con 2 a 8, nunca con 0)
    cifras = 10 - len(lada)
    resto = str((2 + i % 7) * 10 ** (cifras - 1) + (i * 7919) % 10 ** (cifras - 1))
    telefono = f'{lada} {resto[:-4]} {resto[-4:]}'
    return {
        'usuario': nombre_de_usuario(nombre),
        'nombre': nombre,
        'apellidos': apellidos,
        'telefono': telefono,
        'mostrar_telefono': mostrar,
        'perfil': {
            'especialidad': especialidad,
            'ciudad': ciudad,
            'municipio': municipio,
            'estado': estado,
            'direccion': f'{CALLES[i % len(CALLES)]} {100 + (i * 37) % 900}, {colonia}',
            'estado_verificacion': verificacion,
            'precio_min': precio_min,
            'precio_max': precio_min + 300 + (i % 3) * 100,
            # Entre 23 y 26 años al terminar la carrera, más sus años de experiencia
            'fecha_nacimiento': date(2026 - 23 - anios - i % 4, 1 + i % 12, 1 + (i * 3) % 28),
            'credenciales': f'Licenciatura en Fisioterapia. {certificacion}',
            'trayectoria': f'{anios} años de experiencia en {enfoque}.',
        },
    }


def todos_los_especialistas():
    """Los 50 especialistas en el mismo formato: los 5 originales y los 45 nuevos."""
    lista = []
    for (usuario, nombre, apellidos, especialidad, ciudad, estado,
         direccion, telefono, verificacion) in ESPECIALISTAS:
        lista.append({
            'usuario': usuario, 'nombre': nombre, 'apellidos': apellidos,
            'telefono': telefono, 'mostrar_telefono': True,
            'perfil': {
                'especialidad': especialidad, 'ciudad': ciudad,
                'municipio': MUNICIPIOS_ORIGINALES[usuario], 'estado': estado,
                'direccion': direccion, 'estado_verificacion': verificacion,
                **DETALLES_PERFIL[usuario],
            },
        })
    for i, fila in enumerate(NUEVOS):
        lista.append(datos_nuevo(i, *fila))
    return lista


class Command(BaseCommand):
    help = 'Crea pacientes y especialistas de ejemplo (solo para desarrollo).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--borrar', action='store_true',
            help='Borra las cuentas de ejemplo en lugar de crearlas.')

    def handle(self, *args, **opciones):
        if not settings.DEBUG:
            raise CommandError(
                'Este comando solo se usa en desarrollo (DEBUG=True): '
                'crea cuentas con una contraseña conocida.')

        if opciones['borrar']:
            cuentas = Usuario.objects.filter(username__startswith=PREFIJO)
            total = cuentas.count()
            cuentas.delete()  # sus perfiles se borran con ellas
            self.stdout.write(self.style.SUCCESS(f'Se borraron {total} cuentas de ejemplo.'))
            return

        # Cifrar una contraseña es lento a propósito. Como todas las cuentas de
        # ejemplo usan la misma, la ciframos una sola vez y la reusamos.
        self.contrasena_cifrada = make_password(CONTRASENA_EJEMPLO)
        especialistas = todos_los_especialistas()

        with transaction.atomic():  # todo o nada
            for usuario, nombre, apellidos in PACIENTES:
                self._cuenta(usuario, nombre, apellidos, Usuario.Rol.PACIENTE)

            verificados = 0
            for datos in especialistas:
                cuenta = self._cuenta(
                    datos['usuario'], datos['nombre'], datos['apellidos'], Usuario.Rol.DOCTOR,
                    telefono=datos['telefono'], mostrar_telefono=datos['mostrar_telefono'])
                # update_or_create: si el perfil ya existe lo actualiza (no duplica)
                PerfilEspecialista.objects.update_or_create(
                    usuario=cuenta, defaults=datos['perfil'])

                # Horario: se borra y se vuelve a crear, así correrlo otra vez no duplica.
                # Solo los verificados tienen horario (RF-14 depende de RF-05).
                HorarioAtencion.objects.filter(especialista=cuenta).delete()
                if datos['perfil']['estado_verificacion'] == VERIFICADO:
                    HorarioAtencion.objects.bulk_create([
                        HorarioAtencion(especialista=cuenta, dia_semana=dia,
                                        hora_inicio=inicio, hora_fin=fin)
                        for dia, inicio, fin in horario_de(verificados)
                    ])
                    verificados += 1

            citas = self._citas_de_ana()
            resenas, ocultas, comentarios = self._resenas()
            conversaciones, mensajes = self._chat_de_ana()
            self._cuenta(SOPORTE[0], SOPORTE[1], SOPORTE[2], Usuario.Rol.SOPORTE)
            codigos = self._promociones()
            # Al final: las citas, el chat y los códigos ya existen
            avisos = self._notificaciones()

        self._resumen(especialistas)
        self.stdout.write(f'\nCitas de ejemplo_ana: {citas} (futuras: solicitada, '
                          'confirmada, rechazada y cancelada; de ayer o antier: '
                          'una confirmada y una completada sin calificar).')
        self.stdout.write(f'Reseñas: {resenas} ({ocultas} ocultas por moderación, una sin '
                          f'nombre), cada una con su cita completada. Comentarios: {comentarios}.')
        self.stdout.write(f'Chat de ejemplo_ana: {conversaciones} conversaciones con {mensajes} '
                          'mensajes (Laura, Carlos y Sofía; algunos sin leer).')
        self.stdout.write(f'Soporte: {SOPORTE[0]} (rol Soporte). No se crea un administrador de '
                          'ejemplo: usa createsuperuser.')
        self.stdout.write(f'Marketing: {MARKETING[0]} con {codigos} códigos de descuento '
                          '(propuesto, contrapropuesta, aceptado, rechazado y vencido, '
                          'cada uno con su historial). '
                          f'{CODIGO_DE_ANA[0]} está aplicado a la cita solicitada de ejemplo_ana.')
        self.stdout.write(f'Notificaciones: {avisos} para ejemplo_ana y ejemplo_laura '
                          '(algunas sin leer, para ver el número en la campana).')

    def _notificaciones(self):
        """Borra las notificaciones de las cuentas de ejemplo y crea NOTIFICACIONES_EJEMPLO.

        Hay que borrarlas: al crear los códigos de ejemplo (PropuestaCodigo.anotar)
        la app ya avisó sola, y en cada corrida se juntarían más. Las crea con las
        mismas funciones de la app (usuarios/notificaciones.py), así los textos son
        los reales. Devuelve cuántas creó.
        """
        Notificacion.objects.filter(usuario__username__startswith=PREFIJO).delete()
        ana = Usuario.objects.get(username='ejemplo_ana')
        laura = Usuario.objects.get(username='ejemplo_laura')
        citas = {(c.especialista.username, c.estado): c
                 for c in Cita.objects.filter(paciente=ana).select_related(
                     'paciente', 'especialista')}
        mensaje_de_laura = (Mensaje.objects.filter(
            conversacion__paciente=ana, remitente=laura).order_by('pk').last())
        paso_codigo = (PropuestaCodigo.objects.filter(codigo__codigo='LAURA-PRIMAVERA')
                       .select_related('codigo').order_by('pk').last())

        ahora = timezone.now()
        creadas = 0

        def ajustar(aviso, minutos, leida):
            """auto_now_add pone "ahora": la cambiamos a hace N minutos y marcamos si se leyó."""
            nonlocal creadas
            if aviso is None:
                return  # falta la cita o el mensaje (no debería pasar)
            Notificacion.objects.filter(pk=aviso.pk).update(
                fecha_creacion=ahora - timedelta(minutes=minutos), leida=leida)
            creadas += 1

        # Para ejemplo_ana (paciente): lo que hizo el especialista con sus citas
        # cita de la lista, acción del especialista, hace cuántos minutos, ¿ya la leyó?
        for clave, accion, minutos, leida in [
            (('ejemplo_carlos', Cita.Estado.CONFIRMADA), 'confirmar', 90, False),
            (('ejemplo_carlos', Cita.Estado.COMPLETADA), 'completar', 20 * HORA, False),
            (('ejemplo_sofia', Cita.Estado.RECHAZADA), 'rechazar', 2 * DIA, True),
        ]:
            if clave in citas:
                ajustar(notificaciones.cita_respondida(citas[clave], accion), minutos, leida)
        if mensaje_de_laura:
            ajustar(notificaciones.mensaje_nuevo(mensaje_de_laura), 28, False)

        # Para ejemplo_laura (especialista): la solicitud de Ana, un código y su verificación
        solicitud_de_ana = citas.get(('ejemplo_laura', Cita.Estado.SOLICITADA))
        if solicitud_de_ana:
            ajustar(notificaciones.cita_solicitada(solicitud_de_ana), 25 * HORA, False)
        if paso_codigo:
            ajustar(notificaciones.codigo_cambio(paso_codigo), 3 * HORA, False)
        ajustar(notificaciones.crear(laura, Notificacion.Tipo.VERIFICACION_APROBADA,
                                     notificaciones.AVISO_VERIFICADO), 30 * DIA, True)
        return creadas

    def _promociones(self):
        """Crea la cuenta de Marketing y sus códigos (los actualiza si ya existen).

        Después aplica CODIGO_DE_ANA a la cita solicitada de ejemplo_ana con ese
        especialista (sus citas se rehacen en cada corrida). Devuelve cuántos códigos hay.
        """
        usuario, nombre, apellidos = MARKETING
        marketing = self._cuenta(usuario, nombre, apellidos, Usuario.Rol.MARKETING)
        hoy = timezone.localdate()
        for codigo, especialista, beneficio, dirigido, desde, hasta, estado in CODIGOS:
            doctor = Usuario.objects.get(username=especialista)
            # Primero como propuesta inicial; el historial se rehace en cada corrida
            objeto, _ = CodigoDescuento.objects.update_or_create(
                codigo=codigo,
                defaults={
                    'especialista': doctor,
                    'beneficio': beneficio,
                    'dirigido_a': dirigido,
                    'vigencia_inicio': hoy + timedelta(days=desde),
                    'vigencia_fin': hoy + timedelta(days=hasta),
                    'estado': PROPUESTO,
                    'creado_por': marketing,
                    'fecha_respuesta': None,
                },
            )
            objeto.propuestas.all().delete()
            PropuestaCodigo.anotar(objeto, PropuestaCodigo.Tipo.CREADO, marketing)
            if codigo in CONTRAPROPUESTAS:
                cambios, nota = CONTRAPROPUESTAS[codigo]
                terminos = objeto.terminos()
                for campo, valor in cambios.items():
                    terminos[campo] = hoy + timedelta(days=valor) if campo.startswith(
                        'vigencia') else valor
                contraproponer(objeto, doctor, terminos, nota, hoy)
            elif estado != PROPUESTO:
                # El especialista lo respondió (cerrar no revisa la vigencia: sirve
                # también para el que ya venció)
                objeto.cerrar(estado == ACEPTADO, doctor)
        codigo, especialista = CODIGO_DE_ANA
        Cita.objects.filter(
            paciente__username='ejemplo_ana', especialista__username=especialista,
            estado=Cita.Estado.SOLICITADA,
        ).update(codigo=CodigoDescuento.objects.get(codigo=codigo))
        return len(CODIGOS)

    def _chat_de_ana(self):
        """Borra las conversaciones de ejemplo_ana y las vuelve a crear (así no se duplican).

        Con cada conversación se borran sus mensajes. Devuelve (conversaciones, mensajes).
        """
        ana = Usuario.objects.get(username='ejemplo_ana')
        Conversacion.objects.filter(paciente=ana).delete()
        ahora = timezone.now()
        total_mensajes = 0
        for usuario, mensajes in CONVERSACIONES_DE_ANA.items():
            especialista = Usuario.objects.get(username=usuario)
            conversacion = Conversacion.objects.create(paciente=ana, especialista=especialista)
            for de_ana, minutos, leido, texto in mensajes:
                mensaje = Mensaje.objects.create(
                    conversacion=conversacion, remitente=ana if de_ana else especialista,
                    texto=texto, leido=leido)
                # auto_now_add pone "ahora"; la cambiamos a hace N minutos
                Mensaje.objects.filter(pk=mensaje.pk).update(
                    fecha_hora=ahora - timedelta(minutes=minutos))
            # La conversación empezó con su primer mensaje
            primero = ahora - timedelta(minutes=mensajes[0][1])
            Conversacion.objects.filter(pk=conversacion.pk).update(fecha_creacion=primero)
            total_mensajes += len(mensajes)
        return len(CONVERSACIONES_DE_ANA), total_mensajes

    def _resenas(self):
        """Crea las citas completadas, sus reseñas y los comentarios de ejemplo.

        Para no duplicar: primero borra las citas completadas de los autores de
        reseñas (con ellas se borran sus reseñas y los comentarios de esas reseñas).
        La fecha de cada reseña es el día siguiente a su cita.
        Devuelve (reseñas, ocultas, comentarios).
        """
        cuentas = {c.username: c for c in Usuario.objects.filter(username__startswith=PREFIJO)}
        Cita.objects.filter(paciente__username__in=AUTORES_RESENAS,
                            estado=Cita.Estado.COMPLETADA).delete()
        hoy = timezone.localdate()
        creadas = {}
        for paciente, especialista, dias, estrellas, texto, motivo in RESENAS:
            doctor = cuentas[especialista]
            cita = Cita.objects.create(
                paciente=cuentas[paciente], especialista=doctor,
                fecha_hora=hora_de_atencion(doctor, hoy - timedelta(days=dias)),
                estado=Cita.Estado.COMPLETADA)
            resena = Resena.objects.create(
                cita=cita, calificacion=estrellas, comentario=texto,
                anonima=(paciente, especialista) in RESENAS_ANONIMAS)
            if motivo:
                resena.ocultar(motivo, admin=None)  # en los datos de ejemplo no hay administrador
            # auto_now_add pone "ahora"; la cambiamos al día siguiente de la cita
            Resena.objects.filter(pk=resena.pk).update(fecha=cita.fecha_hora + timedelta(days=1))
            creadas[(paciente, especialista)] = resena

        for paciente, clave, texto, motivo in COMENTARIOS:
            comentario = ComentarioResena.objects.create(
                resena=creadas[clave], paciente=cuentas[paciente], comentario=texto)
            if motivo:
                comentario.ocultar(motivo, admin=None)
        ocultas = sum(1 for fila in RESENAS if fila[5])
        return len(creadas), ocultas, len(COMENTARIOS)

    def _citas_de_ana(self):
        """Borra las citas de ejemplo_ana y las vuelve a crear (así no se duplican).

        Cada una va en la primera hora libre del día elegido del calendario del
        especialista, sin chocar con otra cita de Ana. Devuelve cuántas creó.
        """
        ana = Usuario.objects.get(username='ejemplo_ana')
        Cita.objects.filter(paciente=ana).delete()
        creadas = 0
        for usuario, dia, estado in CITAS_DE_ANA:
            especialista = Usuario.objects.get(username=usuario)
            libres = horarios_libres(especialista)[dia:]
            hueco = next(
                (fecha_hora_mexico(fecha, hora) for fecha, horas in libres for hora in horas
                 if not paciente_tiene_cita(ana, fecha_hora_mexico(fecha, hora))),
                None)
            if hueco is None:
                continue  # sin horas libres (no debería pasar con 28 días de calendario)
            Cita.objects.create(paciente=ana, especialista=especialista,
                                fecha_hora=hueco, estado=estado)
            creadas += 1
        for usuario, estado in CITAS_PASADAS_DE_ANA:
            especialista = Usuario.objects.get(username=usuario)
            Cita.objects.create(paciente=ana, especialista=especialista,
                                fecha_hora=hora_pasada(especialista), estado=estado)
            creadas += 1
        return creadas

    def _cuenta(self, usuario, nombre, apellidos, rol, telefono='', mostrar_telefono=None):
        """Crea la cuenta o la actualiza si ya existe (así no se duplica)."""
        cuenta, _ = Usuario.objects.update_or_create(
            username=usuario,
            defaults={
                'email': f'{usuario}@example.com',
                'first_name': nombre,
                'last_name': apellidos,
                'rol': rol,
                'telefono': telefono,
                'mostrar_telefono': bool(telefono) if mostrar_telefono is None else mostrar_telefono,
                'terminos_aceptados_en': timezone.now(),
                'datos_sensibles_aceptados_en': timezone.now(),
                'password': self.contrasena_cifrada,
            },
        )
        return cuenta

    def _resumen(self, especialistas):
        """Imprime cuántos hay por especialidad y por estado (no la lista completa)."""
        por_especialidad = Counter(d['perfil']['especialidad'] for d in especialistas)
        por_estado = Counter(d['perfil']['estado_verificacion'] for d in especialistas)

        self.stdout.write(self.style.SUCCESS(
            f'Listo: {len(especialistas)} especialistas y {len(PACIENTES)} pacientes de ejemplo.'))
        self.stdout.write(f'Contraseña de todas las cuentas: {CONTRASENA_EJEMPLO}')
        self.stdout.write('Usuarios: ejemplo_<nombre> (por ejemplo ejemplo_laura, ejemplo_ana, '
                          'ejemplo_marketing, ejemplo_soporte).')
        self.stdout.write('Los especialistas verificados tienen horario de atención '
                          '(mañanas, tardes, algunos con sábado).')

        self.stdout.write('\nPor estado:')
        for estado, etiqueta in PerfilEspecialista.Verificacion.choices:
            self.stdout.write(f'  {etiqueta}: {por_estado[estado]}')

        self.stdout.write('\nPor especialidad:')
        for especialidad in (*ESPECIALIDADES, *ESPECIALIDADES_OTRA):
            extra = '  (escrita con "Otra")' if especialidad in ESPECIALIDADES_OTRA else ''
            self.stdout.write(f'  {por_especialidad[especialidad]:>2}  {especialidad}{extra}')
