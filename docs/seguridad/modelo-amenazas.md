# Modelo de amenazas (corto)

## Qué protegemos

| Activo | Por qué importa |
| --- | --- |
| Datos de salud: citas, mensajes del chat, reseñas, descripción de reportes | Datos personales sensibles (art. 2, fr. VI de la Ley) |
| Fotos del título y la cédula; imágenes de incidencias y evidencia | Documentos de identidad y capturas con datos personales |
| Cuentas, sobre todo la del administrador | El administrador ve documentos, chats (en el panel) y puede suspender cuentas |
| Disponibilidad de la página | La demo no se debe caer |

## Quién ataca

El profesor, con un navegador y herramientas (Burp, ZAP, scripts), en la misma red wifi
o por el túnel. Puede crear cuentas de paciente y especialista. **No** tiene acceso a la
computadora, a la base de datos ni al `.env`.

## Amenazas y protecciones

| # | Ataque | Protección | Lo que queda |
| --- | --- | --- | --- |
| 1 | Adivinar contraseñas | axes: 5 fallos por usuario + IP bloquean 15 min; 20 intentos por IP cada 5 min; contraseña de 10+ caracteres, no común, no parecida al usuario; PBKDF2 | Con muchas IP distintas puede seguir intentando, despacio |
| 2 | Averiguar qué cuentas existen | Entrar: mismo mensaje y mismo tiempo (Django cifra una contraseña de mentira). Recuperar contraseña y "Olvidé mi usuario": misma pantalla siempre. Registro: aviso genérico, mismo tiempo, 10 por IP por hora | El registro todavía deja saber si un correo está usado (ver ASVS). Se arregla del todo con verificación de correo |
| 3 | Robar la cuenta del administrador | Verificación en dos pasos (TOTP) obligatoria para el panel y para ver documentos; 5 códigos malos cada 15 min; códigos de un solo uso; panel en ruta secreta | Si roban el celular **y** la contraseña |
| 4 | Ver lo de otro cambiando el número (IDOR) | Cada vista busca el objeto entre los del usuario: lo ajeno da 404. Pruebas en `tests_seguridad.py` y `tests_seguridad_2.py` | — |
| 5 | Inyección SQL | Solo ORM, nunca SQL crudo | — |
| 6 | XSS | Plantillas escapan todo, nunca `|safe` con datos de usuario; CSP sin scripts en línea ni de otros sitios; cookies `HttpOnly` | `style-src 'unsafe-inline'` (lo pide el panel de Django) |
| 7 | CSRF | Token en todos los POST; cookies `SameSite=Lax`; `form-action 'self'` | — |
| 8 | Clickjacking | `X-Frame-Options: DENY` y `frame-ancestors 'none'` | — |
| 9 | Subir un archivo malicioso | Solo JPG/PNG validados con Pillow, re-guardados sin metadatos, 5 MB, nombre aleatorio, carpeta privada, servidos por una vista con permisos y `nosniff` | — |
| 10 | Tumbar la página con peticiones enormes | Más de 20 MB: 413 sin leer el cuerpo; límites de campos de Django (400) | — |
| 11 | Tumbar la página con muchas conexiones | Límites por IP en formularios | `runserver` abre un hilo por conexión: muchas conexiones lentas lo saturan. Para la demo, mejor `waitress` (ver PRESENTACION.md). La consulta del chat cada 1.5 s no tiene límite propio |
| 12 | Robar la sesión | Id nuevo al entrar; salir borra la sesión del servidor; cierre a los 30 min sin actividad; `HttpOnly`, `SameSite=Lax`, `Secure` con `DEBUG=False` | Por wifi sin HTTPS (http://192.168…), alguien en la misma red podría leer el tráfico. Con el túnel https no |
| 13 | Copiar la carpeta privada o un respaldo | Títulos, cédulas e imágenes de reportes **cifrados** (Fernet: AES-128 + HMAC); la clave solo en el `.env` y no va en el respaldo | Quien tenga la computadora con el `.env` tiene la clave. Los mensajes del chat no están cifrados en la base |
| 14 | Leer la base de datos | Contraseñas con PBKDF2; semilla del doble factor cifrada; códigos de respaldo solo como huella | Hoy la app entra a MariaDB como `root` (ver respaldos.md para cambiarlo) |
| 15 | Ver errores con detalles internos | Páginas 400/403/404/413/500 propias con `DEBUG=False`; sin versión en `Server` | — |
| 16 | Redirigir a otro sitio (`?next=`) | Solo rutas de este sitio; el administrador solo dentro del panel | — |
| 17 | Saltarse los límites inventando la IP | Solo se cree `CF-Connecting-IP` con `DETRAS_DE_CLOUDFLARE=True` | — |
| 18 | Que nadie se entere del ataque | Registro de seguridad (`registros/seguridad.log`): fallos, bloqueos, 400/403/413/429, errores al descifrar y cambios del administrador | No hay alertas automáticas: alguien tiene que leerlo |
| 19 | Librerías con fallas conocidas | `pip-audit` sin hallazgos el 30/11/2026 | Hay que repetirlo antes de cada entrega |

## Cifrado, en una frase por cosa

- **En el disco:** títulos, cédulas e imágenes de incidencias y reportes, con `DOCUMENTOS_CLAVE`.
  Fotos de perfil **sin** cifrar (son públicas).
- **En la base:** semilla del doble factor (cifrada); contraseñas y códigos de respaldo
  (hash, no se pueden descifrar). Mensajes del chat: **sin cifrar** (pendiente de decidir; ningún requisito escrito en el repositorio lo pide).
- **En la red:** solo con HTTPS (túnel o producción). En la wifi local va sin cifrar.
- **Respaldos:** los archivos van tal como están en el disco (cifrados). La clave se guarda aparte.
