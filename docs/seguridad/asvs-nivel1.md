# Lista de verificación OWASP ASVS, nivel 1

Basada en los capítulos de **OWASP ASVS 5.0** (mayo de 2025), revisada contra el código el
30 de noviembre de 2026. Cada renglón resume en nuestras palabras uno o varios requisitos
de nivel 1. **Antes de citar un número de requisito en la presentación, compruébenlo en el
documento oficial** (owasp.org/www-project-application-security-verification-standard):
aquí agrupamos por capítulo para que sea fácil de leer.

Estado: **Sí** = cumple · **Parcial** = cumple en parte · **No** = no cumple · **N/A** = no aplica.

## V1 Codificación y limpieza de datos

| Requisito | Estado | Dónde |
| --- | --- | --- |
| La salida se escapa según el contexto (HTML) | Sí | Plantillas de Django con autoescape; nunca `|safe` con datos de usuario |
| Nada de SQL armado con texto del usuario | Sí | Solo ORM (`tests_seguridad.InyeccionSQLTests`) |
| No se ejecutan comandos del sistema con datos del usuario | Sí | El único `subprocess` (respaldar) usa una lista fija, sin shell |

## V2 Validación y lógica del negocio

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Validación en el servidor de cada campo (tipo, largo, lista cerrada) | Sí | Formularios con campos explícitos, nunca `__all__` |
| Límites de la lógica (citas, reportes, códigos, chat) en el servidor y dentro de la transacción | Sí | `citas.py`, `reportes.py`, `promociones.py`, `chat.py` |
| Límite de intentos en funciones sensibles | Sí | axes, `limites.py`, Ayuda, chat, códigos, doble factor |

## V3 Seguridad en el navegador

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Content-Security-Policy | Parcial | `SECURE_CSP`: scripts solo del sitio, `object-src 'none'`, `frame-ancestors 'none'`. Los estilos permiten `'unsafe-inline'` (lo usa el panel de Django) |
| `X-Content-Type-Options: nosniff` | Sí | Django + vistas de imágenes |
| Protección contra iframes | Sí | `X-Frame-Options: DENY` y `frame-ancestors 'none'` |
| `Referrer-Policy` | Sí | `same-origin` |
| Cookies con `HttpOnly`, `SameSite` y `Secure` | Sí (con HTTPS) | `Secure` sola con `DEBUG=False`; en la wifi local por http hay que apagarla (PRESENTACION.md) |
| HSTS | No (en la demo) | Se activa con `SECURE_HSTS_SECONDS` solo cuando todo el sitio tenga HTTPS |
| Recursos de otros sitios con integridad (SRI) | Parcial | Solo Google Fonts (CSS que Google cambia, no admite SRI). Pendiente: servir Poppins desde el propio sitio |

## V4 API y servicios web

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Las rutas JSON no devuelven datos personales | Sí | Solo `/sesion/estado/` y los mensajes nuevos del chat (sin nombres ni correos) |
| Métodos HTTP correctos (cambios solo por POST) | Sí | `require_POST`; Salir solo por POST |

## V5 Manejo de archivos

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Tamaño máximo por archivo y por petición | Sí | 5 MB por foto; 413 arriba de 20 MB |
| Se revisa el contenido, no la extensión | Sí | Pillow abre y vuelve a dibujar; JPG/PNG solamente |
| Nombre de archivo propio y fuera de la carpeta pública | Sí | `uuid4`, `DOCUMENTOS_PRIVADOS_ROOT` |
| Se sirven con tipo correcto y sin que el navegador "adivine" | Sí | `Content-Type` fijo, `nosniff`, `Content-Disposition: inline` |
| Protección contra "bombas" de descompresión | Sí | Límite de 60 megapíxeles |

## V6 Autenticación

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Contraseña mínima de 8 o más | Sí | 10 caracteres |
| Se permiten contraseñas largas (64+) y cualquier carácter | Sí | Django no limita; prueba con 1 MB (`tests_seguridad`) |
| Lista de contraseñas comunes | Sí | `CommonPasswordValidator` (20 000) |
| No parecida al usuario | Sí | `UserAttributeSimilarityValidator` |
| Cambiar contraseña pide la actual | Sí | `CambiarContrasenaForm` |
| Límite de intentos de inicio de sesión | Sí | axes + límite por IP |
| Mismo mensaje si el usuario no existe | Sí | Entrar, recuperar contraseña, Olvidé mi usuario |
| No revelar cuentas en el registro | **Parcial** | Aviso genérico y mismo tiempo, pero quien prueba un correo usado ve que no puede registrarse con él (10 intentos por hora por IP). Arreglo completo: verificar el correo antes de crear la cuenta |
| Enlace de recuperación de un solo uso y con vencimiento | Sí | Token de Django (`PASSWORD_RESET_TIMEOUT`, 3 días por defecto) |
| Doble factor para cuentas privilegiadas | Sí | TOTP obligatorio para staff (`doble_factor.py`). Pacientes y especialistas no lo tienen (ASVS lo pide para todos solo en niveles más altos) |
| Avisar al usuario de cambios en su cuenta (contraseña, correo) | **No** | No se manda correo al cambiar la contraseña o el correo |

## V7 Manejo de sesión

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Id de sesión nuevo al iniciar sesión | Sí | `login()` de Django (prueba en `tests_seguridad_2`) |
| Salir invalida la sesión en el servidor | Sí | `LogoutView` (POST) borra la sesión (prueba) |
| Vencimiento por inactividad | Sí | 30 minutos (RNF-12) |
| Vencimiento absoluto | Parcial | 2 semanas (`SESSION_COOKIE_AGE` por defecto de Django) |
| Volver a pedir autenticación para acciones delicadas | Parcial | Eliminar cuenta y cambiar contraseña piden la contraseña; el panel pide el código del doble factor |

## V8 Autorización

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Cada objeto se revisa contra el usuario (sin IDOR) | Sí | Lo ajeno da 404; pruebas para citas, chats, reseñas, incidencias, imágenes, códigos, notificaciones y documentos |
| Rol, `is_staff` y verificación solo los cambia el administrador | Sí | Formularios con campos explícitos (prueba "no se puede ascender") |
| Permisos en el servidor, no solo ocultando botones | Sí | Mixins por rol (403) y consultas filtradas por dueño |

## V9 y V10 Tokens propios, OAuth y OIDC

N/A: la app usa la sesión de Django, sin JWT ni inicio de sesión con terceros.

## V11 Criptografía

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Algoritmos probados, nada inventado | Sí | Fernet (AES-128-CBC + HMAC-SHA256), PBKDF2, TOTP (RFC 6238), `secrets` |
| Números aleatorios seguros | Sí | `secrets`, `uuid4`, `pyotp.random_base32` |
| Claves fuera del código | Sí | `.env` (`SECRET_KEY`, `DOCUMENTOS_CLAVE`) |
| Rotación de claves | Sí | `python manage.py rotar_clave_documentos` con `DOCUMENTOS_CLAVE_ANTERIOR`; la app lee con las dos claves mientras tanto (`rotar-clave.md`) |

## V12 Comunicación segura

| Requisito | Estado | Dónde |
| --- | --- | --- |
| TLS en todas las conexiones | **No (demo local)** / Sí (túnel) | En la wifi local la app va por http. Con el túnel de Cloudflare va por https |

## V13 Configuración

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Sin modo de depuración en producción | Sí | `DEBUG=False` en modo presentación |
| No se anuncia la versión del servidor | Sí | `Server: Physio` |
| Secretos fuera del repositorio | Sí | `.env` ignorado; historial revisado |
| Dependencias sin vulnerabilidades conocidas | Sí | `pip-audit` sin hallazgos (repetir antes de cada entrega) |
| Usuario de base de datos con permisos mínimos | **No (todavía)** | La app usa `root`. Pasos en [respaldos.md](respaldos.md) |
| Panel de administración en ruta no adivinable | Sí | `ADMIN_URL` |

## V14 Protección de datos

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Datos sensibles cifrados en reposo | Parcial | Documentos e imágenes de reportes cifrados; mensajes del chat y datos de citas **no** |
| No guardar datos sensibles en la caché del navegador | Parcial | `no-store` en documentos, imágenes y pantallas del doble factor; las demás páginas con datos (citas, chat) no lo mandan |
| Datos sensibles fuera de la URL | Sí | El folio viaja en la sesión; el registro de seguridad no guarda lo que va después de `?` |
| Respaldos | Sí | `python manage.py respaldar`, con documentos cifrados y la clave aparte |

## V15 Código y arquitectura seguros

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Análisis estático sin hallazgos reales | Sí | bandit y semgrep (ver README.md) |
| Pruebas de seguridad automáticas | Sí | `tests_seguridad.py`, `tests_seguridad_2.py`, `tests_cifrado.py` |
| Operaciones concurrentes seguras (dos peticiones a la vez) | Sí | `select_for_update` y `UPDATE` condicional (citas, recordatorios, doble factor) |

## V16 Registro de seguridad y manejo de errores

| Requisito | Estado | Dónde |
| --- | --- | --- |
| Se registran fallos de autenticación, bloqueos y accesos denegados | Sí | `registros/seguridad.log` |
| Los registros no guardan contraseñas, tokens ni datos sensibles | Sí | Solo id de cuenta, IP, ruta sin consulta; huella para usuarios inexistentes (prueba) |
| Los registros no se pueden falsear con saltos de línea | Sí | `registro_seguridad.limpiar` (prueba) |
| Hora y zona en cada línea | Sí | Hora local de México (`TIME_ZONE`) |
| Errores sin detalles técnicos para el usuario | Sí | Páginas propias 400/403/404/413/500 |
| Alertas automáticas | **No** | Alguien tiene que revisar el archivo |

## Resumen de lo que falta

1. HTTPS en todo el sitio (y luego HSTS). En la demo: usar el túnel si se puede.
2. Usuario de MariaDB que no sea `root`.
3. Verificación de correo al registrarse (enumeración completa de cuentas).
4. Avisar por correo los cambios de contraseña y correo.
5. Decidir si se cifran los mensajes del chat.
6. Servir la fuente Poppins desde el propio sitio.
