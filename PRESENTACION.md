# Modo presentación (DEBUG=False en tu computadora)

En desarrollo usamos `DEBUG=True`. Si algo falla, Django muestra una página amarilla
con el código, las rutas de los archivos y parte de la configuración. Eso ayuda a
programar, pero en la presentación le daría pistas a quien intente atacar la página.

En el modo presentación:

- **Errores:** salen nuestras páginas 400, 403, 404, 413 y 500, sin detalles técnicos.
- **CSS y JS:** los sirve **WhiteNoise** (ya está en `requirements.txt` y en `MIDDLEWARE`).
  Con `DEBUG=False`, `runserver` ya no sirve los archivos estáticos.
- **Nombres de archivo:** cada CSS y JS lleva una "huella" en el nombre
  (`estilos.3f2a1b.css`), así el navegador nunca usa una versión vieja.
- **Servidor:** **waitress** en lugar de `runserver` (ver "Por qué waitress" abajo).

No hay que tocar el `.env`: las variables se ponen **solo en la ventana de PowerShell**
donde arrancas el servidor. Al cerrarla, todo vuelve a ser como antes.

## Pasos

Abre PowerShell en la carpeta del proyecto:

```powershell
venv\Scripts\activate
pip install -r requirements.txt        # instala waitress y WhiteNoise si no los tienes
python manage.py migrate

# Solo en esta ventana: modo producción
$env:DEBUG = 'False'

# Junta los CSS/JS (collectstatic) y arranca waitress en http://127.0.0.1:8000/
.\scripts\servir.ps1
```

El script **se niega a arrancar** si `DEBUG` no es `False` (no hace nada más y te dice
cómo arreglarlo). Para detener el servidor: `Ctrl+C`.

Si PowerShell dice que no puede ejecutar scripts, permite los scripts locales una sola
vez para tu usuario: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

### Con el túnel de Cloudflare (https://algo.trycloudflare.com)

Necesitas `cloudflared` (una sola vez): `winget install --id Cloudflare.cloudflared`.
Usa **dos ventanas** de PowerShell:

```powershell
# Ventana 1: abre el túnel hacia tu computadora
cloudflared tunnel --url http://127.0.0.1:8000
```

Entre los mensajes sale una dirección como `https://palabras-al-azar.trycloudflare.com`.
Cópiala (solo el dominio, sin `https://`) y en la otra ventana:

```powershell
# Ventana 2: Physio detrás del túnel
venv\Scripts\activate
$env:DEBUG = 'False'
.\scripts\servir.ps1 -Tunel palabras-al-azar.trycloudflare.com
```

Con `-Tunel`, solo en esa ventana, el script activa `DETRAS_DE_CLOUDFLARE` y
`TUNEL_DOMINIO`. Con eso Django:

- acepta ese dominio exacto (`ALLOWED_HOSTS` y `CSRF_TRUSTED_ORIGINS`), y ningún otro
  `*.trycloudflare.com`;
- sabe que la visita llegó por https (`SECURE_PROXY_SSL_HEADER`) y usa cookies `Secure`;
- toma la IP real de cada visitante del encabezado `CF-Connecting-IP` (axes, límites por IP
  y registro de seguridad). Sin `-Tunel` ese encabezado se ignora, para que nadie pueda
  inventarse otra IP;
- arma los enlaces de los correos (Restablecer contraseña) con `https://<tu túnel>`.

El dominio del túnel rápido **cambia cada vez** que abres `cloudflared`: vuelve a correr
el script con el nuevo. Comparte con el profesor la dirección `https://...` del túnel.
Tu computadora debe seguir encendida y sin suspenderse durante la demo.

No actives `SECURE_SSL_REDIRECT` ni `SECURE_HSTS_SECONDS`: tu computadora sigue
hablando http con el túnel, y HSTS haría que el navegador ya no deje abrir
`http://127.0.0.1`.

### Si otros se conectan desde su celular (misma red wifi, sin túnel)

1. Busca tu IP con `ipconfig` (por ejemplo, `192.168.1.50`).
2. Agrégala a `ALLOWED_HOSTS` y arranca escuchando en la red:

```powershell
$env:DEBUG = 'False'
$env:ALLOWED_HOSTS = '127.0.0.1,localhost,192.168.1.50'
$env:SITIO_URL = 'http://192.168.1.50:8000'   # para los enlaces de los correos
.\scripts\servir.ps1 -Red
```

Con `-Red` el script apaga las cookies `Secure` en esa ventana (por la wifi la app va por
http y el celular no las aceptaría). Los demás abren `http://192.168.1.50:8000/`. Si Windows
pregunta por el firewall, permite solo **redes privadas**. Ojo: por la wifi la app va sin
cifrar. Si se puede, usa el túnel de Cloudflare (https).

## Cómo comprobar que funciona

| Prueba | Qué debe pasar |
| --- | --- |
| Abrir `http://127.0.0.1:8000/no-existe/` | La página "No encontramos esta página" de Physio, sin la lista de rutas de Django |
| Ver el código fuente de la página (Ctrl+U) | `estilos.css` aparece con una huella: `estilos.<letras>.css` |
| Entrar 5 veces con una contraseña mala | "Demasiados intentos..." (bloqueo de 15 minutos de axes) |
| Abrir `http://127.0.0.1:8000/admin/` | 404: el panel vive en la ruta `ADMIN_URL` del `.env` |

Si la página sale **sin estilos**, olvidaste el paso 2 (`collectstatic`).
Si sale **"Bad Request (400)"** o nuestra página 400, la dirección que usaste no está
en `ALLOWED_HOSTS`.

## Volver a desarrollo

Cierra esa ventana de PowerShell, o escribe:

```powershell
Remove-Item Env:DEBUG, Env:ALLOWED_HOSTS, Env:DETRAS_DE_CLOUDFLARE, Env:TUNEL_DOMINIO, Env:SITIO_URL, Env:SESSION_COOKIE_SECURE, Env:CSRF_COOKIE_SECURE -ErrorAction SilentlyContinue
```

## Día de la demo: todo un salón detrás de la misma IP

Por el túnel, la app ve la IP pública de cada visitante. Si unas 40 personas entran desde
la red de la escuela, todas tienen **la misma IP** y los límites por IP las cuentan como
una sola. Ese día, agrega al `.env` (o pon con `$env:...` en la ventana del servidor):

```
LIMITE_PETICIONES_POR_MINUTO=4000
REGISTRO_MAX_POR_HORA=150
ENTRAR_MAX_POR_IP=200
RECUPERAR_MAX_POR_HORA=40
AYUDA_MAX_POR_HORA=100
```

| Variable | Normal | Demo | Por qué |
| --- | --- | --- | --- |
| `LIMITE_PETICIONES_POR_MINUTO` | 240 | 4000 | Cada persona hace hasta ~60 por minuto con el chat abierto (los CSS y JS no cuentan); 40 × 60 = 2400, más margen |
| `REGISTRO_MAX_POR_HORA` | 10 | 150 | 40 cuentas nuevas; cada envío con errores también cuenta |
| `ENTRAR_MAX_POR_IP` (cada 5 min) | 20 | 200 | 40 personas entrando al mismo tiempo, con contraseñas mal escritas |
| `RECUPERAR_MAX_POR_HORA` | 5 | 40 | Por si varios prueban "Olvidé mi contraseña" |
| `AYUDA_MAX_POR_HORA` | 5 | 100 | Cada formulario de Ayuda (incidencia, "Olvidé mi usuario", seguimiento) lleva su contador; 40 personas, y un envío con errores (o sin foto válida) también cuenta |

Lo que **no** cambia: axes sigue bloqueando cada pareja usuario + IP a los 5 fallos (un
compañero que falla no bloquea a los demás), la espera creciente por usuario, los límites
por cuenta (chat, reseñas...), las 5 incidencias en 24 horas por cuenta con sesión y los
3 correos por hora a la misma dirección. Después de la demo, borra esas líneas del `.env`
y reinicia el servidor (los valores se leen al arrancar).

## Si alguien queda esperando para entrar

Después de 10 intentos fallidos con un mismo usuario (sumando todas las IP), Entrar pide
esperar entre intentos: 1, 2, 4... hasta 60 segundos. Nunca bloquea por completo, y en el
navegador donde la persona ya había entrado antes no hay espera. Para quitarla al
instante (no hace falta reiniciar: los intentos están en la base de datos):

- **Panel interno:** Usuarios, marca la cuenta, acción **"Quitar la espera de inicio de
  sesión"**.
- **Terminal:** `python manage.py axes_reset_username <usuario>` (también quita el bloqueo
  de axes de esa cuenta en todas las IP). Para quitarlo a todos: `python manage.py axes_reset`.

Reiniciar el servidor **no** la quita (no vive en la memoria); sí borra los contadores por
IP (límite general, registros, Entrar, Recuperar), que están en la memoria del proceso.

## Por qué waitress y no runserver

`runserver` es para programar: abre un hilo nuevo por cada conexión, sin límite, así que
muchas conexiones lentas a propósito lo saturan. `scripts\servir.ps1` corre
`python manage.py servir` (`usuarios/management/commands/servir.py`), que usa
**waitress** con:

| Ajuste | Valor | Para qué |
| --- | --- | --- |
| Hilos | 8 | Número fijo: muchas peticiones esperan en fila en vez de tumbar la computadora |
| Conexiones abiertas | 200 como máximo | Las demás se rechazan |
| Conexión sin actividad | se cierra a los 30 s | Contra quien abre conexiones y no manda nada ("slowloris") |
| Encabezados | 64 KB como máximo | Contra encabezados gigantes |
| Cuerpo de la petición | 21 MB como máximo | También corta los envíos "chunked" que no dicen su tamaño |
| Dirección | solo `127.0.0.1` | Desde fuera solo se llega por el túnel (o por la wifi con `-Red`) |
| Errores | nunca se mandan al navegador | Igual que `DEBUG=False` |

## Correo de verdad (Gmail)

Si el `.env` tiene `EMAIL_HOST_USER` y `EMAIL_HOST_PASSWORD`, los correos (restablecer
contraseña, "Olvidé mi usuario", recordatorios) se mandan por Gmail (TLS, puerto 587).
Si no, salen en la terminal como antes. Si Gmail falla, la página no se cae: queda
`correo_fallido` en `registros/seguridad.log` (sin la dirección ni la contraseña).

Configurarlo (una sola vez, mejor con una cuenta de Gmail solo para el proyecto):

1. Entra a esa cuenta en <https://myaccount.google.com/security> y activa la
   **Verificación en dos pasos** (sin ella Google no deja crear contraseñas de aplicación).
2. Abre <https://myaccount.google.com/apppasswords>, escribe un nombre (por ejemplo
   `Physio`) y presiona **Crear**. Copia las 16 letras que aparecen (solo se ven una vez).
3. En tu `.env` (no en `.env.example`) pon, sin espacios entre las letras:
   ```
   EMAIL_HOST_USER=la-cuenta@gmail.com
   EMAIL_HOST_PASSWORD=las16letrasjuntas
   ```
4. Pruébalo (el comando lee el `.env` al arrancar, no hace falta reiniciar nada más):
   ```powershell
   venv\Scripts\activate
   python manage.py probar_correo otra-direccion@ejemplo.com
   ```
   Dice qué servidor y qué cuenta usa (nunca la contraseña) y termina con
   **"Correo enviado"** o con **"NO se envió el correo"** y el motivo (contraseña
   rechazada, sin internet, puerto bloqueado...). Si dice "Correo de consola", te faltó
   alguna de las dos líneas del paso 3.
5. Si el servidor ya estaba corriendo, reinícialo para que use el correo nuevo.

Si la red de la escuela bloquea el puerto 587, `probar_correo` dirá que el servidor no
respondió: prueba con los datos del celular. Si cambias la contraseña de la cuenta de
Google, las contraseñas de aplicación dejan de servir: crea otra.

## Qué protege la app (para explicarlo en la presentación)

Las pruebas están en `usuarios/tests_seguridad.py`, `usuarios/tests_seguridad_2.py` y
`usuarios/tests_seguridad_3.py` (prueba de ataque), y se corren con
`python manage.py test usuarios.tests_seguridad usuarios.tests_seguridad_2 usuarios.tests_seguridad_3 --noinput`.
El modelo de amenazas y la lista OWASP ASVS están en `docs/seguridad/`.

| Ataque | Protección |
| --- | --- |
| Inyección SQL en el buscador | Solo ORM de Django: el texto viaja como dato, nunca como SQL |
| XSS (meter `<script>` en reseñas, chat, nombres) | Las plantillas escapan todo, y la cabecera Content-Security-Policy solo deja correr JS del propio sitio |
| Cambiar el número de la dirección (IDOR) | Cada vista busca el objeto entre los del usuario: lo ajeno da 404 |
| Fuerza bruta en Entrar | axes (5 fallos por usuario + IP) y 20 envíos por IP cada 5 minutos |
| Crear miles de cuentas | 10 registros por IP por hora |
| Subir un archivo que no es imagen | Pillow lo abre y lo vuelve a dibujar: solo JPG/PNG reales, máximo 5 MB, nombre aleatorio, carpeta privada |
| Mandar archivos gigantes | Más de 20 MB se rechaza (413) antes de recibirlo; waitress corta también los envíos "chunked" |
| Imágenes trampa (bomba de descompresión, archivo renombrado, datos escondidos) | Se revisa el contenido y las medidas antes de abrirla, y se guarda una imagen nueva solo con los píxeles (sin GPS ni metadatos) |
| Llenar la app de spam | Límites por cuenta en chat, reseñas, comentarios, reportes, incidencias y envío de documentos (`usuarios/limites.py`) |
| Usar la app para llenar de correos a alguien | Recuperar contraseña: 5 por IP y 3 por correo cada hora; la pantalla dice lo mismo exista o no la cuenta |
| Robar la cuenta con un enlace viejo | El enlace de Restablecer contraseña caduca en 1 hora y sirve una sola vez |
| Host falso para envenenar los enlaces del correo | Solo se aceptan los dominios de `ALLOWED_HOSTS` y el enlace se arma con `SITIO_URL` |
| Búsquedas de miles de caracteres | El buscador recorta a 100 caracteres y 10 palabras y pagina de 10 en 10; en el panel interno, más de 2048 caracteres después de "?" se rechaza (400) |
| Muchas peticiones seguidas | Más de 240 por minuto desde la misma IP (ajustable en el `.env`; los archivos estáticos no cuentan): 429 "Vas demasiado rápido" sin tocar la base de datos |
| Fuerza bruta contra una cuenta desde muchas IP | Después de 10 fallos con el mismo usuario, espera creciente entre intentos (hasta 60 s), también en el panel interno; el dueño en su navegador conocido no espera |
| Inventarse otra IP para saltarse los límites | `CF-Connecting-IP` solo se cree con el túnel activo y si la conexión viene de cloudflared |
| Formularios desde otra página (CSRF) | Token CSRF en todos los POST, y no se puede meter en un iframe |
| Errores con detalles técnicos | Con DEBUG=False, páginas propias sin detalles y sin la versión del servidor |
| Robar la cuenta del administrador | Además de la contraseña, código de 6 dígitos de una app (doble factor) para el panel y los documentos |
| Averiguar qué cuentas existen | Mismo mensaje y mismo tiempo en Entrar y en Recuperar contraseña |
| Copiar los archivos privados | Títulos, cédulas e imágenes de reportes cifrados en el disco y en los respaldos |
| Que el ataque pase sin que nadie lo note | `registros/seguridad.log`: intentos fallidos, bloqueos, 400/403/413/429 |
