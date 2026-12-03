"""Textos de las páginas legales: Términos y condiciones y Política de privacidad.

Cómo está armado:
- Cada página es una lista de 12 cláusulas. Cada Clausula tiene su título y sus
  párrafos (una tupla de textos). La plantilla paginas/legal.html las numera.
- Los datos que todavía no sabemos van entre corchetes, por ejemplo
  [Domicilio]. Se ven en la página a propósito: hay que llenarlos antes de publicar.
- Los textos describen lo que la app hace HOY. Si se agrega una función que
  todavía no existe, se menciona como "todavía no disponible".
- Antes de publicar, un abogado debe revisar todo. El detalle de en qué
  artículo se basa cada sección y las preguntas pendientes están en
  docs/legal/REVISION_LEGAL.md.

Los números (días del calendario, límites de citas, minutos de la sesión) se
leen del código, pero si cambias una regla de la app revisa que el texto siga
siendo correcto y actualiza la fecha de ULTIMA_ACTUALIZACION.
"""
from dataclasses import dataclass

from django.conf import settings

from . import espera_login, limites
from .agenda import DIAS_CALENDARIO
from .chat import MAX_MENSAJES_POR_MINUTO
from .citas import MAX_CITAS_CON_ESPECIALISTA, MAX_SOLICITUDES_PENDIENTES
from .models import ComentarioResena, Incidencia, Mensaje, Resena
from .promociones import MAX_INTENTOS_FALLIDOS as MAX_INTENTOS_CODIGO
from .reportes import MAX_REPORTES_POR_DIA

ULTIMA_ACTUALIZACION = '2 de diciembre de 2026'

# Datos que todavía no sabemos. Se muestran tal cual en la página.
RESPONSABLE = '[Nombre o razón social del responsable]'
DOMICILIO = '[Domicilio]'
CORREO_PRIVACIDAD = '[Correo de privacidad]'
CIUDAD_JURISDICCION = '[Ciudad de jurisdicción]'

# Reglas reales de la app que aparecen en los textos. Se leen de donde viven
# (agenda.py, citas.py y settings.py): si cambian allá, el texto cambia solo.
MINUTOS_SESION = settings.SESION_INACTIVIDAD_MINUTOS
MAX_RESENA = Resena.MAX_COMENTARIO
MAX_COMENTARIO_RESENA = ComentarioResena.MAX_COMENTARIO
MAX_MENSAJE = Mensaje.MAX_TEXTO
MAX_DESCRIPCION_REPORTE = Incidencia.MAX_DESCRIPCION


@dataclass(frozen=True)
class Clausula:
    titulo: str
    parrafos: tuple


# ===== Términos y condiciones =====

CLAUSULAS_TERMINOS = [
    Clausula('Aceptación de los términos', (
        f'Estos Términos y condiciones regulan el uso de Physio, la aplicación web operada por '
        f'{RESPONSABLE}, con domicilio en {DOMICILIO} (en adelante, "Physio"). Al crear una '
        'cuenta marcas la casilla en la que aceptas estos términos y Physio guarda la fecha y '
        'hora en que lo hiciste. Si no estás de acuerdo con ellos, no crees una cuenta.',
        'Buscar especialistas y ver sus perfiles no requiere cuenta. Quien usa Physio sin '
        'cuenta también debe respetar las reglas de conducta de estos términos.',
        'Para crear una cuenta debes tener capacidad legal para obligarte conforme a la '
        'legislación mexicana y proporcionar datos verdaderos.',
    )),
    Clausula('Descripción del servicio', (
        'Physio es una plataforma que conecta a pacientes con especialistas en fisioterapia. '
        'Permite buscar especialistas verificados, consultar su perfil, su horario y sus '
        'reseñas, escribirles por chat, solicitar, reprogramar y cancelar citas, y calificar '
        'las citas completadas.',
        'Physio no presta atención médica ni servicios de fisioterapia, no diagnostica, no '
        'receta y no es parte de la relación entre el paciente y el especialista. Cada '
        'especialista es el único responsable de la atención, el diagnóstico y el tratamiento '
        'que brinda. La información de la plataforma no sustituye la valoración de un '
        'profesional de la salud.',
        'Physio no cobra a pacientes ni a especialistas por usar la plataforma y no procesa '
        'pagos. Los precios que aparecen en los perfiles los escribe cada especialista, son '
        'informativos, y el pago de la consulta se acuerda directamente entre el paciente y el '
        'especialista.',
        'Physio no es un servicio de emergencias. Si tú u otra persona están en una situación '
        'de emergencia médica, llama al 911 o acude al servicio de urgencias más cercano. No '
        'uses la plataforma para pedir ayuda urgente.',
    )),
    Clausula('Registro y cuentas', (
        'Hay dos tipos de cuenta: paciente y especialista. Para registrarte das tu correo '
        'electrónico, nombre, apellidos, un nombre de usuario y una contraseña; el especialista '
        'agrega además su especialidad, la ubicación y dirección de su consultorio y un '
        'teléfono. Eres responsable de que tus datos sean verdaderos y de mantenerlos al día '
        'desde Mi cuenta.',
        'Tu usuario y tu contraseña son personales. No los compartas. Si crees que alguien más '
        'entró a tu cuenta, cambia tu contraseña y avísanos desde Ayuda.',
        f'Por seguridad, la sesión se cierra sola después de {MINUTOS_SESION} minutos sin '
        'actividad; antes de cerrarse, la aplicación te avisa para que puedas seguir conectado. '
        'Después de varios intentos fallidos de inicio de sesión, el acceso se bloquea '
        'temporalmente.',
        'Puedes eliminar tu cuenta cuando quieras desde Mi cuenta, escribiendo tu contraseña '
        'para confirmar. La eliminación es inmediata y no se puede deshacer: se borran tu '
        'cuenta, tu perfil, tu foto, tus documentos de verificación, tu horario, tus citas, '
        'las reseñas y comentarios ligados a ellas, y tus conversaciones del chat con sus '
        'mensajes, y, si eres especialista, tus códigos de descuento. '
        'Lo que se conserva después de eliminar la cuenta se explica en la Política de '
        'privacidad.',
        'Physio puede suspender o desactivar una cuenta que incumpla estos términos, conforme '
        'a la cláusula de Conducta de los usuarios.',
    )),
    Clausula('Verificación de especialistas', (
        'Un especialista puede crear su cuenta sin verificar, pero su perfil no aparece en la '
        'búsqueda ni recibe citas hasta que el Administrador de Physio lo verifica.',
        'Para pedir la verificación, el especialista envía desde Mi perfil su número de cédula '
        'profesional y una foto de su título y otra de su cédula. Solo puede tener una '
        'solicitud pendiente a la vez. El Administrador revisa los documentos y aprueba o '
        'rechaza la solicitud; si la rechaza, el especialista ve el motivo y puede enviar una '
        'nueva.',
        'La verificación es una revisión de los documentos que el especialista entrega. No es '
        'una certificación de su calidad profesional ni una garantía sobre los resultados de su '
        'atención. El especialista declara que sus documentos son auténticos, que su cédula '
        'está vigente y que solo ofrece servicios para los que está legalmente autorizado.',
        'Physio puede regresar un perfil a "pendiente" o rechazarlo si detecta información '
        'falsa o desactualizada. Mientras no esté verificado, el perfil sale de la búsqueda.',
    )),
    Clausula('Solicitud y gestión de citas', (
        'Para solicitar, reprogramar o cancelar una cita necesitas iniciar sesión. Después de '
        'iniciar sesión regresas a la misma página.',
        f'Solo se pueden elegir horas libres del horario del especialista dentro de los '
        f'próximos {DIAS_CALENDARIO} días. Cada cita dura una hora. Al confirmarla, la cita '
        'queda "solicitada" y el especialista la confirma o la rechaza.',
        f'Límites por paciente: puedes tener como máximo {MAX_CITAS_CON_ESPECIALISTA} cita '
        f'futura (solicitada o confirmada) con un mismo especialista y como máximo '
        f'{MAX_SOLICITUDES_PENDIENTES} solicitudes pendientes en total. Tampoco puedes tener dos '
        'citas a la misma hora. Estos límites evitan que una sola persona aparte muchos '
        'horarios.',
        'Reprogramar: el paciente y el especialista pueden cambiar la fecha y hora de una cita '
        'solicitada o confirmada antes de que empiece. Si la reprograma el paciente, la cita '
        'vuelve a quedar "solicitada" y el especialista debe confirmarla otra vez; si la '
        'reprograma el especialista, queda "confirmada".',
        'Cancelar: el paciente y el especialista pueden cancelar una cita solicitada o '
        'confirmada antes de que empiece. Physio no cobra penalizaciones por cancelar; '
        'cualquier política de cancelación propia del especialista se acuerda directamente '
        'con él.',
        'Completar: cuando una cita confirmada ya terminó, el especialista puede marcarla como '
        '"completada".',
        'Paciente y especialista se comprometen a asistir a las citas confirmadas o a '
        'cancelarlas con anticipación.',
        'Avisos: Physio te avisa dentro de la aplicación, en la campana del menú, cuando se '
        'solicita, confirma, rechaza, cancela, reprograma o completa una de tus citas, cuando '
        'te llega un mensaje nuevo en el chat, cuando se revisa tu solicitud de verificación '
        'y cuando cambia un código de descuento que negocias. Si enviaste un reporte o una '
        'incidencia con tu cuenta, te avisamos cuando queda resuelto; el personal de Soporte '
        'recibe un aviso cuando llega uno nuevo o cuando el administrador resuelve uno que '
        'escaló. Si se suspende la cuenta de la otra persona de una cita futura, la cita se '
        'cancela y te avisamos sin decir el motivo. Además, un día antes de cada '
        'cita confirmada, Physio envía un recordatorio al correo electrónico de la cuenta del '
        'paciente y del especialista. Los avisos y el recordatorio solo dicen quién, qué día '
        'y a qué hora (o qué código); nunca incluyen el texto del chat ni datos de salud. '
        'Solo tú ves tus avisos.',
        'Códigos de descuento: el personal de Marketing de Physio propone códigos a un '
        'especialista verificado, cada uno con su beneficio, su vigencia (del primer al último '
        'día, ambos incluidos) y, si aplica, a quién va dirigido (por ejemplo, "Primera '
        'consulta"). El especialista puede aceptarlo, rechazarlo o proponer cambios al '
        'beneficio, a la vigencia o a quién va dirigido, con una nota. Marketing puede aceptar '
        'esos cambios, rechazarlos o enviar otra propuesta. Las fechas propuestas deben empezar '
        'el mismo día o después y durar como máximo un año. Un código aceptado o rechazado ya no '
        'se negocia, y solo los códigos aceptados se pueden usar.',
        'Cada paso de la negociación (quién lo dio, cuándo, qué cambió y la nota) queda en un '
        'historial que solo ven el especialista y la cuenta de Marketing que creó el código; '
        'el Administrador de Physio puede consultarlo, sin cambiarlo, para moderar. '
        'La negociación no es un chat: no escribas datos de pacientes en las notas.',
        'Al confirmar una cita puedes escribir un código de forma opcional. Solo vale si es del '
        'mismo especialista, si él lo aceptó, si su vigencia ya empezó y si la fecha de la cita '
        'está dentro de su vigencia. Si vale, queda guardado en la cita y el beneficio se '
        'muestra al paciente y al especialista. Physio no cobra ni procesa pagos: el '
        'especialista aplica el beneficio directamente sobre el precio que el paciente le paga.',
        'Si una cita con código se reprograma a una fecha fuera de la vigencia del código, la '
        'pantalla de confirmar el cambio lo avisa antes y, si se confirma, el código se quita '
        'de la cita y su beneficio ya no aplica.',
        f'Para evitar que se adivinen, después de {MAX_INTENTOS_CODIGO} códigos no válidos en '
        'una hora ya no se aceptan más códigos en tu cuenta durante esa hora; puedes confirmar '
        'tu cita sin código.',
    )),
    Clausula('Chat y moderación', (
        'Chat: un paciente con sesión iniciada puede escribirle a un especialista verificado '
        'desde el botón "¡Escríbeme!" de su perfil; después de iniciar sesión regresa a la '
        'misma página. La conversación empieza con el primer mensaje del paciente y el '
        'especialista solo puede responder las conversaciones que ya existen. Solo las dos '
        'personas de la conversación pueden leerla y escribir en ella. Cada mensaje puede '
        f'tener hasta {MAX_MENSAJE} caracteres y cada persona puede enviar como máximo '
        f'{MAX_MENSAJES_POR_MINUTO} mensajes por minuto y {limites.MENSAJES_POR_DIA} al día. '
        'Si el especialista deja de estar '
        'verificado, la conversación se sigue viendo, pero no se pueden enviar mensajes nuevos.',
        'Los mensajes pueden contener datos de salud: comparte solo lo necesario. El chat no '
        'sustituye la consulta y no es para emergencias. El Administrador de Physio puede '
        'consultar los chats solo para moderar, por ejemplo para atender un reporte o una '
        'conducta que incumpla estos términos. Consultarlos no marca los mensajes como leídos '
        'ni avisa a los participantes. El personal de Soporte no tiene acceso a los chats.',
        'Revisión automática: al enviarse, cada mensaje se compara con una lista de palabras y '
        'frases de lenguaje sexual explícito u ofensivo. Si coincide, el mensaje se entrega '
        'normal y el Administrador recibe una alerta para revisar la conversación; ninguna de '
        'las dos personas ve que hubo una coincidencia. La alerta no incluye el texto del '
        'mensaje.',
        'Reportes: cualquier persona, con o sin cuenta, puede reportar un problema desde Ayuda. '
        'Cada reporte recibe un folio. El personal de Soporte lo revisa, lo atiende y, si hace '
        'falta, lo escala al Administrador. Puedes consultar el estado de tu reporte con tu '
        'cuenta o, sin cuenta, con el folio y el correo que diste.',
        'Reportar a un usuario: con sesión iniciada puedes reportar a un especialista desde el '
        'menú de su perfil, o a la otra persona de un chat desde la conversación; después de '
        'iniciar sesión regresas a la misma página. Eliges un motivo de la lista (acoso u '
        'ofensas, comportamiento inapropiado, información falsa en el perfil, spam o estafa, u '
        f'otro) y describes lo que pasó en hasta {MAX_DESCRIPCION_REPORTE} caracteres. '
        'Si quieres, puedes adjuntar hasta tres fotos JPG o PNG como evidencia (máximo 5 MB '
        'cada una); no adjuntes datos médicos ni de otras personas que no sean necesarios. '
        'Las fotos solo las ven el personal de Soporte y el Administrador, nunca la persona '
        'reportada. El reporte recibe un folio y lo atiende Soporte, que puede escalarlo al Administrador. '
        'Nadie puede reportarse a sí mismo. Puedes enviar como máximo '
        f'{MAX_REPORTES_POR_DIA} reportes al día y solo un reporte abierto a la vez sobre la '
        'misma persona.',
        'La persona reportada no recibe ningún aviso ni puede saber quién la reportó. Si '
        'reportas desde un chat, el reporte queda ligado a esa conversación para que el '
        'Administrador pueda revisarla; el personal de Soporte no ve los mensajes. Reportar de '
        'mala fe o para molestar a otra persona incumple estos términos.',
        'Moderación: si un contenido o una conducta incumple estos términos, Physio puede '
        'retirar el contenido, rechazar o regresar a pendiente la verificación de un '
        'especialista, y suspender o desactivar la cuenta.',
        'Si el Administrador revisa un reporte, puede ocultar el perfil de un especialista (no '
        'aparece en la búsqueda ni recibe citas nuevas, pero puede seguir entrando a su '
        'cuenta), suspender la cuenta (no puede iniciar sesión y se cancelan sus citas '
        'futuras), quitar la foto de perfil, o cerrar el reporte sin cambios. Siempre se '
        'anota el motivo, quién lo decidió y cuándo, y a la persona afectada se le envía un '
        'correo con ese motivo, sin decir quién reportó. Ocultar el perfil o suspender la '
        'cuenta se pueden revertir; quitar la foto no.',
        'El Administrador también puede quitar una foto de perfil que no cumpla estos '
        'términos aunque nadie la haya reportado. La foto se borra, el perfil muestra tus '
        'iniciales y queda anotado quién la quitó y cuándo (no se guarda una copia de la '
        'imagen). Te llega un aviso en tus notificaciones con el motivo (lenguaje o imagen '
        'ofensiva, no es una foto tuya, muestra datos personales u otro explicado por el '
        'Administrador). Puedes subir otra desde Mi perfil.',
    )),
    Clausula('Reseñas y comentarios', (
        'Cualquier persona, con o sin cuenta, puede ver las reseñas del perfil de un '
        'especialista. Escribir o comentar una reseña requiere iniciar sesión; después de '
        'iniciar sesión regresas a la misma página.',
        'Calificar: solo el paciente de una cita puede calificarla, solo cuando el especialista '
        'la marcó como "completada" y una sola vez por cita. La reseña lleva de 1 a 5 estrellas '
        f'y, si quieres, un comentario de hasta {MAX_RESENA} caracteres. Una vez enviada, no se '
        'puede editar.',
        'Comentar: solo puede comentar una reseña el paciente que tuvo una cita completada con '
        'ese mismo especialista y que no es el autor de la reseña. Cada paciente puede dejar un '
        f'comentario por reseña, de hasta {MAX_COMENTARIO_RESENA} caracteres.',
        f'Para evitar el spam, cada paciente puede publicar como máximo '
        f'{limites.RESENAS_POR_DIA} reseñas en 24 horas y {limites.COMENTARIOS_POR_HORA} '
        'comentarios por hora. Si llegas al límite, la aplicación te avisa y puedes '
        'intentarlo más tarde.',
        'Las reseñas y los comentarios son públicos y se muestran con tu nombre y la inicial de '
        'tu apellido, la fecha y las estrellas. Al calificar puedes marcar "Publicar sin mi '
        'nombre": tu reseña aparecerá como "Paciente de Physio" y el especialista tampoco verá '
        'tu nombre; el Administrador sí puede saber quién la escribió, para moderar. El perfil '
        'muestra el promedio y el número de reseñas, y el buscador puede ordenar a los '
        'especialistas por su calificación.',
        'Las reseñas deben basarse en una experiencia real y no deben incluir datos personales '
        'ni de salud de otras personas, insultos, contenido discriminatorio ni publicidad. Te '
        'recomendamos no escribir detalles de tu propia salud.',
        'Moderación: una reseña nunca se oculta por ser negativa. Solo el Administrador de '
        'Physio puede ocultar una reseña o un comentario, y solo por uno de estos motivos: '
        'lenguaje ofensivo, datos personales, spam o reseña falsa, o contenido ilegal. Physio '
        'guarda el motivo, quién la ocultó y cuándo. La reseña oculta no desaparece: en el '
        'perfil se muestra "Reseña ocultada por moderación" con el motivo, sin el texto ni el '
        'nombre. Su calificación sigue contando en el promedio, salvo que el motivo sea spam o '
        'reseña falsa.',
        'Si ocultan tu reseña, verás el motivo en Mis citas y podrás pedir una revisión desde '
        'Ayuda. El especialista no puede ocultar, editar ni borrar las reseñas que recibe.',
    )),
    Clausula('Datos personales y privacidad', (
        'Physio trata tus datos personales conforme a la Ley Federal de Protección de Datos '
        'Personales en Posesión de los Particulares y a su Política de privacidad (Aviso de '
        'privacidad integral), que forma parte de estos términos.',
        'Algunos datos que se generan al usar Physio pueden revelar tu estado de salud, como '
        'las citas que solicitas con un fisioterapeuta. Por eso, además de aceptar estos '
        'términos, al registrarte das tu consentimiento expreso para el tratamiento de tus '
        'datos personales sensibles en una casilla separada. Physio guarda la fecha y hora de '
        'ese consentimiento.',
    )),
    Clausula('Conducta de los usuarios', (
        'Al usar Physio te comprometes a no: dar datos falsos o hacerte pasar por otra persona; '
        'usar la cuenta de alguien más; acosar, amenazar o discriminar a otras personas; '
        'publicar datos personales o de salud de terceros; solicitar citas que no piensas '
        'atender o apartar horarios de forma abusiva; intentar saltarte los límites, los '
        'controles de seguridad o los permisos de la plataforma; extraer información de forma '
        'automatizada; ni subir archivos dañinos o imágenes que no te pertenezcan.',
        'El especialista se compromete además a ejercer solo dentro de lo que su cédula '
        'profesional le permite y a mantener actualizados su horario, su ubicación y sus '
        'precios.',
        'Si incumples estas reglas, Physio puede retirar tu contenido, cancelar tus citas '
        'pendientes y suspender o desactivar tu cuenta, sin perjuicio de las acciones legales '
        'que correspondan.',
    )),
    Clausula('Limitación de responsabilidad', (
        'Physio no es responsable del diagnóstico, tratamiento, resultados ni de cualquier daño '
        'que se derive de la atención que brinda un especialista, ni de los acuerdos de precio, '
        'pago o cancelación entre paciente y especialista, ni de que alguno de ellos no asista '
        'a una cita.',
        'Physio procura que la plataforma funcione de forma continua, pero puede tener '
        'interrupciones por mantenimiento o por fallas técnicas. Si detectas una falla, '
        'repórtala desde Ayuda.',
        'Nada de lo dispuesto en estos términos limita los derechos que te otorga la Ley '
        'Federal de Protección al Consumidor ni excluye la responsabilidad que legalmente '
        'corresponda a Physio por sus propios actos u omisiones.',
    )),
    Clausula('Modificaciones', (
        'Physio puede actualizar estos términos para reflejar cambios en la plataforma o en la '
        'ley. La versión vigente siempre está en esta página, con su fecha de última '
        'actualización.',
        'Antes de que un cambio importante entre en vigor, Physio lo avisará a las personas '
        'usuarias registradas por correo electrónico o mediante un aviso en la aplicación. Si '
        'no estás de acuerdo con el cambio, puedes eliminar tu cuenta en cualquier momento '
        'desde Mi cuenta.',
    )),
    Clausula('Contacto', (
        f'Responsable: {RESPONSABLE}. Domicilio: {DOMICILIO}. Correo electrónico: '
        f'{CORREO_PRIVACIDAD}. También puedes escribirnos desde la sección Ayuda de la '
        'aplicación.',
        'Ley aplicable y jurisdicción: estos términos se rigen por las leyes federales de los '
        'Estados Unidos Mexicanos. Para cualquier controversia, las partes se someten a los '
        f'tribunales competentes de {CIUDAD_JURISDICCION}, sin perjuicio de tu derecho a '
        'presentar una queja ante la Procuraduría Federal del Consumidor (PROFECO) y, en '
        'materia de datos personales, ante la Secretaría Anticorrupción y Buen Gobierno.',
    )),
]


# ===== Política de privacidad (Aviso de privacidad integral) =====

CLAUSULAS_PRIVACIDAD = [
    Clausula('Responsable de tus datos', (
        f'{RESPONSABLE}, con domicilio en {DOMICILIO}, es el responsable del tratamiento de tus '
        'datos personales en Physio, conforme a la Ley Federal de Protección de Datos '
        'Personales en Posesión de los Particulares (la "Ley").',
        f'Para cualquier asunto sobre tus datos personales, incluidos tus derechos ARCO y la '
        f'revocación de tu consentimiento, escribe a {CORREO_PRIVACIDAD}, donde te atiende la '
        'persona o el área de datos personales de Physio.',
        'Cada especialista es responsable, por su cuenta, de los datos que trate fuera de '
        'Physio para atenderte, por ejemplo en su consultorio o en su expediente clínico.',
    )),
    Clausula('Datos que recabamos', (
        'De todas las personas usuarias: correo electrónico, nombre y apellidos, nombre de '
        'usuario, contraseña (se guarda cifrada; nadie en Physio puede leerla) y la fecha y '
        'hora en que aceptaste los Términos y condiciones y el tratamiento de tus datos '
        'sensibles.',
        'De los especialistas, además: teléfono, especialidad, estado, ciudad, municipio y '
        'dirección del consultorio; y, si decide agregarlos, precios por sesión, fecha de '
        'nacimiento, credenciales, trayectoria y foto de perfil. Para verificarlo: número de '
        'cédula profesional y fotos de su título y de su cédula. También se guarda su horario '
        'de atención, el estado de su verificación y, si se rechaza, el motivo.',
        'De las citas: paciente, especialista, fecha y hora, estado (solicitada, confirmada, '
        'rechazada, cancelada o completada), si se reprogramó, la hora anterior y quién la '
        'cambió, y, si escribiste uno válido, el código de descuento que se aplicó.',
        'De los códigos de descuento: el código, el beneficio, a quién va dirigido, la '
        'vigencia, el especialista al que se propuso, la cuenta de Marketing que lo creó, su '
        'estado (propuesto, contrapropuesta, aceptado o rechazado) y cuándo se aceptó o '
        'rechazó, y en qué citas se usó. De su negociación: cada paso, con quién lo dio, '
        'cuándo, los términos propuestos, qué cambió y la nota que se escribió. Los códigos y su '
        'historial no guardan datos del paciente.',
        'De las reseñas: la cita calificada, las estrellas (de 1 a 5), el comentario si lo '
        'escribes, si pediste publicarla sin tu nombre, la fecha y, si se ocultó, el motivo, '
        'quién la ocultó y cuándo. De los comentarios a una reseña: quién lo escribió, el '
        'texto, la fecha y, si se ocultó, el motivo, quién y cuándo.',
        'Del chat: quiénes participan en cada conversación (el paciente y el especialista), la '
        'fecha en que empezó y, de cada mensaje, quién lo escribió, el texto, la fecha y hora y '
        'si la otra persona ya lo leyó. De las alertas por palabras marcadas: la conversación, '
        'la palabra o frase de la lista que coincidió, cuántos mensajes de esa conversación '
        'coincidieron, cuándo y, cuando el Administrador la revisa, quién y cuándo. No se '
        'guarda una copia del mensaje.',
        'De los avisos de la aplicación (notificaciones): para quién es, de qué tipo, el texto '
        'del aviso (nombres, fecha y hora de la cita o el código; en los de reportes e '
        'incidencias, solo el folio, el tipo y, en un reporte de usuario, el motivo; en el de '
        'foto de perfil retirada, el motivo que eligió o escribió el Administrador), si ya lo '
        'leíste, cuándo se creó y de qué cita, conversación, código o incidencia habla. De cada '
        'incidencia, además, qué cuenta de Soporte la escaló al administrador. De cada cita, además, para qué fecha '
        'y hora ya se envió el recordatorio por correo.',
        'De los reportes enviados desde Ayuda: correo de contacto, descripción del problema, '
        'hasta tres imágenes, el folio, tu cuenta si enviaste el reporte con sesión iniciada, '
        'y las notas que agregan Soporte y el Administrador al atenderlo. Quien envió el reporte '
        'puede ver su estado (no las notas internas) con su cuenta o con el folio y el correo.',
        'De los reportes a un usuario, además: quién reporta, a quién se reporta, el motivo, '
        'desde dónde se reportó (perfil o chat) y, si fue desde un chat, a qué conversación se '
        'refiere, y las fotos de evidencia que adjuntes (se guardan cifradas en una carpeta '
        'privada con un nombre aleatorio, sin los metadatos de la foto como la ubicación, y '
        'solo las ven Soporte y el Administrador).',
        'De las medidas del Administrador sobre un reporte (ocultar el perfil, suspender la '
        'cuenta, quitar la foto o no hacer nada): qué se decidió, el motivo escrito por el '
        'Administrador, quién lo decidió, cuándo, cuántas citas se cancelaron y, si se revirtió, '
        'quién y cuándo. Ese motivo se envía también por correo a la persona afectada. El '
        'registro no guarda quién reportó. Si se elimina la cuenta de la persona afectada, '
        'el registro se conserva sin ligarse a ella.',
        'Del registro de auditoría del Administrador: cada vez que el Administrador consulta '
        'una conversación del chat, oculta o muestra una reseña o un comentario, aprueba, '
        'rechaza o devuelve a pendiente una verificación, aplica o revierte una medida sobre '
        'una cuenta o borra algo desde el panel, se anota quién lo hizo, qué hizo, sobre qué '
        'objeto (su tipo y su número) y cuándo. Ese registro no guarda el texto de los '
        'mensajes, el motivo escrito ni datos de salud, y no se puede modificar ni borrar '
        'desde la aplicación.',
        'Datos técnicos: dirección IP y datos del navegador en los registros de inicio de '
        'sesión, contadores temporales por dirección IP o por cuenta para limitar intentos (por '
        'ejemplo, de códigos de descuento no válidos), un registro de seguridad con la fecha y '
        'hora, la dirección IP y el número de tu cuenta en eventos como un inicio de sesión '
        'fallido, un bloqueo por intentos o una petición rechazada (sin contraseñas ni lo que '
        'escribiste), y las cookies '
        'necesarias para mantener tu sesión y proteger los formularios. Al iniciar sesión, tu '
        'navegador guarda además una cookie de "dispositivo conocido" (firmada, con una huella '
        'cifrada de tu usuario, no tu usuario ni tu contraseña) durante '
        f'{espera_login.DISPOSITIVO_DIAS} días: si alguien hace muchos intentos fallidos con tu '
        'usuario, a ti no te hace esperar entre intentos. Puedes borrarla desde tu navegador. '
        'Physio no usa cookies de publicidad ni de analítica.',
        'Physio no te pide diagnósticos, estudios médicos ni tu expediente clínico.',
    )),
    Clausula('Datos sensibles de salud', (
        'La Ley considera sensibles los datos que pueden revelar tu estado de salud. En Physio '
        'pueden ser sensibles: las citas que solicitas con un fisioterapeuta y su historial, lo '
        'que escribas sobre tu salud en un reporte de Ayuda, y tus reseñas y comentarios, que '
        'son públicos y revelan que fuiste paciente de ese especialista. También pueden serlo '
        'los mensajes del chat, que solo ven las dos personas de la conversación y, para '
        'moderar, el Administrador; cada vez que el Administrador abre una conversación '
        'queda anotado en su registro de auditoría (sin copiar los mensajes).',
        'Los avisos de la aplicación y el recordatorio por correo revelan que tienes una cita '
        'con un especialista, por eso solo incluyen nombres, fecha y hora: nunca el motivo de '
        'la consulta, la especialidad, el texto del chat ni otros datos de salud.',
        'Para tratar estos datos necesitamos tu consentimiento expreso y por escrito. Lo das '
        'al registrarte, marcando la casilla "Acepto el tratamiento de mis datos personales '
        'sensibles (de salud) conforme al Aviso de privacidad", que es distinta de la de los '
        'Términos y condiciones. Physio guarda la fecha y hora en que la marcaste, vinculada a '
        'tu cuenta protegida con contraseña.',
        'Te recomendamos compartir solo la información de salud necesaria y, sobre todo, '
        'tratar tu diagnóstico y tu tratamiento directamente con tu especialista.',
    )),
    Clausula('Para qué usamos tus datos', (
        'Finalidades necesarias para el servicio: crear y administrar tu cuenta; identificarte '
        'al iniciar sesión; mostrar el perfil público de los especialistas verificados; '
        'verificar a los especialistas; permitirte solicitar, reprogramar, cancelar y dar '
        'seguimiento a tus citas, y dar a conocer al especialista que elijas tu nombre y los '
        'datos de la cita; aplicar a tu cita el código de descuento que escribas y mostrar su '
        'beneficio a ti y al especialista; permitirte conversar por chat con un especialista y entregarle tus '
        'mensajes; publicar las reseñas y comentarios que escribas y calcular el '
        'promedio de cada especialista; avisarte dentro de la aplicación de los cambios en tus '
        'citas, tus mensajes nuevos, tu verificación y tus códigos de descuento; enviarte por '
        'correo un recordatorio un día antes de cada cita confirmada; '
        'enviarte por correo tu usuario o el enlace para recuperar tu '
        'contraseña cuando lo pidas; atender tus reportes de Ayuda; proteger la plataforma '
        'contra accesos indebidos y abusos; moderar el contenido, y cumplir obligaciones '
        'legales y requerimientos de autoridad.',
        'Finalidad que requiere tu consentimiento expreso: tratar tus datos personales '
        'sensibles (de salud) para las finalidades anteriores. Sin ese consentimiento no '
        'podemos gestionar tus citas, por lo que es obligatorio para crear una cuenta.',
        'Physio no usa tus datos para publicidad, mercadotecnia, perfilamiento ni los vende. '
        'Los códigos de descuento no usan tus datos: Marketing los crea para un especialista y '
        'solo ve en cuántas citas solicitadas, confirmadas o completadas se usó cada uno, nunca '
        'quién lo usó. Si en el futuro Physio '
        'quisiera usar tus datos para una finalidad distinta, te pedirá antes un nuevo '
        'consentimiento.',
    )),
    Clausula('Documentos de especialistas', (
        'El número de cédula y las fotos del título y de la cédula que envía un especialista se '
        'usan solo para verificarlo.',
        'Las fotos se revisan al subirlas (solo se aceptan imágenes JPG o PNG reales de hasta '
        '5 MB), se vuelven a guardar sin metadatos, como la ubicación GPS de la foto, con un '
        'nombre aleatorio y en una carpeta privada que no es accesible desde internet. Además, '
        'las fotos del título y de la cédula se guardan cifradas en el disco: quien copiara '
        'los archivos sin la clave de cifrado, que se guarda aparte del sitio, no podría verlas. '
        'Solo las pueden ver el propio especialista y el Administrador de Physio, a través de '
        'una pantalla que revisa permisos y las descifra únicamente en ese momento. El '
        'personal de Soporte no tiene acceso a ellas.',
        'Las solicitudes de verificación y sus fotos se conservan mientras exista la cuenta '
        'del especialista y se borran, junto con los archivos, al eliminar la cuenta.',
    )),
    Clausula('Con quién compartimos tus datos', (
        'Dentro de Physio, cada quien ve solo lo necesario: el especialista ve el nombre de los '
        'pacientes que le solicitan cita y los datos de esas citas, y el nombre y los mensajes '
        'de los pacientes que le escriben por chat; el paciente ve el nombre del especialista '
        'con el que conversa; el personal de Soporte ve '
        'los reportes de Ayuda (con su correo de contacto y sus imágenes) y, en los reportes a '
        'un usuario, quién reporta, a quién y el motivo, pero no los chats ni '
        'los documentos de verificación; el Administrador puede consultar la información de la '
        'plataforma para verificar especialistas, atender reportes escalados y moderar, incluidos '
        'los chats. Consultar un chat no marca los mensajes como leídos ni avisa a los '
        'participantes. La persona reportada no ve los reportes en su contra ni quién los '
        'envió. El personal de Marketing solo tiene acceso a los códigos de descuento que crea, '
        'al nombre y la especialidad del especialista al que los propone y al número de veces '
        'que se usó cada código; no ve pacientes, citas, chats ni documentos de verificación. '
        'El historial de la negociación de un código, con sus notas, solo lo ven el '
        'especialista dueño del código y la cuenta de Marketing que lo creó; el Administrador '
        'puede consultarlo en modo de solo lectura para moderar. El paciente y el '
        'especialista ven el código, el beneficio y a quién va dirigido en su cita.',
        'Tus avisos de la aplicación solo los ves tú; el Administrador puede consultarlos en '
        'modo de solo lectura, sin marcarlos como leídos. El aviso que recibe la otra persona '
        'de una cita, de un mensaje o de un código lleva tu nombre, igual que en su pantalla '
        'de citas, chat o promociones. El Administrador recibe avisos en el panel interno '
        'cuando un especialista envía sus documentos de verificación (con el nombre del '
        'especialista) y cuando Soporte le escala una incidencia o un reporte de usuario '
        '(solo con el folio y, en un reporte, el motivo); esos avisos nunca incluyen la '
        'descripción del reporte, datos de salud ni mensajes del chat.',
        'Cualquier persona, con o sin cuenta, puede ver el perfil público de un especialista '
        'verificado: nombre, foto, especialidad, ubicación y dirección del consultorio, '
        'precios, edad (si registró su fecha de nacimiento), credenciales, trayectoria, horario '
        'disponible y, solo si él lo activa, su teléfono. El correo electrónico nunca se '
        'muestra. Los pacientes no tienen perfil público.',
        'Reseñas y comentarios: cualquier persona, con o sin cuenta, puede ver las reseñas y '
        'comentarios de un especialista, con el nombre y la inicial del apellido de quien los '
        'escribió (o "Paciente de Physio" si la reseña se publicó sin nombre), la fecha y las '
        'estrellas. Nunca se muestran tu apellido completo, tu usuario ni tu correo. De una '
        'reseña oculta solo se muestra que fue ocultada y el motivo. El especialista ve las '
        'reseñas que recibe igual que el público. El Administrador puede verlas todas, '
        'incluidos el texto de las ocultas y el autor de las publicadas sin nombre.',
        'Transferencias: Physio no vende ni renta tus datos. Al solicitar una cita, tu nombre y '
        'los datos de la cita se comunican al especialista que elegiste, porque es necesario '
        'para el servicio que pediste. También podemos comunicar datos a autoridades cuando una '
        'ley o una orden fundada y motivada lo exija. Fuera de estos casos, no transferimos tus '
        'datos sin tu consentimiento.',
        'Servicios de terceros: las páginas cargan la tipografía desde Google Fonts, por lo que '
        'tu navegador comparte con Google tu dirección IP y datos del navegador. El enlace '
        '"Ver en Maps" del perfil de un especialista abre Google Maps solo si lo pulsas. Los '
        'correos de Physio (recuperar contraseña o usuario, recordatorios de citas y avisos de '
        'moderación) se envían por el servicio de correo de Google (Gmail), que recibe tu '
        'dirección de correo y el contenido del mensaje solo para entregarlo. La aplicación '
        'puede publicarse por un túnel de Cloudflare, que transporta las visitas cifradas '
        '(https) hasta Physio y conoce tu dirección IP. Los '
        'proveedores de alojamiento, de túnel y de envío de correo que Physio use tratarán los '
        'datos solo por cuenta de Physio y conforme a este aviso.',
        'Cómo limitar el uso o la divulgación de tus datos: el especialista decide si muestra '
        'su teléfono y si agrega foto, fecha de nacimiento, credenciales o trayectoria; puedes '
        f'cambiar tus datos en Mi cuenta, y puedes escribir a {CORREO_PRIVACIDAD} para pedir '
        'que limitemos un uso determinado.',
    )),
    Clausula('Tus derechos ARCO', (
        'Tienes derecho a Acceder a tus datos, Rectificarlos si son inexactos o están '
        'incompletos, Cancelarlos y Oponerte a su tratamiento por causa legítima.',
        'Muchos los puedes ejercer tú mismo: ves y corriges tus datos en Mi cuenta (y, si eres '
        'especialista, en Mi perfil), y puedes eliminar tu cuenta desde Mi cuenta.',
        f'Para cualquier otra solicitud escribe a {CORREO_PRIVACIDAD} con: tu nombre y un '
        'medio para responderte; un documento que acredite tu identidad o, en su caso, la de '
        'tu representante; la descripción clara de los datos y del derecho que quieres '
        'ejercer; y cualquier dato que nos ayude a localizarlos. Si pides una rectificación, '
        'indica el cambio y adjunta lo que lo respalde.',
        'Te responderemos en un plazo máximo de 20 días hábiles desde que recibamos tu '
        'solicitud. Si procede, la haremos efectiva dentro de los 15 días hábiles siguientes a '
        'nuestra respuesta. Ambos plazos se pueden ampliar una sola vez por un periodo igual '
        'cuando el caso lo justifique. El trámite es gratuito; solo se podrían cobrar los '
        'costos de reproducción o envío.',
        'Podemos negar la solicitud, total o parcialmente, solo en los casos que prevé la Ley, '
        'y siempre te explicaremos el motivo. Si no estás conforme con la respuesta o no la '
        'recibes, puedes iniciar un procedimiento de protección de derechos ante la Secretaría '
        'Anticorrupción y Buen Gobierno dentro de los 15 días hábiles siguientes a la '
        'respuesta o al vencimiento del plazo para darla.',
    )),
    Clausula('Cómo retirar tu consentimiento', (
        'Puedes revocar en cualquier momento tu consentimiento para el tratamiento de tus '
        'datos, incluidos los sensibles. La revocación no tiene efectos retroactivos.',
        f'Para revocarlo, escribe a {CORREO_PRIVACIDAD} con los mismos datos que para una '
        'solicitud ARCO, o elimina tu cuenta desde Mi cuenta. Atenderemos tu solicitud en los '
        'mismos plazos que una solicitud ARCO.',
        'Como el tratamiento de tus datos sensibles es necesario para gestionar tus citas, si '
        'revocas ese consentimiento no podremos seguir prestándote el servicio de citas.',
    )),
    Clausula('Cuánto tiempo guardamos tus datos', (
        'Guardamos tus datos mientras tengas una cuenta en Physio.',
        'Al eliminar tu cuenta se borran de inmediato tu cuenta, tu perfil y tu foto, tus '
        'documentos de verificación y sus archivos, tu horario, tus citas, las reseñas de esas '
        'citas, tus comentarios y tus conversaciones del chat con todos sus mensajes. Las citas '
        'y las conversaciones se borran también para la otra parte: si un '
        'especialista elimina su cuenta, sus pacientes dejan de ver esas citas y esos chats, y '
        'se borran las reseñas que recibió; si un paciente elimina su cuenta, se borran sus '
        'reseñas y el especialista deja de ver esos chats. Si un especialista elimina su '
        'cuenta, también se borran sus códigos de descuento y el historial de su negociación.',
        'Los avisos de la aplicación se guardan mientras exista tu cuenta y se borran con '
        'ella. También se borran, para ti y para la otra persona, cuando se borra la cita, la '
        'conversación o el código del que hablan.',
        'Mientras existan las dos cuentas, los mensajes del chat se conservan para que ambas '
        'personas puedan consultarlos.',
        'Las reseñas y comentarios ocultos por el Administrador se conservan, sin mostrar su '
        'texto, mientras exista la cuenta, para poder atender una solicitud de revisión.',
        'Se conservan después de eliminar la cuenta, sin vínculo con ella: los reportes que '
        'hayas enviado desde Ayuda o contra un usuario (con su correo de contacto, descripción '
        'e imágenes), los reportes en tu contra (sin tu cuenta ligada), los '
        'registros técnicos de inicio de sesión, el historial de cambios del panel de '
        'administración y el registro de auditoría del Administrador (que solo guarda el tipo '
        'y el número del objeto, no a quién pertenecía). Los contadores temporales por dirección IP, '
        'por cuenta o por correo (este último guarda solo una huella cifrada del correo, no el '
        'correo) se borran solos en una hora. El registro de seguridad se va reemplazando solo: se conservan '
        'sus archivos más recientes, hasta un tamaño fijo. Los respaldos se borran solos '
        'después de dos semanas.',
        'Los datos que se conservan solo se usan para atender reportes, para la seguridad de '
        'la plataforma y para cumplir obligaciones legales, y se suprimirán cuando dejen de ser '
        'necesarios para esas finalidades.',
    )),
    Clausula('Medidas de seguridad', (
        'Physio aplica medidas administrativas, técnicas y físicas para proteger tus datos, '
        'entre ellas:',
        'Contraseñas guardadas cifradas con un algoritmo diseñado para ser lento de adivinar; '
        'bloqueo temporal después de varios intentos fallidos de inicio de sesión desde la '
        'misma conexión, y una espera creciente (de hasta un minuto) entre intentos con el '
        'mismo usuario desde otras conexiones; límites de '
        'intentos por conexión al iniciar sesión y al crear una cuenta; límites de '
        'intentos en recuperar contraseña, recuperar usuario y reportes de Ayuda, de mensajes '
        'por minuto y por día en el chat, de reportes a usuarios por día, de reseñas, '
        'comentarios, reportes de Ayuda y envíos de documentos por cuenta, de correos de '
        'recuperación por dirección de correo y de códigos de descuento no '
        'válidos por hora; enlaces para restablecer la contraseña que caducan en una hora y '
        'sirven una sola vez; cierre '
        f'automático de la sesión tras {MINUTOS_SESION} minutos sin actividad; y protección de '
        'los formularios contra envíos desde otros sitios.',
        'Las imágenes que subes (foto de perfil, título, cédula y evidencias) se revisan por su '
        'contenido y se vuelven a guardar como una imagen nueva, de tamaño limitado, sin '
        'metadatos: así se borran datos escondidos como la ubicación GPS de la foto o el modelo '
        'del celular.',
        'Cada pantalla que muestra o cambia una cita, un chat, un documento, un perfil, una '
        'reseña, un aviso o un reporte revisa que te pertenezca o que tengas permiso para verlo. Los '
        'textos de las reseñas, los comentarios y los mensajes del chat se muestran siempre '
        'como texto, sin interpretar código, y el navegador solo ejecuta código del propio '
        'sitio de Physio. Los documentos de '
        'verificación, las fotos de perfil y las imágenes de los reportes se guardan en una '
        'carpeta privada, con nombre aleatorio y sin metadatos, y solo se muestran a quien '
        'tiene permiso; las fotos del título y de la cédula y las imágenes de los reportes, '
        'además, se guardan cifradas en el disco y solo se descifran al mostrarlas; si la '
        'clave de cifrado pudiera estar comprometida, se cambia y todo se vuelve a cifrar '
        'con la nueva. Las '
        'imágenes de los reportes solo las ven Soporte y el Administrador.',
        'El panel de administración está en una dirección privada, solo entra el personal '
        'autorizado y, además de la contraseña, pide un código de una aplicación de '
        'autenticación (verificación en dos pasos). Se guarda un registro de seguridad de los '
        'intentos de acceso y de los cambios del Administrador, y se hacen respaldos '
        'periódicos de la información; en los respaldos, los documentos y las imágenes '
        'siguen cifrados. Las personas que tratan datos en Physio deben guardar '
        'confidencialidad, incluso después de terminar su relación con Physio.',
        'Si ocurre una vulneración de seguridad que afecte de forma significativa tus derechos, '
        'te lo informaremos de inmediato para que puedas tomar medidas.',
    )),
    Clausula('Cambios a este aviso', (
        'Podemos actualizar este aviso por cambios en la Ley, en la plataforma o en la forma en '
        'que tratamos tus datos. La versión vigente siempre está en esta página, con su fecha '
        'de última actualización.',
        'Te avisaremos de los cambios por correo electrónico o mediante un aviso en la '
        'aplicación antes de que entren en vigor. Si un cambio implica una finalidad nueva que '
        'requiera tu consentimiento, te lo pediremos de nuevo.',
    )),
    Clausula('Contacto', (
        f'Responsable: {RESPONSABLE}. Domicilio: {DOMICILIO}. Correo de privacidad: '
        f'{CORREO_PRIVACIDAD}.',
        'Si consideras que tu derecho a la protección de datos personales fue vulnerado, '
        'puedes acudir a la Secretaría Anticorrupción y Buen Gobierno, autoridad encargada de '
        'aplicar la Ley.',
    )),
]
