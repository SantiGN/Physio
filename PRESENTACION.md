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

No hay que tocar el `.env`: las variables se ponen **solo en la ventana de PowerShell**
donde arrancas el servidor. Al cerrarla, todo vuelve a ser como antes.

## Pasos

Abre PowerShell en la carpeta del proyecto:

```powershell
venv\Scripts\activate
pip install -r requirements.txt        # instala WhiteNoise si todavía no lo tienes
python manage.py migrate

# 1. Solo en esta ventana: modo producción
$env:DEBUG = 'False'
$env:ALLOWED_HOSTS = '127.0.0.1,localhost'

# 2. Junta los CSS/JS en staticfiles/ (repítelo cada vez que cambie un CSS o JS)
python manage.py collectstatic --noinput

# 3. Arranca
python manage.py runserver
```

Abre <http://127.0.0.1:8000/>.

### Si otros se conectan desde su celular (misma red wifi)

1. Busca tu IP con `ipconfig` (por ejemplo, `192.168.1.50`).
2. Agrégala a `ALLOWED_HOSTS` y arranca escuchando en la red:

```powershell
$env:ALLOWED_HOSTS = '127.0.0.1,localhost,192.168.1.50'
# Con DEBUG=False las cookies son "Secure" (solo viajan por https). El navegador las
# acepta en http://127.0.0.1, pero NO en http://192.168.1.50: sin esto nadie podría
# iniciar sesión desde el celular. Solo en esta ventana.
$env:SESSION_COOKIE_SECURE = 'False'
$env:CSRF_COOKIE_SECURE = 'False'
python manage.py runserver 0.0.0.0:8000
```

Los demás abren `http://192.168.1.50:8000/`. Si Windows pregunta por el firewall,
permite solo **redes privadas**. Ojo: por la wifi la app va sin cifrar (http). Si se puede,
usa el túnel de Cloudflare (https).

### Si usas un túnel de Cloudflare (dirección https://algo.trycloudflare.com)

```powershell
$env:ALLOWED_HOSTS = '127.0.0.1,localhost,algo.trycloudflare.com'
$env:CSRF_TRUSTED_ORIGINS = 'https://algo.trycloudflare.com'
$env:DETRAS_DE_CLOUDFLARE = 'True'     # la IP real sale de CF-Connecting-IP (límites de intentos)
```

Las cookies `Secure` ya se encienden solas con `DEBUG=False` (el túnel es https).

No actives `SECURE_SSL_REDIRECT` ni `SECURE_HSTS_SECONDS`: tu computadora sigue
hablando http con el túnel, y HSTS haría que el navegador ya no deje abrir
`http://127.0.0.1`.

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
Remove-Item Env:DEBUG, Env:ALLOWED_HOSTS
```

## Servidor: runserver o waitress

Para la presentación basta `runserver`: es lo que ya conocen y con WhiteNoise sirve
todo. Django avisa que no es un servidor de producción. La razón principal es que
abre un hilo nuevo por cada conexión, sin límite, así que muchas conexiones lentas
a propósito lo pueden saturar.

Si quieren algo más resistente para la demo, **waitress** funciona en Windows, usa un
número fijo de hilos y limita el tamaño de lo que recibe. No está en
`requirements.txt`. Si deciden usarlo, agréguenlo en su propia rama:

```powershell
pip install waitress
waitress-serve --listen=127.0.0.1:8000 --threads=8 --max-request-body-size=20971520 config.wsgi:application
```

Usa las mismas variables `$env:...` y el mismo `collectstatic` de arriba.

## Qué protege la app (para explicarlo en la presentación)

Las pruebas están en `usuarios/tests_seguridad.py` y `usuarios/tests_seguridad_2.py`, y se
corren con `python manage.py test usuarios.tests_seguridad usuarios.tests_seguridad_2 --noinput`.
El modelo de amenazas y la lista OWASP ASVS están en `docs/seguridad/`.

| Ataque | Protección |
| --- | --- |
| Inyección SQL en el buscador | Solo ORM de Django: el texto viaja como dato, nunca como SQL |
| XSS (meter `<script>` en reseñas, chat, nombres) | Las plantillas escapan todo, y la cabecera Content-Security-Policy solo deja correr JS del propio sitio |
| Cambiar el número de la dirección (IDOR) | Cada vista busca el objeto entre los del usuario: lo ajeno da 404 |
| Fuerza bruta en Entrar | axes (5 fallos por usuario + IP) y 20 envíos por IP cada 5 minutos |
| Crear miles de cuentas | 10 registros por IP por hora |
| Subir un archivo que no es imagen | Pillow lo abre y lo vuelve a dibujar: solo JPG/PNG reales, máximo 5 MB, nombre aleatorio, carpeta privada |
| Mandar archivos gigantes | Más de 20 MB se rechaza (413) antes de recibirlo |
| Formularios desde otra página (CSRF) | Token CSRF en todos los POST, y no se puede meter en un iframe |
| Errores con detalles técnicos | Con DEBUG=False, páginas propias sin detalles y sin la versión del servidor |
| Robar la cuenta del administrador | Además de la contraseña, código de 6 dígitos de una app (doble factor) para el panel y los documentos |
| Averiguar qué cuentas existen | Mismo mensaje y mismo tiempo en Entrar y en Recuperar contraseña |
| Copiar los archivos privados | Títulos, cédulas e imágenes de reportes cifrados en el disco y en los respaldos |
| Que el ataque pase sin que nadie lo note | `registros/seguridad.log`: intentos fallidos, bloqueos, 400/403/413/429 |
