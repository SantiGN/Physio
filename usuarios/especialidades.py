"""Lista única de especialidades de fisioterapia.

Es el ÚNICO lugar donde se escriben. La usan:
- el registro de especialista y Mi cuenta (selector + opción "Otra"),
- el buscador (sugerencias del <datalist>),
- el comando datos_ejemplo.
Para agregar o cambiar una especialidad, edita solo esta lista.
"""

ESPECIALIDADES = (
    'Fisioterapia ortopédica y traumatológica',
    'Fisioterapia neurológica',
    'Fisioterapia cardiorrespiratoria',
    'Fisioterapia uroginecológica y obstétrica (suelo pélvico)',
    'Fisioterapia oncológica y cuidados paliativos',
    'Fisioterapia reumatológica',
    'Fisioterapia en salud mental y psiquiatría',
    'Fisioterapia deportiva',
    'Fisioterapia pediátrica',
    'Fisioterapia geriátrica',
    'Fisioterapia laboral, ocupacional y ergonomía',
    'Fisioterapia comunitaria y atención primaria',
    'Fisioterapia manual y musculoesquelética',
    'Fisioterapia acuática e hidroterapia',
    'Acupuntura y punción seca',
    'Agentes electrofísicos',
    'Fisioterapia dermatofuncional y estética',
)

# Valor de la opción "Otra" en el selector. No se guarda nunca en la base:
# en su lugar se guarda lo que la persona escribió.
OTRA = 'otra'
