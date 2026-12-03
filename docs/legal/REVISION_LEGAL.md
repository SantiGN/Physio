# Revisión legal: Términos y condiciones y Política de privacidad de Physio

Documento para el abogado que revisará los textos antes de publicar la app.

- **Textos revisados:** `usuarios/legal.py` (se muestran en `/terminos/` y `/privacidad/`).
- **Fecha de los textos:** 2 de diciembre de 2026 (el 2 de diciembre se agregó que el Administrador puede quitar una foto de perfil sin reporte; antes se agregaron las reseñas y comentarios, el chat, el reporte de usuarios, los códigos de descuento y el rol de Marketing, las notificaciones dentro de la app y el recordatorio de citas por correo y, por último, el cifrado de las imágenes de los reportes, la verificación en dos pasos del Administrador, el registro de seguridad y los respaldos. En chore/seguridad-3 se agregaron el envío real por Gmail, el túnel de Cloudflare, los límites anti-spam por cuenta y por correo, y la limpieza de metadatos de las imágenes).
- **Qué es este documento:** por cada sección, en qué artículo se basa, qué hace la app hoy (revisado en el código) y qué falta decidir. **No es una opinión legal.** Lo escribió el equipo de desarrollo para facilitar la revisión.

## Fuentes oficiales consultadas

| Ley | Fuente (Cámara de Diputados) | Estado verificado |
|---|---|---|
| Ley Federal de Protección de Datos Personales en Posesión de los Particulares (LFPDPPP) | <https://www.diputados.gob.mx/LeyesBiblio/pdf/LFPDPPP.pdf> | Nueva ley publicada en el DOF el 20-03-2025. Transitorio Primero del decreto: entra en vigor al día siguiente de su publicación (21-03-2025). Última reforma DOF 14-11-2025 (art. 4, supletoriedad). Autoridad: art. 2, fr. XV, "Secretaría Anticorrupción y Buen Gobierno". |
| Ley Federal de Protección al Consumidor (LFPC) | <https://www.diputados.gob.mx/LeyesBiblio/pdf/LFPC.pdf> | Última reforma DOF 12-12-2025 (adiciona fr. VIII y IX al art. 76 Bis). |

Ficha con el historial de reformas: <https://www.diputados.gob.mx/LeyesBiblio/ref/lfpdppp.htm> y <https://www.diputados.gob.mx/LeyesBiblio/ref/lfpc.htm>.

**No verificado en fuente oficial (pendiente):**

- Si sigue aplicando el Reglamento de la LFPDPPP de 2011, o si ya hay uno nuevo. El art. 2, fr. XIII menciona un "Reglamento". El transitorio Décimo Segundo da 90 días para adecuar los reglamentos. No encontramos el texto vigente.
- Lineamientos del aviso de privacidad emitidos por la Secretaría, si existen.
- NOM-004-SSA3-2012 (expediente clínico) y Ley General de Salud. No las revisamos porque Physio no lleva expediente clínico. Confirmar que no le aplican.

## Datos que faltan (marcadores visibles en la página)

| Marcador | Dónde aparece |
|---|---|
| `[Nombre o razón social del responsable]` | Términos 1 y 12; Privacidad 1 y 12 |
| `[Domicilio]` | Términos 1 y 12; Privacidad 1 y 12 |
| `[Correo de privacidad]` | Términos 12; Privacidad 1, 6, 7, 8 y 12 |
| `[Ciudad de jurisdicción]` | Términos 12 |

Se cambian en un solo lugar: las constantes `RESPONSABLE`, `DOMICILIO`, `CORREO_PRIVACIDAD` y `CIUDAD_JURISDICCION` de `usuarios/legal.py`.

## Funciones que todavía no existen en la app

El encargo pedía describir el chat, las reseñas, los códigos de descuento, el reporte de usuarios y el rol de Marketing. **Hoy todas existen** (ver Términos, secciones 5, 6 y 7, y Privacidad, secciones 2, 4, 6, 9 y 10). Ya no hay menciones de "todavía no disponible" en los textos.

- **Códigos de descuento (RF-19, RF-20):** modelo `CodigoDescuento` y `Cita.codigo` (llave foránea). Reglas en `usuarios/promociones.py`.
- **Rol de Marketing:** `Usuario.Rol.MARKETING`. Lo asigna el administrador desde el panel.

---

## Política de privacidad (Aviso de privacidad integral)

### Requisitos generales del aviso

- **Base legal:** arts. 14, 15 (contenido mínimo, fr. I a VI) y 16 (modalidades integral y simplificada) LFPDPPP.
- **En la app:** las 12 secciones cubren las fr. I a VI del art. 15. Además incluyen la revocación (art. 7, último párrafo) y la cláusula de transferencias (art. 35).
- **Pendiente:**
  - El art. 16, fr. II pide entregar el **aviso simplificado** cuando los datos se obtienen por medios electrónicos. Debe contener las fr. I a IV del art. 15 y el sitio del aviso integral.
  - Hoy el registro solo enlaza al aviso integral. ¿Hace falta un aviso simplificado junto al formulario de registro?

### 1. Responsable de tus datos

- **Base legal:** art. 15, fr. I; art. 29 (designar persona o departamento de datos personales).
- **En la app:** no hay datos del responsable; se usan marcadores.
- **Pendiente:**
  - Razón social, domicilio y correo.
  - Nombre de la persona o área de datos personales (art. 29).
  - ¿Es correcto decir que cada especialista es responsable independiente de los datos que trate en su consulta?

### 2. Datos que recabamos

- **Base legal:** art. 15, fr. II.
- **En la app:**
  - **Modelo `Usuario`:** correo, nombre, apellidos, usuario, contraseña con hash PBKDF2, teléfono, `terminos_aceptados_en` y `datos_sensibles_aceptados_en`.
  - **Modelo `PerfilEspecialista`:** especialidad, estado, ciudad, municipio, dirección, precios, fecha de nacimiento, credenciales, trayectoria, foto, estado de verificación y motivo de rechazo.
  - **Modelo `SolicitudVerificacion`:** número de cédula y fotos del título y de la cédula.
  - **Modelo `HorarioAtencion`.**
  - **Modelo `Cita`:** paciente, especialista, fecha y hora, estado, hora anterior, quién reprogramó y `codigo` (el código de descuento aplicado, si hubo).
  - **Modelo `CodigoDescuento`:** código (único, en mayúsculas), beneficio (texto de hasta 150 caracteres), `dirigido_a` (opcional, hasta 80), vigencia de inicio y fin, estado (propuesto, contrapropuesta, aceptado o rechazado), especialista, `creado_por` (cuenta de Marketing), fecha de creación y `fecha_respuesta`. No guarda datos de pacientes.
  - **Modelo `PropuestaCodigo` (historial de la negociación):** código, autor (Marketing o el especialista; `SET_NULL` si se borra su cuenta), tipo de paso, términos de ese paso, `cambios` (texto que arma el servidor) y `nota` (texto libre de hasta 300 caracteres). Solo se agregan renglones; nadie los edita.
  - **Contador de códigos no válidos:** en la caché, por cuenta (no por IP), de 1 hora.
  - **Modelos `Incidencia` e `ImagenIncidencia`:** correo de contacto, descripción, hasta 3 imágenes, reportante, notas.
  - **Reportes de usuario (misma tabla `Incidencia`, tipo "reporte de usuario"):** además, `usuario_reportado`, `motivo_reporte` (lista cerrada), `origen_reporte` (perfil o chat) y `conversacion` (si se reportó desde un chat).
  - **Modelo `Resena`:** cita (única: una reseña por cita), calificación de 1 a 5, comentario opcional de hasta 500 caracteres, `anonima` ("Publicar sin mi nombre"), fecha, `visible`, y al ocultarla: `motivo_oculta`, `oculta_por` y `oculta_en`.
  - **Modelo `ComentarioResena`:** reseña, paciente, comentario de hasta 300 caracteres, fecha, `visible` y los mismos tres campos de moderación. Uno por paciente por reseña (restricción única).
  - **Modelo `Conversacion`:** paciente, especialista y fecha de creación. Una sola por pareja (restricción única).
  - **Modelo `Mensaje`:** conversación, remitente, texto de 1 a 1000 caracteres, fecha y hora, y `leido`.
  - **Modelo `Notificacion` (RF-12):** `usuario` (para quién es), `tipo` (lista cerrada), `mensaje` (texto que arma el servidor, hasta 400 caracteres), `leida`, `fecha_creacion` y, opcionales, `cita`, `conversacion`, `codigo`, `solicitud` e `incidencia` (de qué habla; `solicitud` solo en los avisos del panel del Administrador, e `incidencia` también en los avisos de Soporte y de quien envió el reporte). El texto solo lleva nombres, fecha y hora de la cita o el código: nunca el texto del chat, el motivo de un rechazo, la especialidad ni datos de salud (`usuarios/notificaciones.py`).
  - **`Cita.recordatorio_paciente_para` y `Cita.recordatorio_especialista_para`:** por separado para cada persona, la fecha y hora de la cita para la que ya se le envió el recordatorio por correo (evita enviárselo dos veces; si a una le falla, solo a ella se le reintenta).
  - **Modelo `RegistroAuditoria` (RNF-11):** bitácora del Administrador: `admin` (`SET_NULL`), `admin_usuario` (su nombre de usuario como texto, para que el registro siga siendo legible si se borra la cuenta), `accion` (lista cerrada: consultar chat, ocultar, mostrar, borrar, aprobar, rechazar, volver a pendiente, ocultar perfil, suspender, quitar foto, cerrar reporte sin cambios y las dos reversiones), `tipo_objeto`, `objeto_id` (número, sin llave foránea) y `fecha_hora`. Solo se inserta: `save()` de uno existente, `delete()` y `update()`/`delete()` en bloque dan error, y en el panel es de solo lectura y solo para el Administrador. **No guarda** texto de mensajes, motivos escritos ni datos de salud. Se anota dentro de la misma transacción que la acción (`usuarios/auditoria.py`). Cubre: abrir una conversación en el panel, ocultar o mostrar reseñas y comentarios, aprobar, rechazar o volver a pendiente una verificación, las medidas sobre un reporte y su reversión, suspender o reactivar una cuenta desde Usuarios y lo que se borra desde el panel (usuarios, perfiles, horarios e incidencias). Un borrado de la cuenta por su dueño no es acción del administrador y no se anota.
  - **Seguimiento de reportes:** quien reportó ve el estado (nunca las notas) en "Mis reportes" (con sesión) o con folio + correo (sin sesión, con límite de 5 consultas por hora por IP y el mismo aviso si no coincide).
  - **django-axes:** guarda los intentos de inicio de sesión con IP, navegador y usuario. Por defecto también guarda los accesos correctos.
  - **Registro de seguridad (`usuarios/registro_seguridad.py`, archivo `registros/seguridad.log`, fuera de git):** fecha y hora, tipo de evento, IP y número de cuenta (id) en: inicio de sesión fallido o correcto, cierre de sesión, bloqueo de axes, respuestas 400, 403, 413 y 429 (método y ruta, **sin** lo que va después de `?`), error al descifrar un archivo (su nombre aleatorio), cambios del panel (tipo y número del objeto, **sin** `object_repr`, que puede traer un nombre) y eventos del doble factor. Si se intenta entrar con un usuario que no existe, se guarda una huella SHA-256 de 12 caracteres, no el texto. **No guarda** contraseñas, códigos, claves, correos, nombres ni lo que la persona escribió. Rota a los 5 MB y conserva 10 archivos.
  - **Modelos `DobleFactor` y `CodigoRespaldo` (solo cuentas de staff):** la semilla de la app de autenticación, **cifrada** con `DOCUMENTOS_CLAVE`; el último periodo de 30 s usado (para que un código no sirva dos veces); la fecha de activación; y la huella SHA-256 de 10 códigos de respaldo con la fecha en que se usó cada uno. Pacientes y especialistas no tienen estos datos.
  - **Respaldos (`python manage.py respaldar`):** copia de la base (`mysqldump`) y de la carpeta privada en una carpeta fuera del proyecto, con fecha. Se borran solos a los 14 días (configurable). Los documentos y las imágenes de reportes van cifrados; la clave no se copia.
  - **Caché:** contadores por IP de 1 hora.
  - **Cookies:** las de sesión y CSRF, y desde chore/seguridad-3 `physio_dispositivo` ("dispositivo conocido", `usuarios/espera_login.py`): se crea al iniciar sesión, dura 180 días, va firmada con `SECRET_KEY`, es `HttpOnly`, `SameSite=Lax` y `Secure` igual que la de sesión, y solo guarda la huella SHA-256 recortada (12 caracteres) de hasta 5 usuarios que entraron en ese navegador. Sirve para que la espera creciente por usuario no le aplique a su dueño. Se describe en "Datos técnicos" del aviso.
  - **Pendiente (cookies):** ¿la cookie de dispositivo conocido es estrictamente necesaria (seguridad de la cuenta) o requiere aviso/consentimiento aparte? Hoy se trata como necesaria y se informa en el aviso.
- **Pendiente:**
  - Confirmar en el despliegue que el registro de accesos de axes está activo (`AXES_DISABLE_ACCESS_LOG` no está configurado, así que usa el valor por defecto).
  - ¿Hace falta mencionar la IP de los contadores?

### 3. Datos sensibles de salud

- **Base legal:**
  - Art. 2, fr. VI: el "estado de salud presente o futuro" es dato sensible.
  - Art. 8: consentimiento **expreso y por escrito**, "a través de su firma autógrafa, firma electrónica, o cualquier mecanismo de autenticación que al efecto se establezca".
  - Art. 12: limitar el periodo de tratamiento de los datos sensibles.
- **En la app:**
  - **Casilla obligatoria nueva** en los dos registros, separada de la de términos: "Acepto el tratamiento de mis datos personales sensibles (de salud) conforme al Aviso de privacidad".
  - **Fecha guardada:** se guarda en `Usuario.datos_sensibles_aceptados_en`. En el admin es de solo lectura.
  - **Qué datos se tratan como sensibles:** que una persona pida cita con un fisioterapeuta, el historial de citas, el texto libre de las incidencias, las reseñas y comentarios (son públicos y revelan que la persona fue paciente de ese especialista) y los mensajes del chat (privados, pero pueden describir síntomas o tratamientos).
  - **Notificaciones y recordatorio:** los avisos de citas y el correo de recordatorio revelan que la persona tiene una cita con un especialista. Por eso solo llevan nombres, fecha y hora; el correo no menciona la especialidad, el motivo ni la palabra "fisioterapia" en el asunto (`templates/usuarios/recordatorio_*.txt`).
- **Pendiente:**
  - **Clave:** ¿una casilla marcada dentro de una cuenta con usuario y contraseña cumple con el "mecanismo de autenticación" del art. 8? ¿O se necesita algo más, como volver a escribir la contraseña o una firma electrónica?
  - ¿Debe pedirse también a los especialistas? Hoy se pide en los dos registros porque comparten formulario. Es fácil quitarla del de especialista.
  - Las cuentas creadas **antes** de este cambio tienen `datos_sensibles_aceptados_en` vacío. ¿Hay que pedirles el consentimiento al iniciar sesión? Eso no está programado.
  - ¿Es válido que la casilla sea obligatoria para crear cuenta? El texto lo justifica en que el servicio de citas implica esos datos.
  - **Recordatorio por correo:** el correo pasa por el proveedor de correo y queda en el buzón de la persona (que puede ser compartido o de trabajo). ¿Basta con limitar su contenido a nombre, fecha y hora, o el paciente debe poder desactivarlo? Hoy no hay opción para desactivarlo.
  - **Reseñas:** publicar una reseña hace público que la persona fue paciente de un fisioterapeuta (dato de salud), aunque solo se muestre nombre e inicial del apellido. ¿Basta el consentimiento general del registro, o se debe pedir un consentimiento específico al enviar cada reseña? Hoy la pantalla de calificar muestra, arriba del botón de enviar, el aviso "Tu reseña será pública en el perfil del especialista con tu nombre y la inicial de tu apellido". También ofrece la casilla opcional "Publicar sin mi nombre"; con ella marcada, el aviso cambia a "Tu reseña será pública sin tu nombre" y la reseña sale como "Paciente de Physio". ¿Debería estar marcada por defecto (privacidad por defecto)?

### 4. Para qué usamos tus datos

- **Base legal:**
  - Art. 15, fr. III: distinguir las finalidades que requieren consentimiento.
  - Art. 9, fr. IV: excepción por relación jurídica.
  - Art. 11: nueva finalidad requiere nuevo consentimiento.
- **En la app:**
  - **Finalidades necesarias:** cuenta, inicio de sesión, perfil público, verificación, citas, avisos dentro de la app (notificaciones), recordatorio de citas por correo, correos de recuperación, incidencias, seguridad, moderación y obligaciones legales.
  - **Notificaciones (RF-12):** se crean en `usuarios/notificaciones.py` cuando una cita se solicita (al especialista), se confirma, se rechaza, se cancela o se reprograma (a la otra parte) o se completa (al paciente, con invitación a calificar); cuando llega un mensaje nuevo (al otro participante, sin repetir si ya hay uno sin leer de esa conversación); cuando el administrador aprueba o rechaza una verificación (al especialista); y en cada paso de la negociación de un código (a Marketing o al especialista).
  - **Cancelación de citas por suspensión (`citas.cancelar_por_suspension`, `notificaciones.cita_cancelada_por_suspension`):** cuando el administrador desactiva una cuenta (`is_active`) en el panel, sus citas futuras solicitadas o confirmadas (como paciente o como especialista) se cancelan y la otra persona recibe un aviso de tipo "cita cancelada" en su campana. Todo en una transacción. El texto solo dice el nombre de la cuenta suspendida, la fecha y la hora y que "ya no está disponible en Physio": **no dice el motivo** (puede ser un reporte) ni quién reportó. A la cuenta suspendida no se le avisa. Al reactivar la cuenta las citas no se restauran.
  - **Medidas del administrador sobre un reporte escalado (`usuarios/moderacion.py`, modelo `AccionModeracion`, campo nuevo `PerfilEspecialista.oculto`):** desde el detalle del reporte en el panel el administrador puede ocultar el perfil (solo especialistas: sale de la búsqueda, su página pública da 404 y no se le agenda; **puede iniciar sesión**), suspender la cuenta (`is_active=False` y `citas.cancelar_por_suspension`, que cancela sus citas futuras y avisa a la otra persona), quitar la foto (se borra del disco, no se revierte) o no hacer nada. Reglas: solo el administrador (otro rol, 403), solo reportes escalados, nunca sobre un administrador o superusuario, confirmación en una pantalla aparte con POST y CSRF, y motivo obligatorio de 10 a 300 caracteres. Se guarda quién decidió, cuándo, el motivo y cuántas citas se cancelaron; el reporte queda resuelto y salen los avisos de resuelta que ya existían. Ocultar y suspender se revierten desde "Acciones de moderación" del panel (o reactivando la cuenta en Usuarios, que lo anota). El registro **no guarda quién reportó**.
  - **Correo a la persona afectada:** al ocultar, suspender o quitar la foto se le envía un correo con el motivo que escribió el administrador (`templates/moderacion/correo.txt`). El texto fijo no menciona reportes ni quién reportó; el motivo es texto libre y la pantalla advierte al administrador que no escriba quién reportó ni datos de salud, pero **no se puede garantizar** que lo cumpla. Si el correo falla, la medida no se deshace y el panel avisa. "No hacer nada" no envía correo.
  - **Avisos de incidencias y reportes de usuario (`notificaciones.incidencia_nueva` e `incidencia_resuelta`):** cuando llega una incidencia o un reporte de usuario, un aviso para cada cuenta activa de Soporte; cuando el administrador resuelve una que Soporte escaló, un aviso para la cuenta de Soporte que la escaló (`Incidencia.escalada_por`, campo nuevo); y cuando se resuelve (por Soporte o por el administrador), un aviso para quien la envió, solo si lo hizo con cuenta. El texto lleva solo el folio, el tipo y, en un reporte de usuario, el motivo de la lista cerrada: nunca la descripción, las notas, el chat ni el nombre de nadie. **La persona reportada no recibe ningún aviso** y los avisos no dicen quién reportó. Se crean en la misma transacción que el cambio y solo al pasar a resuelta (guardar otra nota en una ya resuelta no repite el aviso). Los avisos del administrador siguen siendo solo los del panel.
  - **Recordatorio por correo:** comando `python manage.py enviar_recordatorios`, una vez al día: un correo al paciente y otro al especialista de cada cita confirmada de mañana, una sola vez por fecha y hora. No se envía a cuentas desactivadas.
  - **Finalidad con consentimiento expreso:** el tratamiento de los datos sensibles.
  - **Finalidades secundarias:** ninguna. No hay publicidad ni analítica.
  - **Códigos de descuento:** aplicar el código a la cita es una finalidad necesaria (lo pide el propio paciente al escribirlo). Marketing no recibe datos de pacientes: solo el número de usos de cada código (`promociones.contar_usos`: cuenta solo las citas solicitadas, confirmadas o completadas; las canceladas y rechazadas no).
- **Pendiente:**
  - Hoy los códigos no usan datos de pacientes. Si después Marketing quisiera enviar códigos a pacientes (por correo, por ejemplo) o ver quién los usa, habrá que agregar una finalidad secundaria con un mecanismo para negarse (art. 15, fr. III) y respetar el art. 76 Bis, fr. VI LFPC.
  - ¿El número de usos de un código, que es un dato agregado, puede revelar algo de un paciente cuando el número es muy pequeño (por ejemplo, 1)?
  - ¿El recordatorio por correo es una finalidad necesaria (ayuda a cumplir la cita que la persona pidió) o una secundaria que requiere un mecanismo para negarse (art. 15, fr. III)? El texto lo trata como necesaria.

### 5. Documentos de especialistas

- **Base legal:** arts. 18 (medidas de seguridad) y 20 (confidencialidad).
- **En la app:**
  - **Validación (`usuarios/almacen.py`):** solo JPG o PNG validados con Pillow, máximo 5 MB, imagen re-guardada sin EXIF, nombre `uuid4`.
  - **Almacenamiento:** carpeta `DOCUMENTOS_PRIVADOS_ROOT`, fuera de `static/` y sin URL.
  - **Cifrado en reposo (RNF-04):** las fotos del título y de la cédula (`SolicitudVerificacion.ruta_titulo` y `ruta_cedula`) se guardan cifradas con Fernet (AES-128-CBC con HMAC-SHA256, librería `cryptography`) mediante `AlmacenCifrado` en `usuarios/almacen.py`. La clave es `DOCUMENTOS_CLAVE` y vive solo en el `.env`, no en la base de datos ni en el repositorio. Se descifran en memoria, solo al mostrarlas en `ver_documento`; nada descifrado se escribe en el disco. Si falta la clave no se guarda nada (error). El comando `python manage.py cifrar_documentos` cifra lo que se subió antes de este cambio; se puede repetir sin cifrar dos veces. **No se cifran** las fotos de perfil (son públicas).
  - **Imágenes de los reportes (cifradas desde el 30 de noviembre de 2026):** las imágenes de las incidencias de Ayuda y la evidencia de los reportes de usuario (`ImagenIncidencia.archivo`) también se guardan con `AlmacenCifrado`, con la misma clave. Se descifran en memoria solo en `imagen_incidencia` (Soporte, o un `is_staff` con permiso que ya pasó la verificación en dos pasos). `cifrar_documentos` también recorre `incidencias/` para cifrar las que ya existían (primero con `--simulacro`). Si un archivo no se puede descifrar, se anota en el registro de seguridad.
  - **Administrador:** para ver documentos, imágenes de reportes o fotos de perfiles no públicos como administrador hace falta, además de la contraseña, el código de la verificación en dos pasos en esa sesión.
  - **Quién los ve:** la vista `ver_documento` solo los muestra al especialista dueño o a un `is_staff` con permiso `view_solicitudverificacion`. Cualquier otra persona recibe 404. Soporte no tiene acceso.
  - **Borrado:** se borran con la cuenta (CASCADE y señal `post_delete`).
- **Pendiente:**
  - Las solicitudes rechazadas se conservan mientras exista la cuenta. ¿Se deben borrar antes?
  - **Clave de cifrado:** si se pierde `DOCUMENTOS_CLAVE`, las fotos cifradas no se pueden recuperar (el especialista tendría que enviarlas de nuevo). Resuelto (feature/rotar-clave): la clave se puede cambiar con `python manage.py rotar_clave_documentos`, que descifra con `DOCUMENTOS_CLAVE_ANTERIOR` y vuelve a cifrar con la nueva los títulos, cédulas, imágenes de incidencias y reportes y la semilla del doble factor; nada descifrado se escribe en el disco (solo el archivo ya cifrado con la clave nueva, en un temporal que reemplaza al original). Mientras exista la clave anterior la app lee con las dos (`MultiFernet`). Los respaldos anteriores al cambio siguen con la clave vieja: hay que guardarla hasta que se borren (`docs/seguridad/rotar-clave.md`). Falta definir quién guarda la clave en producción y cómo se respalda por separado de los archivos. El respaldo de la carpeta de documentos sin la clave no sirve para restaurar.
  - Resuelto: las imágenes de los reportes de Ayuda y la evidencia de los reportes de usuario ya se cifran (ver arriba).
  - Los respaldos de la carpeta privada llevan los archivos cifrados; sin `DOCUMENTOS_CLAVE` no sirven. Falta definir quién custodia la clave aparte de los respaldos (`docs/seguridad/respaldos.md`).
  - ¿Cuánto tiempo conservar las fotos de una solicitud aprobada?

### 6. Con quién compartimos tus datos

- **Base legal:**
  - Art. 2, fr. XX: definición de transferencia.
  - Art. 35: cláusula de aceptación de transferencias.
  - Art. 36: transferencias sin consentimiento, en especial fr. IV (contrato en interés del titular), fr. V y VI (autoridad o justicia) y fr. VII (relación jurídica).
  - Art. 9, fr. VII: orden de autoridad.
  - Art. 15, fr. IV: opciones para limitar el uso o la divulgación.
- **En la app:**
  - **Especialista:** ve el nombre completo del paciente y los datos de la cita (`citas_especialista.html`).
  - **Soporte:** solo ve el panel de incidencias. Las imágenes las sirve `imagen_incidencia`, solo para Soporte o un `is_staff` con permiso. En los reportes de usuario ve quién reporta, a quién (nombre, usuario y tipo de cuenta), el motivo y si viene de un chat, pero **no** el contenido del chat ni un enlace a él.
  - **Persona reportada:** no recibe aviso. "Mis reportes" solo muestra los reportes que la persona envió, nunca los que hay en su contra.
  - **Administrador:** usa el panel de Django con permisos.
  - **Perfil público (sin sesión):** solo especialistas verificados y activos. El teléfono aparece solo si `mostrar_telefono` está activo. El correo nunca se muestra.
  - **Chat:** solo los dos participantes ven la conversación (`usuarios/chat.py`, `conversacion_de`); cualquier otro usuario, incluidos Soporte y un administrador desde la app, recibe 404. El especialista ve el nombre completo del paciente que le escribe. El administrador la consulta en el panel en modo lectura (`ConversacionAdmin`): no puede crear, editar ni borrar mensajes, y consultar no cambia `leido` ni avisa a nadie. El JSON de mensajes nuevos no incluye nombres, correos ni teléfonos.
  - **Reseñas (sin sesión):** el perfil muestra las reseñas y comentarios con nombre e inicial del apellido del autor (`nombre_abreviado` en `usuarios/models.py`), o "Paciente de Physio" si se publicó sin nombre, más fecha y estrellas. De las ocultas solo se muestra "ocultada por moderación" y el motivo. El especialista ve lo mismo que el público. El administrador ve en el panel al autor real y el texto de las ocultas. El buscador muestra el promedio. Ninguna ruta devuelve reseñas en JSON.
  - **Notificaciones:** los avisos de incidencias llevan a una página que el rol puede ver: Soporte, al detalle de la incidencia (solo el rol soporte; otro, 403) y quien la envió, a Mis reportes (que solo muestra folio, tipo, fecha y estado). La campana ahora también la ve Soporte. La página `/notificaciones/` solo muestra los avisos de la persona con sesión; abrir el aviso de otra persona da 404 (`views_notificaciones.py`, con prueba en `usuarios/tests_notificaciones.py`). "Marcar todas como leídas" es POST con CSRF. El enlace de cada aviso lo arma el servidor. El aviso que recibe la otra parte de una cita, mensaje o código lleva el nombre de quien actuó (el mismo que ya ve en su pantalla). El administrador las consulta en el panel en solo lectura (`NotificacionAdmin`): no las crea, cambia ni borra, y consultarlas no las marca como leídas. Ninguna ruta devuelve notificaciones en JSON.
  - **Avisos del Administrador ("Novedades" en la portada del panel):** cada administrador (`es_administrador`, cuenta activa) recibe un aviso cuando un especialista envía documentos (texto: el nombre del especialista; enlace a la solicitud) y cuando Soporte escala una incidencia o un reporte de usuario (texto: el folio, el tipo y, en un reporte, el motivo de la lista cerrada; enlace a la incidencia). Nunca llevan la descripción, las notas de Soporte, datos de salud ni nada del chat. Cada administrador solo ve y abre los suyos (el de otro da 404); "Marcar todas como leídas" es POST con CSRF. Se borran con la solicitud o la incidencia (CASCADE).
  - **Google Fonts:** `base.html` carga Poppins desde Google Fonts, lo que envía la IP del visitante a Google.
  - **Google Maps:** solo se abre si se pulsa "Ver en Maps".
  - **Correo (chore/seguridad-3):** si el `.env` tiene `EMAIL_HOST_USER` y `EMAIL_HOST_PASSWORD`, los correos salen de verdad por **Gmail** (SMTP con TLS, puerto 587); si no, en la consola. Google (encargado) recibe la dirección de destino y el contenido: recuperar contraseña (nombre y enlace), Olvidé mi usuario (usuario), recordatorios (nombres, fecha y hora de la cita) y avisos de moderación (motivo). Si el envío falla, se anota `correo_fallido` en el registro de seguridad solo con el tipo de correo y el nombre del error (`usuarios/correo.py`), nunca la dirección ni el contenido. El aviso de privacidad ya menciona Gmail en "Servicios de terceros".
  - **Túnel de Cloudflare (chore/seguridad-3):** la demo se publica con `cloudflared` (trycloudflare.com). Cloudflare (encargado) ve la IP de cada visitante y transporta el tráfico cifrado (https) hasta la computadora que sirve la app; con `DETRAS_DE_CLOUDFLARE` la app toma la IP real de `CF-Connecting-IP` para los límites y el registro de seguridad. Mencionado en "Servicios de terceros".
- **Pendiente:**
  - ¿Comunicar el nombre del paciente al especialista es una **transferencia**? El especialista es un tercero, no un encargado. ¿Basta el art. 36, fr. IV o VII, o se necesita la cláusula de aceptación del art. 35?
  - Al tratarse de datos que pueden revelar el estado de salud, ¿cambia la respuesta?
  - Proveedores de alojamiento y correo: identificarlos y firmar contratos de encargo. La ley no define "remisión" ni regula al encargado más allá del art. 2, fr. XII y XX. Ya se usan Gmail (correo) y Cloudflare (túnel de la demo): ¿bastan sus términos de servicio estándar como contrato de encargo? Sus servidores están fuera de México: ¿es una remisión internacional que deba informarse con más detalle?
  - Una cuenta personal de Gmail como remitente: ¿es adecuada para un servicio con datos de salud, o se necesita una cuenta institucional (Google Workspace u otro proveedor) con contrato?
  - ¿Alojarse en el extranjero implica transferencia internacional?
  - Google Fonts: se recomienda alojar la fuente en el propio servidor para evitar compartir la IP. Es un cambio técnico pequeño en `base.html`, fuera del alcance de esta rama.
  - **Marketing (ya existe):** solo entra a `/marketing/`. Ve los códigos que él creó, el nombre y la especialidad del especialista (datos que ya son públicos en su perfil) y el número de usos. Recibe 403 o 404 en citas, chats, documentos, el panel de Soporte y "Mis promociones", y no es `is_staff`, así que no entra al panel de administración. Hay pruebas que lo confirman (`usuarios/tests_promociones.py`).
  - **Paciente y especialista:** ven el código, el beneficio y "dirigido a" en la cita ("Mis citas" y "Citas"). El paciente también los ve en "Confirmar cita" con el botón "Aplicar código" (cuenta para el límite de intentos).
  - **Negociación:** en la app, el historial y las notas solo los ven el especialista dueño y la cuenta de Marketing que creó el código (cualquier otro recibe 404 o 403). El administrador lo consulta en el panel, dentro de la página de cada código, en solo lectura (`PropuestaCodigoInline`: no puede agregar, cambiar ni borrar pasos). No es un chat: no hay mensajes libres fuera de la nota de cada propuesta.
  - Hoy el Administrador puede ver todo lo que su permiso de Django le permita. ¿Hace falta una política interna escrita de accesos?

### 7. Tus derechos ARCO

- **Base legal:**
  - Arts. 21 a 26: derechos.
  - Art. 27: cualquier momento.
  - Art. 28: requisitos de la solicitud, fr. I a V.
  - Art. 30: rectificación.
  - Art. 31: 20 días para responder y 15 para hacerla efectiva, ampliables una vez por un periodo igual.
  - Art. 2, fr. VIII: "días" son días hábiles.
  - Art. 33: causas de negativa.
  - Art. 34: gratuidad.
  - Arts. 40 a 43: procedimiento de protección de derechos ante la Secretaría, que se presenta dentro de los 15 días siguientes a la respuesta.
- **En la app:**
  - **Rectificación:** Mi cuenta y Mi perfil.
  - **Cancelación:** Eliminar cuenta.
  - **Lo demás:** por correo. No hay formulario ARCO en la app.
- **Pendiente:**
  - ¿Basta el correo electrónico como medio?
  - ¿Qué documento de identidad se aceptará y cómo se protegerá esa copia?
  - **Oposición, art. 26:** la app no hace tratamientos automatizados, pero conviene confirmarlo.

### 8. Cómo retirar tu consentimiento

- **Base legal:** art. 7, último párrafo: la revocación es posible en cualquier momento y sin efectos retroactivos, y el aviso debe establecer el mecanismo.
- **En la app:**
  - **Medios:** correo de privacidad o eliminar la cuenta.
  - **Plazo:** el texto promete los mismos plazos que ARCO.
- **Pendiente:**
  - La ley no fija un plazo para atender la revocación; usar los plazos de ARCO es una decisión nuestra. ¿Es adecuada?
  - ¿Debe existir un botón "Revocar consentimiento" separado de "Eliminar cuenta"?

### 9. Cuánto tiempo guardamos tus datos

- **Base legal:**
  - Art. 10, párrafo 2: suprimir previo bloqueo.
  - Art. 2, fr. III: bloqueo.
  - Art. 24: la cancelación da lugar a un periodo de bloqueo igual a la prescripción, y después se avisa al titular.
  - Art. 25: excepciones.
  - Art. 12: periodo mínimo para los datos sensibles.
- **En la app:**
  - **Eliminación inmediata:** `EliminarCuentaView` hace `usuario.delete()` al instante. Por CASCADE se borran el perfil, la foto, las solicitudes con sus archivos, el horario y **todas las citas**, también las del otro participante. Con cada cita se borra su reseña y, con la reseña, sus comentarios. Los comentarios del paciente también se borran con su cuenta. Las **conversaciones del chat** y todos sus mensajes se borran también para la otra persona.
  - **Chat:** los mensajes se conservan mientras existan las dos cuentas. No hay un plazo de borrado automático ni el usuario puede borrar un mensaje suelto.
  - **Notificaciones:** se borran con la cuenta de su dueño (CASCADE) y también con la cita, la conversación o el código del que hablan (CASCADE): al eliminar una cuenta, a la otra persona no le queda un aviso con su nombre. Las leídas no se borran solas; la persona no puede borrar un aviso suelto.
  - **Códigos de descuento:** se borran con la cuenta del especialista (CASCADE), junto con su historial de negociación. Si se borra la cuenta de quien escribió un paso, el paso se queda sin autor. Si se borra la cuenta de Marketing que los creó, se quedan sin `creado_por` (SET_NULL). Si se borra la cita, el código se queda y su número de usos baja. Los códigos vencidos no se borran nunca.
  - **Reseñas ocultas:** se conservan (con `visible = False`, motivo, quién y cuándo) mientras existan la cita y las cuentas. El administrador no las puede borrar desde el panel, solo ocultar o mostrar.
  - **Lo que se conserva (`SET_NULL`):**
    - Incidencias: correo de contacto, descripción, imágenes y notas. También los reportes de usuario: si se borra la cuenta del reportado o la conversación, el reporte se queda sin esa referencia.
    - Registros de axes, que guardan el usuario como texto.
    - `LogEntry` del admin.
    - `RegistroAuditoria`: no se borra con la cuenta del administrador (`admin` pasa a nulo; queda `admin_usuario`) ni con el objeto (solo guarda su tipo y número). No contiene datos del contenido.
  - **Sin periodo de bloqueo:** la app no implementa ninguno.
  - **Aviso al titular:** se muestra el mensaje "Tu cuenta se eliminó."
- **Pendiente:**
  - **Clave:** el art. 24 habla de un periodo de bloqueo. La app borra sin bloqueo. ¿Es aceptable, o se debe conservar un registro mínimo bloqueado, como la prueba del consentimiento o las citas, por el plazo de prescripción?
  - Plazo de conservación de las incidencias, los registros de acceso y el historial del admin. Hoy no se borran nunca.
  - Copias de respaldo de la base de datos: dependen del alojamiento, que aún no está definido.
  - Al borrarse la cuenta de un especialista, el paciente pierde sus citas sin aviso. ¿Hace falta avisarle? (Ahora existe la campana de notificaciones, pero eliminar una cuenta no crea avisos.)
  - ¿Se deben borrar las notificaciones leídas después de un tiempo (por ejemplo, 6 meses)? Hoy se guardan mientras exista la cuenta.

### 10. Medidas de seguridad

- **Base legal:** art. 18 (medidas administrativas, técnicas y físicas); art. 19 (informar de inmediato las vulneraciones significativas); art. 20 (confidencialidad).
- **En la app:**
  - **Contraseñas:** PBKDF2.
  - **Inicio de sesión:** django-axes bloquea 15 minutos tras 5 intentos fallidos (usuario + IP). Además (chore/seguridad-3), espera creciente por usuario sumando todas las IP (1, 2, 4... hasta 60 segundos después de 10 fallos en 15 minutos), calculada con los registros que axes ya guarda; no se guarda ningún dato nuevo salvo la cookie de dispositivo conocido. Nunca bloquea al dueño por completo. Se aplica también al inicio de sesión del panel interno.
  - **Límites por IP ajustables:** `LIMITE_PETICIONES_POR_MINUTO`, `REGISTRO_MAX_POR_HORA`, `ENTRAR_MAX_POR_IP`, `RECUPERAR_MAX_POR_HORA` y `AYUDA_MAX_POR_HORA` (feature/pendientes-demo: formularios de Ayuda) se pueden subir desde el `.env` (por ejemplo, cuando un salón comparte la IP de la escuela). No cambian qué datos se tratan.
  - **Límites por IP:** 5 por hora en recuperar contraseña, Olvidé mi usuario e incidencias. Además (`usuarios/limites.py`, valores en `config/settings.py`): 20 envíos de Entrar cada 5 minutos con cualquier usuario (`ENTRAR_MAX_POR_IP`) y 10 envíos de Crear cuenta por hora (`REGISTRO_MAX_POR_HORA`). Solo se guarda en la caché la IP y un número, nunca lo escrito, y se borra solo al terminar el plazo. Ya está cubierto por la cláusula de "contadores temporales por dirección IP" del aviso.
  - **Tamaño de las peticiones:** más de 20 MB (`PETICION_MAX_BYTES`) se rechaza con 413 antes de recibir el archivo.
  - **Content-Security-Policy:** el navegador solo ejecuta scripts del propio sitio (`SECURE_CSP` en `config/settings.py`). No cambia qué datos se tratan.
  - **Perfil público:** credenciales máximo 500 caracteres y trayectoria máximo 1500.
  - **Reportes de usuario:** máximo 5 por persona al día (hora de México) y uno abierto a la vez por pareja (`usuarios/reportes.py`), revisado dentro de la transacción que guarda el reporte.
  - **Límites anti-spam por cuenta (chore/seguridad-3, números en `usuarios/limites.py`):** se cuentan en la base de datos las filas que la persona ya guardó (no se crea ningún dato nuevo): 500 mensajes de chat al día, 5 reseñas en 24 horas, 10 comentarios por hora, 5 incidencias de Ayuda en 24 horas (con sesión) y 3 envíos de documentos de verificación en 24 horas. Cada uno muestra un aviso amable. Descritos en Términos (chat, reseñas) y en "Medidas de seguridad" del aviso.
  - **Recuperar contraseña (chore/seguridad-3):** además del límite por IP, máximo 3 correos por hora a la misma dirección. El contador de la caché usa una **huella** SHA-256 recortada del correo, no el correo, y se borra solo en una hora; al pasarse, la pantalla dice lo mismo y no se envía nada (se anota `recuperar_limite_correo` con la huella). El enlace caduca en 1 hora (`PASSWORD_RESET_TIMEOUT`) y sirve una sola vez; se arma con `SITIO_URL`, no con el encabezado Host. El envío va en otro hilo para que la respuesta tarde lo mismo exista o no la cuenta.
  - **Imágenes (chore/seguridad-3):** `limpiar_imagen` revisa medidas antes de abrir (50 MP y 10 000 px por lado como máximo), reduce a 3000 px por lado y guarda una imagen nueva solo con los píxeles: se borran EXIF (GPS, celular, fecha), perfiles de color y textos del PNG. Mencionado en "Medidas de seguridad".
  - **Chat:** máximo 30 mensajes por minuto por usuario (`MAX_MENSAJES_POR_MINUTO` en `usuarios/chat.py`), revisado dentro de la transacción que guarda el mensaje. El texto siempre se escapa. La pantalla pregunta por mensajes nuevos cada 1.5 segundos solo con la pestaña visible; esas consultas no tienen límite propio, no renuevan la sesión y no guardan nada.
  - **Auditoría del Administrador:** `RegistroAuditoria` anota cada consulta de chat y cada acción de moderación o verificación (ver sección 2). Solo inserción desde la aplicación; la protección frente a quien tenga acceso directo a la base de datos depende de los permisos de MariaDB.
  - **Códigos de descuento:** máximo 5 códigos no válidos por cuenta en una hora (`MAX_INTENTOS_FALLIDOS` en `usuarios/promociones.py`). Después no se revisa ningún código durante esa hora. El aviso de "no válido" es el mismo sea cual sea la causa, para no revelar si un código existe para otro especialista. El código se vuelve a revisar dentro de la transacción que guarda la cita.
  - **Sesión:** se cierra tras 30 minutos sin actividad, con aviso previo.
  - **Formularios:** protección CSRF.
  - **Permisos:** cada objeto se comprueba por dueño o permiso; a los demás se responde 404. También las notificaciones.
  - **Recordatorios:** el comando aparta el envío de cada persona con un `UPDATE` condicional antes de enviar, así dos corridas al mismo tiempo no le mandan el mismo recordatorio dos veces a nadie.
  - **Archivos:** carpeta privada; título y cédula, además, cifrados en el disco (Fernet, clave en `.env`).
  - **Admin:** en la ruta `ADMIN_URL`, no en `/admin/`.
  - **HTTPS:** se activa por `.env` (`SECURE_SSL_REDIRECT`). Las cookies de sesión y CSRF son `Secure` solas con `DEBUG=False`, y siempre `HttpOnly` y `SameSite=Lax`.
  - **Verificación en dos pasos del Administrador** (`usuarios/doble_factor.py`): código TOTP de una app de autenticación, obligatorio para entrar al panel interno y para ver documentos o imágenes privadas como administrador. 10 códigos de respaldo de un solo uso. Máximo 5 códigos incorrectos cada 15 minutos.
  - **Contraseñas:** mínimo 10 caracteres, no comunes, no solo números, no parecidas al usuario, nombre o correo.
  - **Registro de seguridad y respaldos:** ver sección 2. Cómo restaurar: `docs/seguridad/respaldos.md`.
  - **Modelo de amenazas y lista ASVS:** `docs/seguridad/`.
- **Pendiente:**
  - Confirmar que HTTPS estará activo en producción. El texto no lo promete.
  - El registro de seguridad guarda IP y número de cuenta. ¿Basta mencionarlo en "Datos técnicos" y su conservación por tamaño, o hay que fijar un plazo en días?
  - ¿Dónde se guardan los respaldos en producción y quién tiene acceso? Hoy van a una carpeta local fuera del proyecto.
  - Procedimiento interno de respuesta a vulneraciones. El art. 19 no detalla qué debe contener el aviso.
  - Acuerdos de confidencialidad con el personal (art. 20).

### 11. Cambios a este aviso

- **Base legal:** art. 15, fr. VI; art. 11.
- **En la app:** se publica con su fecha. El texto promete avisar por correo o en la app.
- **Pendiente:** **hoy no existe un mecanismo para avisar los cambios.** Hay que programarlo (correo masivo o aviso al iniciar sesión) antes de publicar, o cambiar el texto.

### 12. Contacto

- **Base legal:** art. 15, fr. I y V; arts. 40 y siguientes (Secretaría Anticorrupción y Buen Gobierno).
- **Pendiente:** datos de contacto (marcadores).

---

## Términos y condiciones

### Aplicación de la LFPC

- **Base legal:**
  - Art. 2, fr. I y II: consumidor y proveedor. La definición de proveedor ("concede el uso o disfrute de bienes, productos y servicios") no exige cobro.
  - Art. 76 Bis: transacciones electrónicas. Confidencialidad (fr. I); seguridad informada (fr. II); domicilio físico, teléfonos y medios de reclamación antes de la transacción (fr. III); información de términos y costos (fr. V); respetar la decisión de no recibir avisos comerciales (fr. VI).
  - Art. 85: contrato de adhesión en español, legible, sin cláusulas abusivas.
  - Art. 90: cláusulas no válidas. Entre ellas, modificar unilateralmente el contrato (fr. I), liberar de responsabilidad civil (fr. II) y renunciar a la protección de la ley o someterse a tribunales extranjeros (fr. VI).
  - Arts. 46 a 50: promociones y ofertas. El art. 48 pide indicar las condiciones y el plazo o volumen.
  - Art. 99: quejas ante PROFECO.
- **Pendiente:**
  - **Clave:** ¿aplica la LFPC a un servicio gratuito como Physio?
  - El art. 76 Bis, fr. III pide **teléfono** y domicilio físico. No hay marcador de teléfono. ¿Se agrega?
  - ¿Hay alguna NOM que obligue a registrar el contrato de adhesión ante PROFECO (art. 86)? No lo verificamos.

### 1. Aceptación de los términos

- **Base legal:** art. 85 LFPC.
- **En la app:** casilla obligatoria; `terminos_aceptados_en`, ahora de solo lectura en el admin.
- **Pendiente:**
  - **Edad mínima:** la app no pide fecha de nacimiento al paciente ni verifica la edad. El texto solo dice "capacidad legal para obligarte". ¿Se fija 18 años? ¿Cómo se trata a los menores, cuyos datos de salud requieren el consentimiento de quien ejerce la patria potestad?
  - No se guarda **qué versión** de los textos aceptó cada persona, solo la fecha.

### 2. Descripción del servicio

- **En la app:** no hay cobros ni pagos en el código. Los precios son campos informativos del especialista.
- **Pendiente:** ninguno técnico. Revisar la redacción sobre "no es parte de la relación".

### 3. Registro y cuentas

- **En la app:**
  - **Sesión:** `SESION_INACTIVIDAD_MINUTOS = 30` en `usuarios/middleware.py`, con aviso por `sesion.js`.
  - **Bloqueo por intentos fallidos:** axes.
  - **Eliminación de cuenta:** pide la contraseña y es inmediata.
  - **Suspensión:** el administrador puede desactivar una cuenta (`is_active`).
- **Pendiente:** no hay un procedimiento para que la persona impugne una suspensión. ¿Hace falta?

### 4. Verificación de especialistas

- **En la app:**
  - **Datos que se envían:** cédula de 7 u 8 dígitos y dos fotos.
  - **Solicitudes:** una pendiente a la vez.
  - **Estados:** pendiente, verificado o rechazado, con motivo.
  - **Volver a pendiente:** el administrador puede regresar el perfil a pendiente.
  - **Visibilidad:** solo los verificados aparecen en la búsqueda y reciben citas.
- **Pendiente:**
  - La app **no consulta** el Registro Nacional de Profesionistas. ¿Debe hacerlo el Administrador como parte del procedimiento?
  - El texto solo dice "revisión de los documentos".

### 5. Solicitud y gestión de citas

- **En la app (`usuarios/citas.py`, `usuarios/agenda.py`, `Cita`):**
  - **Calendario:** 28 días (`DIAS_CALENDARIO`); cada cita dura 1 hora.
  - **Límites:** máximo 1 cita futura con el mismo especialista y máximo 3 solicitudes pendientes.
  - **Reprogramar:** si lo hace el paciente, la cita queda solicitada; si lo hace el especialista, confirmada.
  - **Cancelar:** ambos pueden, antes de que empiece la cita.
  - **Completar:** solo el especialista, cuando la cita ya terminó.
  - **Textos sincronizados:** los números del texto se leen de esas constantes.
  - **Códigos de descuento (RF-19, RF-20, `usuarios/promociones.py`, `usuarios/views_promociones.py`):**
    - Marketing crea el código en `/marketing/` para un especialista verificado y activo: código único de 6 a 20 letras, números o guiones (se guarda en mayúsculas), beneficio en texto y vigencia (empieza hoy o después y dura como máximo un año). Nace "propuesto"; el estado y quién lo creó los pone el servidor.
    - El especialista lo acepta, lo rechaza o propone cambios (beneficio, vigencia, dirigido a y una nota de hasta 300 caracteres) en "Mis promociones", mientras esté propuesto y no haya vencido (`CodigoDescuento.responder` y `promociones.contraproponer`, con `select_for_update`).
    - En una contrapropuesta, Marketing la acepta (el código queda aceptado con esos cambios), la rechaza o envía otra propuesta (vuelve a "propuesto"). Aceptado y rechazado son finales. Las fechas de cualquier propuesta siguen las reglas de crear (inicio hoy o después, fin igual o posterior, máximo un año), sin límite de qué tan lejos empieza.
    - Cada paso queda en `PropuestaCodigo`.
    - El paciente lo escribe, si quiere, en "Confirmar cita". Vale solo si es del mismo especialista, está aceptado, su vigencia ya empezó y la fecha de la cita está dentro de ella. Si no vale, no se guarda la cita y se muestra un aviso.
    - La app no cobra: el beneficio es un texto que ven el paciente y el especialista en la cita.
    - **Reprogramar:** si la fecha nueva queda fuera de la vigencia del código, la pantalla "Antes / Ahora" lo avisa antes de confirmar (con el beneficio que se pierde) y, al confirmar, `citas.reprogramar` quita el código de la cita dentro de la misma transacción. Vale igual si reprograma el paciente o el especialista.
  - **Avisos (RF-12, `usuarios/notificaciones.py`):** cada cambio de una cita crea un aviso en la campana de la otra parte, dentro de la misma transacción que el cambio. Un día antes de cada cita confirmada, el comando `enviar_recordatorios` manda un correo a las dos partes. El texto de los Términos lo describe en la sección 5 ("Avisos").
- **Pendiente:**
  - El recordatorio es un aviso de cortesía: si el correo no llega (servidor caído, correo equivocado), ¿hace falta aclarar en los Términos que Physio no responde por una cita perdida? Hoy la cláusula 10 ya dice que Physio no responde si alguien no asiste.
  - **Promoción (art. 48 LFPC):** cada código muestra su beneficio y su vigencia. ¿Basta un texto libre de beneficio, o hay que exigir que indique condiciones y restricciones (por ejemplo, "solo primera consulta")?
  - **Clave:** ¿quién responde si un especialista no respeta un descuento que aceptó? Según el art. 50 LFPC responde el autor de la promoción. ¿Es Physio (Marketing lo propone) o el especialista (lo acepta y lo aplica)? Los Términos dicen que el especialista aplica el beneficio, pero no le imponen expresamente la obligación de respetarlo.
  - Si el **especialista** reprograma una cita con código a una fecha fuera de la vigencia, el paciente pierde el beneficio por una decisión que no tomó (solo se le avisa con el cambio en Mis citas). ¿Debe el especialista respetar el beneficio en ese caso, o hace falta pedirle confirmación al paciente?
  - El especialista no puede cancelar un código que ya aceptó. ¿Hace falta esa opción y qué pasa con las citas que ya lo usaron?
  - **Negociación:** el historial (con notas de texto libre) se conserva mientras exista el código, sin plazo. ¿Basta, o debe borrarse al vencer el código? ¿Las notas entre Physio y el especialista requieren algún aviso propio (son datos del especialista como cliente de Physio, no del paciente)?
  - "Dirigido a" es texto libre (por ejemplo, "Adultos mayores"). Si se usa para limitar a quién aplica, ¿puede considerarse una condición discriminatoria (art. 58 LFPC)? ¿Hace falta revisar los textos antes de publicarlos?

### 6. Chat y moderación

- **En la app (`usuarios/chat.py`, `usuarios/views_chat.py`, modelos `Conversacion` y `Mensaje`, RF-09):**
  - **Quién chatea:** un paciente con un especialista verificado y activo. La conversación se crea con el primer mensaje del paciente; el especialista solo responde las que ya existen. Una conversación por pareja.
  - **Privacidad:** solo los dos participantes ven y escriben. Cualquier otra persona recibe 404 (también Soporte). Al abrirla, se marcan como leídos los mensajes del otro.
  - **Límites:** de 1 a 1000 caracteres (vacío o solo espacios no se guarda) y 30 mensajes por minuto por usuario.
  - **Especialista que deja de estar verificado:** la conversación se sigue viendo, pero no se pueden enviar mensajes nuevos.
  - **Moderación silenciosa:** el administrador consulta los chats en el panel, solo lectura. No edita ni borra mensajes sueltos, y consultar no marca nada como leído ni avisa a los participantes. Hoy **no se guarda un registro** de qué administrador consultó qué chat (el historial del admin solo anota cambios, y aquí no hay cambios).
  - **Incidencias:** son públicas y con folio. Soporte las atiende y escala al administrador.
  - **Palabras marcadas (`usuarios/palabras_marcadas.py`, `palabras_marcadas.txt`, modelo `AlertaChat`):** al guardarse cada mensaje, su texto se compara con una lista de palabras y frases de lenguaje sexual explícito u ofensivo (sin términos anatómicos, clínicos ni de pagos). Palabras completas, sin distinguir mayúsculas ni acentos. Si coincide, el mensaje se entrega normal y se crea una alerta para el administrador (panel interno, con enlace a la conversación y la opción "marcar como revisada", quién y cuándo) más un aviso en "Novedades" que **solo dice el número de la conversación**. Una sola alerta sin revisar por conversación (las siguientes solo suben el contador). **No se guarda el texto del mensaje** en la alerta, solo la entrada de la lista que coincidió. Ni los participantes ni Soporte ven la marca; Soporte no ve las alertas ni los chats. La lista está en un archivo fuera de `static/` y `media/` y se relee sola al cambiar. Si falta o falla, el chat sigue y no hay alertas. Es una revisión automática de mensajes que pueden contener datos de salud.
  - **Reportar a un usuario (RF-18, `usuarios/reportes.py`, `usuarios/views_reportes.py`):**
    - Con sesión, desde el menú de tres puntos del perfil público de un especialista o desde el botón "!" de una conversación (se reporta a la otra persona). Nadie puede reportarse a sí mismo.
    - Motivo de una lista cerrada (acoso u ofensas, comportamiento inapropiado, información falsa en el perfil, spam o estafa, otro) y descripción obligatoria de hasta 500 caracteres. Se guarda como `Incidencia` de tipo "reporte de usuario" con folio.
    - Límites: 5 reportes por persona al día y uno abierto (no resuelto) a la vez por la misma pareja.
    - **Evidencia con fotos (opcional):** hasta 3 imágenes por reporte, con **la misma revisión y el mismo almacén que las fotos de Ayuda** (`forms_ayuda.ImagenesLimpiasField` y `almacen.limpiar_imagen`: JPG o PNG real validado con Pillow, máximo 5 MB, re-guardada sin EXIF ni GPS, nombre aleatorio, carpeta privada fuera de la pública; modelo `ImagenIncidencia`). Se sirven solo con `imagen_incidencia`: **Soporte y el administrador** (otro usuario, incluida la persona reportada y quien reportó, recibe 404; sin sesión, a Entrar). Se ven en el detalle del reporte (Soporte) y en el panel (administrador). Soporte sigue sin acceso a los chats: las fotos son lo que adjuntó quien reporta, no la conversación. Si el reporte supera los límites del día o ya hay uno abierto, se responde antes de revisar las fotos.
    - La persona reportada no recibe aviso ni ve el reporte.
    - Desde un chat, la incidencia guarda la conversación. Soporte solo ve que viene de un chat; si necesita revisarla, la escala. El administrador la ve en el panel interno con un enlace a la conversación (consulta silenciosa, solo lectura).
- **Pendiente:**
  - **Palabras marcadas:** es una revisión automática de TODOS los mensajes, aunque solo guarde las coincidencias. ¿Es compatible con el deber de información y con la confidencialidad (arts. 15, 18 y 20 LFPDPPP)? Los Términos ya lo avisan (cláusula "Chat y moderación"). ¿Quién mantiene la lista y con qué criterio, para evitar falsos positivos (por ejemplo, una palabra malsonante dicha sin ofender)? ¿Cuánto tiempo se conservan las alertas revisadas? Hoy no se borran solas (sí con la conversación).
  - **Evidencia en reportes:** las fotos pueden mostrar a terceros (rostros, capturas de pantalla de un chat con datos de salud, documentos). La pantalla pide no adjuntar datos médicos, pero **no se puede revisar el contenido**. ¿Hace falta un aviso más fuerte o impedir capturas de chat? ¿Cuánto tiempo se conservan? Hoy las fotos se borran del disco con la incidencia, pero las incidencias no se borran nunca (si se elimina la cuenta de quien reportó, el reporte y sus fotos se quedan sin esa referencia).
  - **Reportes:** la persona afectada por una medida (ocultar perfil, suspender, quitar foto) recibe un correo con el motivo, pero **no hay un proceso para apelar**: el correo solo la manda a Ayuda. ¿Se debe definir un plazo y una forma de responder? Si solo se cierra el reporte sin cambios, la persona reportada no se entera de nada. La otra parte de sus citas se entera de la cancelación, sin el motivo.
  - ¿Cuánto tiempo se conservan los registros de `AccionModeracion` (incluido el motivo)? Hoy no se borran nunca; si se elimina la cuenta afectada, el registro se queda sin ligarse a ella.
  - ¿El correo de la cuenta de quien reporta (que Soporte ve para responder) debe ocultarse? Hoy Soporte lo ve igual que en cualquier incidencia.
  - Plazo de conservación de los reportes de usuario: hoy no se borran nunca, ni siquiera si se elimina la cuenta del reportado (quedan sin esa referencia).
  - **Clave:** el administrador puede leer chats con datos de salud sin que los participantes lo sepan. El texto lo limita a "solo para moderar". ¿Bajo qué condiciones debe poder hacerlo (solo con un reporte, con autorización)? ¿Hace falta guardar un registro de quién leyó y cuándo? Es un cambio técnico pequeño si se decide.
  - ¿La moderación "silenciosa" (sin aviso) es compatible con el deber de información y con la confidencialidad (arts. 15, 18 y 20 LFPDPPP)? Hoy los Términos y la Privacidad avisan de antemano que puede ocurrir.
  - Plazo de conservación de los mensajes: hoy se guardan mientras existan las dos cuentas. ¿Debe haber un plazo máximo o una forma de que el paciente borre su conversación (cancelación, art. 23)?
  - ¿Hace falta un aviso dentro del chat recordando que no es para emergencias? Hoy lo dicen los Términos y la pantalla de primer mensaje pide no compartir datos de salud innecesarios.

### 7. Reseñas y comentarios

- **En la app (`usuarios/resenas.py`, modelos `Resena` y `ComentarioResena`):**
  - **Calificar (RF-10):** solo el paciente de la cita, solo si está completada y una vez por cita (OneToOne con `Cita`). De 1 a 5 estrellas (validado en el formulario y con una restricción en la base) y comentario opcional de hasta 500 caracteres. No se puede editar después.
  - **Comentar (RF-11):** solo un paciente con una cita completada con el mismo especialista, que no sea el autor. Un comentario por paciente por reseña, de hasta 300 caracteres.
  - **Moderación transparente (RF-13):** una reseña nunca se oculta por ser negativa. Solo el administrador oculta, desde el panel, y siempre con un motivo de una lista cerrada (`MotivoOcultar`): lenguaje ofensivo, datos personales, spam o reseña falsa, contenido ilegal. Sin motivo no se puede: lo revisan el formulario del panel y una restricción de la base de datos. Se guardan el motivo, quién (`oculta_por`) y cuándo (`oculta_en`), y queda en el historial del admin con el motivo.
  - **Lo que ve el público:** la reseña oculta no desaparece. Se muestra "Reseña ocultada por moderación: <motivo>", sin texto, nombre ni estrellas. Lo mismo con los comentarios.
  - **Promedio:** la calificación de una reseña oculta sigue contando, salvo que el motivo sea spam o reseña falsa (`MOTIVOS_QUE_CUENTAN`).
  - **Autor:** en Mis citas ve que su reseña fue ocultada, el motivo y un enlace a Ayuda para pedir una revisión.
  - **Especialista:** no puede ocultar, editar ni borrar reseñas (no tiene acceso al panel ni rutas para hacerlo; hay pruebas que lo confirman).
  - **Sin nombre:** casilla opcional "Publicar sin mi nombre". En público y para el especialista sale "Paciente de Physio"; el administrador sí ve al autor.
  - **Visibilidad:** ver no requiere sesión; escribir y comentar sí, y después de entrar se regresa a la misma página.
  - **Nombre:** solo nombre e inicial del apellido.
  - **Seguridad:** todo el texto se escapa (sin `|safe`); la cita de otra persona da 404.
- **Pendiente:**
  - Consentimiento específico para publicar la reseña (ver Privacidad, sección 3).
  - ¿Debe el paciente poder borrar u ocultar su propia reseña sin eliminar su cuenta (derecho de cancelación, art. 23)? Hoy solo puede pedirlo por correo.
  - ¿Debe existir un procedimiento para que el especialista pida revisar una reseña que considere falsa o difamatoria? Hoy puede usar el formulario de Ayuda.
  - La revisión que pide el autor llega como incidencia de Ayuda ("Otro"). ¿Hace falta un plazo de respuesta o un tipo de incidencia propio?
  - ¿Es correcto que una reseña ocultada por lenguaje ofensivo, datos personales o contenido ilegal siga contando en el promedio? Se decidió así para que ocultar no sirva para mejorar la calificación de un especialista.
  - LFPC: las reseñas no pueden ser manipuladas por Physio ni por el especialista. Confirmar que estas reglas publicadas son suficientes.

### 8. Datos personales y privacidad

- **Base legal:** art. 8 LFPDPPP; art. 76 Bis, fr. I LFPC.
- **Pendiente:** ninguno adicional.

### 9. Conducta de los usuarios

- **En la app (quitar foto de perfil sin reporte):** en el panel, el Administrador con el doble factor verificado puede quitar la foto de un perfil desde su detalle (botón "Quitar foto de perfil") o desde la lista (acción del mismo nombre). Pide confirmación y solo funciona por POST con token CSRF. La foto se borra de la carpeta privada y el perfil muestra las iniciales. Queda en `RegistroAuditoria` (acción `quitar_foto`, número del perfil, quién y cuándo) y en el registro de seguridad (`admin_quitar_foto`, con números, nunca la imagen). **Motivo obligatorio y aviso (feature/pendientes-demo):** la confirmación pide un motivo de una lista cerrada (lenguaje o imagen ofensiva, no es una foto de la persona, muestra datos personales u otro); con "Otro" se pide texto libre de 10 a 200 caracteres, con la advertencia de no escribir quién reportó ni datos de salud. Al especialista le llega una notificación de tipo nuevo, "Foto de perfil retirada" (migración `0029_notificacion_foto_retirada`, solo cambia la lista de tipos), con el motivo y enlace a Mi perfil para subir otra; es la única notificación que lleva un motivo, y si es "Otro" lleva el texto del Administrador (escapado). **Dónde queda el motivo:** por decisión del equipo `RegistroAuditoria` no cambia y sigue sin guardar motivos; la categoría (nunca el texto libre) queda en el historial del panel de ese perfil (`LogEntry`) y en el registro de seguridad (`admin_quitar_foto ... motivo=<clave>`). El texto libre solo vive en la notificación, que se borra con la cuenta. Pendiente de revisar: ¿hace falta conservar el texto libre en otro lado como evidencia de la decisión?
- **Pendiente:** ¿se debe avisar al especialista (notificación o correo) y anotar el motivo, igual que cuando la foto se quita por un reporte?
- **Pendiente:** confirmar que las sanciones (retirar contenido, cancelar citas pendientes, suspender) son proporcionadas y no contravienen el art. 90 LFPC.

### 10. Limitación de responsabilidad

- **Base legal:** art. 90, fr. II y III LFPC: no son válidas las cláusulas que liberan o trasladan la responsabilidad civil del proveedor.
- **En la app:** el texto excluye la responsabilidad por la atención del especialista, que es un tercero. Además aclara que no limita los derechos de la LFPC ni la responsabilidad por actos propios.
- **Pendiente:** ¿la redacción es suficiente para que la cláusula sea válida?

### 11. Modificaciones

- **Base legal:** art. 90, fr. I LFPC: no es válida la modificación unilateral del contrato de adhesión.
- **En la app:** el texto promete avisar antes del cambio y permite eliminar la cuenta si no se está de acuerdo. **No existe un mecanismo para avisar ni para volver a aceptar.**
- **Pendiente:** ¿se debe pedir una nueva aceptación expresa con cada cambio importante? Eso requiere programar la re-aceptación.

### 12. Contacto, ley aplicable y jurisdicción

- **Base legal:** art. 90, fr. VI LFPC: no se puede someter al consumidor a tribunales extranjeros; art. 99 LFPC: PROFECO.
- **En la app:** tribunales de `[Ciudad de jurisdicción]`, sin perjuicio de PROFECO y de la Secretaría.
- **Pendiente:**
  - Definir la ciudad.
  - ¿Es válida una cláusula de jurisdicción en un contrato de adhesión con consumidores?

---

## Resumen de decisiones pendientes más importantes

1. Datos del responsable, el domicilio, el correo, la ciudad de jurisdicción y, posiblemente, un teléfono (art. 76 Bis, fr. III LFPC).
2. Si la casilla con cuenta autenticada cumple el "consentimiento expreso y por escrito" del art. 8 LFPDPPP.
3. Consentimiento de las cuentas creadas antes de este cambio.
4. Bloqueo de datos (art. 24) frente al borrado inmediato que hace la app hoy, y plazos de conservación de incidencias, registros de acceso y respaldos.
5. Aviso de privacidad simplificado en el registro (art. 16, fr. II).
6. Mecanismo para avisar los cambios y pedir una nueva aceptación (art. 15, fr. VI LFPDPPP; art. 90, fr. I LFPC).
7. Si comunicar los datos de la cita al especialista es una transferencia y qué requiere.
8. Edad mínima y menores de edad.
9. Quién responde por los descuentos de los códigos (art. 50 LFPC) y si el beneficio necesita condiciones escritas (art. 48 LFPC).
10. Proveedores (alojamiento, correo, Google Fonts) y sus contratos de encargo.
11. Condiciones para que el Administrador lea chats con datos de salud. Ya se registra quién abre cada conversación y cuándo (`RegistroAuditoria`, acción `consultar_chat`, sin copiar los mensajes); falta decidir las condiciones y por cuánto tiempo se conserva ese registro.
