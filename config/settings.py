"""Configuración de Physio. Los secretos y ajustes por entorno vienen del .env."""

import sys
from pathlib import Path
from decouple import Csv, config
BASE_DIR = Path(__file__).resolve().parent.parent


SECRET_KEY = config('SECRET_KEY')

DEBUG = config('DEBUG', default=True, cast=bool)

# True solo con "python manage.py test" (MD5, clave falsa, registros apagados...)
EN_PRUEBAS = sys.argv[1:2] == ['test']

SECURE_SSL_REDIRECT = config('SECURE_SSL_REDIRECT', default=False, cast=bool)
# Los navegadores no aceptan cookies Secure en http://192.168.x.x: para la demo por wifi
# se apagan desde el .env o la terminal (ver PRESENTACION.md).
SESSION_COOKIE_SECURE = config('SESSION_COOKIE_SECURE', default=not DEBUG, cast=bool)
CSRF_COOKIE_SECURE = config('CSRF_COOKIE_SECURE', default=not DEBUG, cast=bool)
# Un XSS no puede robar las cookies. sesion.js toma el token CSRF de data-csrf, no de la cookie.
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
# Lax: bloquea POST de otros sitios, pero permite abrir el enlace del correo con sesión.
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'

# Valores por defecto de Django, escritos aquí para que se vean (una prueba los vigila).
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'
SECURE_REFERRER_POLICY = 'same-origin'
SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin'
# Activar HSTS solo cuando todo el sitio tenga HTTPS: el navegador ya no deja volver a http.
SECURE_HSTS_SECONDS = config('SECURE_HSTS_SECONDS', default=0, cast=int)
CSRF_FAILURE_VIEW = 'usuarios.views.error_csrf'

ALLOWED_HOSTS = config('ALLOWED_HOSTS', default='127.0.0.1,localhost', cast=Csv())

# Necesario con un túnel https, por ejemplo https://algo.trycloudflare.com
CSRF_TRUSTED_ORIGINS = config('CSRF_TRUSTED_ORIGINS', default='', cast=Csv())

# Solo con Cloudflare se confía en CF-Connecting-IP para la IP real.
DETRAS_DE_CLOUDFLARE = config('DETRAS_DE_CLOUDFLARE', default=False, cast=bool)
TUNEL_DOMINIO = config('TUNEL_DOMINIO', default='')

# Ajustes del túnel en config/cloudflare.py. SITIO_URL (enlaces de los correos) se arma
# aquí y no con el encabezado Host, para que nadie pueda cambiarla.
from config.cloudflare import ajustes_cloudflare  # noqa: E402

_TUNEL = ajustes_cloudflare(
    activo=DETRAS_DE_CLOUDFLARE,
    dominio=TUNEL_DOMINIO,
    allowed_hosts=ALLOWED_HOSTS,
    csrf_trusted_origins=CSRF_TRUSTED_ORIGINS,
    session_cookie_secure=SESSION_COOKIE_SECURE,
    csrf_cookie_secure=CSRF_COOKIE_SECURE,
    sitio_url=config('SITIO_URL', default='http://127.0.0.1:8000'),
)
ALLOWED_HOSTS = _TUNEL['ALLOWED_HOSTS']
CSRF_TRUSTED_ORIGINS = _TUNEL['CSRF_TRUSTED_ORIGINS']
SESSION_COOKIE_SECURE = _TUNEL['SESSION_COOKIE_SECURE']
CSRF_COOKIE_SECURE = _TUNEL['CSRF_COOKIE_SECURE']
SECURE_PROXY_SSL_HEADER = _TUNEL['SECURE_PROXY_SSL_HEADER']
SITIO_URL = _TUNEL['SITIO_URL']


INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'axes',
    'usuarios',
]
AUTH_USER_MODEL = 'usuarios.Usuario'

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # Va arriba para registrar también lo que cortan los middleware de abajo
    'usuarios.middleware.RegistroSeguridadMiddleware',
    'usuarios.middleware.EncabezadosSeguridadMiddleware',
    'django.middleware.csp.ContentSecurityPolicyMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    # Antes de leer el cuerpo: rechaza con 413 lo que pase de PETICION_MAX_BYTES
    'usuarios.middleware.LimiteTamanoPeticionMiddleware',
    'usuarios.middleware.LimiteGeneralMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'usuarios.middleware.SesionInactivaMiddleware',  # RNF-12
    'usuarios.middleware.DobleFactorMiddleware',
    'usuarios.middleware.AdministradorAlPanelMiddleware',
    'usuarios.middleware.PanelRecienEnviadoMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'axes.middleware.AxesMiddleware',  # siempre al final
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'usuarios.context_processors.nombre_app',
                'usuarios.context_processors.solicitudes_pendientes',
                'usuarios.context_processors.mensajes_sin_leer',
                'usuarios.context_processors.notificaciones_sin_leer',
                'usuarios.context_processors.version_estaticos',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': config('DB_NAME'),
        'USER': config('DB_USER'),
        'PASSWORD': config('DB_PASSWORD'),
        'HOST': config('DB_HOST'),
        'PORT': config('DB_PORT'),
        'OPTIONS': {'charset': 'utf8mb4'},
    }
}


# Si cambian estas reglas, actualizar AYUDA_CONTRASENA en usuarios/forms.py.
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 10},
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# MD5 SOLO en las pruebas, para que no tarden: PBKDF2 es lento a propósito. Nunca en
# runserver ni producción; usuarios/tests_ajustes.py lo vigila.
if sys.argv[1:2] == ['test']:
    PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']


LANGUAGE_CODE = 'es-mx'

TIME_ZONE = 'America/Mexico_City'

USE_I18N = True

USE_TZ = True


STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

# Producción: nombres con huella (estilos.3f2a1b.css) para que el navegador no use una
# copia vieja; necesita collectstatic. En desarrollo la versión la pone version_estaticos.
# En las pruebas no se usa porque no hay collectstatic.
STORAGES_PRODUCCION = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'usuarios.estaticos.EstaticosConHuella'},
}
if not DEBUG and sys.argv[1:2] != ['test']:
    STORAGES = STORAGES_PRODUCCION


NOMBRE_APP = 'Physio'
# Vacío: la barra superior muestra el texto de NOMBRE_APP.
LOGO_APP = ''

LOGIN_URL = 'entrar'
LOGIN_REDIRECT_URL = 'inicio'
LOGOUT_REDIRECT_URL = 'inicio'
SESION_INACTIVIDAD_MINUTOS = 30  # RNF-12


# Correo: SMTP si el .env trae usuario y contraseña; si no, a la terminal; en pruebas,
# en memoria. Django 6.1 no permite EMAIL_HOST_USER junto con MAILERS, por eso aquí se
# llama CORREO_USUARIO y la contraseña solo vive dentro de MAILERS.
CORREO_USUARIO = config('EMAIL_HOST_USER', default='')
if EN_PRUEBAS:
    MAILERS = {'default': {'BACKEND': 'django.core.mail.backends.locmem.EmailBackend'}}
elif CORREO_USUARIO and config('EMAIL_HOST_PASSWORD', default=''):
    MAILERS = {
        'default': {
            'BACKEND': 'django.core.mail.backends.smtp.EmailBackend',
            'OPTIONS': {
                'host': config('EMAIL_HOST', default='smtp.gmail.com'),
                'port': config('EMAIL_PORT', default=587, cast=int),
                'username': CORREO_USUARIO,
                'password': config('EMAIL_HOST_PASSWORD'),
                'use_tls': True,
                'timeout': 10,     # si el servidor no responde, la página no se queda colgada
            },
        },
    }
else:
    MAILERS = {'default': {'BACKEND': 'django.core.mail.backends.console.EmailBackend'}}
# Gmail exige que el remitente sea la misma cuenta.
DEFAULT_FROM_EMAIL = (f'{NOMBRE_APP} <{CORREO_USUARIO}>' if CORREO_USUARIO
                      else f'{NOMBRE_APP} <no-responder@physio.local>')
# En otro hilo: la respuesta tarda lo mismo exista o no la cuenta, así el tiempo no
# revela qué correos están registrados.
CORREO_EN_SEGUNDO_PLANO = not EN_PRUEBAS

# 1 hora en vez de los 3 días de Django.
PASSWORD_RESET_TIMEOUT = 60 * 60

# Más espacio que las 300 entradas de Django: con muchas IP alguien podría llenar la
# caché y borrar los contadores de límites de los demás.
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'OPTIONS': {'MAX_ENTRIES': 50_000},
    },
}


# Bloqueo por intentos fallidos (django-axes, RNF-16)
from datetime import timedelta  # noqa: E402

AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesStandaloneBackend',  # debe ir primero
    'django.contrib.auth.backends.ModelBackend',
]
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=15)
# Usuario + IP: nadie puede bloquear la cuenta de otra persona desde su IP.
AXES_LOCKOUT_PARAMETERS = [['username', 'ip_address']]
AXES_CLIENT_IP_CALLABLE = 'usuarios.ip.obtener_ip'
AXES_RESET_ON_SUCCESS = True
AXES_LOCKOUT_TEMPLATE = 'usuarios/bloqueado.html'

# Límites por IP. Si un salón entero comparte IP, súbelos en el .env (PRESENTACION.md).
RECUPERAR_MAX_POR_HORA = config('RECUPERAR_MAX_POR_HORA', default=5, cast=int)
# axes bloquea usuario + IP; esto frena a quien prueba una contraseña con cientos de usuarios.
ENTRAR_MAX_POR_IP = config('ENTRAR_MAX_POR_IP', default=20, cast=int)
ENTRAR_VENTANA_SEGUNDOS = 5 * 60
REGISTRO_MAX_POR_HORA = config('REGISTRO_MAX_POR_HORA', default=10, cast=int)
# Cada formulario de Ayuda tiene su propio contador (usuarios/views_ayuda.py).
AYUDA_MAX_POR_HORA = config('AYUDA_MAX_POR_HORA', default=5, cast=int)
# Una persona con el chat abierto hace unas 45 por minuto. Los estáticos no cuentan.
LIMITE_PETICIONES_POR_MINUTO = config('LIMITE_PETICIONES_POR_MINUTO', default=240, cast=int)

# La petición legítima más grande es una incidencia con 3 fotos de 5 MB. Lo que pase de
# aquí se rechaza sin leerlo, para no llenar el disco con archivos temporales.
PETICION_MAX_BYTES = 20 * 1024 * 1024
# Solo para el panel interno; el buscador público ya recorta a 100 caracteres.
CONSULTA_MAX_CARACTERES = 2048
# Apagado en pruebas: cientos de pruebas piden páginas desde la misma IP en un minuto.
LIMITE_GENERAL_ACTIVO = not EN_PRUEBAS

# CSP: segunda defensa contra XSS, solo se ejecutan scripts de este sitio.
# 'unsafe-inline' en estilos porque el panel de Django los usa.
from django.utils.csp import CSP  # noqa: E402

SECURE_CSP = {
    'default-src': [CSP.SELF],
    'script-src': [CSP.SELF],
    'style-src': [CSP.SELF, CSP.UNSAFE_INLINE, 'https://fonts.googleapis.com'],
    'font-src': [CSP.SELF, 'https://fonts.gstatic.com'],
    # blob: vista previa de la foto de perfil antes de subirla (foto-perfil.js)
    'img-src': [CSP.SELF, 'data:', 'blob:'],
    'connect-src': [CSP.SELF],
    'form-action': [CSP.SELF],
    'frame-ancestors': [CSP.NONE],
    'base-uri': [CSP.SELF],
    'object-src': [CSP.NONE],
}

# Documentos de verificación: carpeta privada, sin URL pública. Solo se ven con la
# vista ver_documento, que revisa permisos.
DOCUMENTOS_PRIVADOS_ROOT = config(
    'DOCUMENTOS_PRIVADOS_ROOT', default=str(BASE_DIR / 'privado' / 'documentos'))
DOCUMENTO_MAX_BYTES = 5 * 1024 * 1024

# Cifra en disco título y cédula (RNF-04). Sin clave nunca se guarda sin cifrar
# (usuarios/almacen.py). Si se pierde, las fotos no se pueden recuperar.
DOCUMENTOS_CLAVE = config('DOCUMENTOS_CLAVE', default='')
if not DOCUMENTOS_CLAVE and sys.argv[1:2] == ['test']:
    # Solo para pruebas; "python manage.py check" avisa si alguien la copia al .env.
    DOCUMENTOS_CLAVE = 'ikw-lt6J9trHy9CFn4QrfuA4dPXhoeJHLJ5nNePYiI0='
# Clave vieja, solo mientras corre rotar_clave_documentos (docs/seguridad/rotar-clave.md).
DOCUMENTOS_CLAVE_ANTERIOR = config('DOCUMENTOS_CLAVE_ANTERIOR', default='')

# Doble factor del panel. Se apaga solo en pruebas (el panel entra con force_login);
# usuarios/tests_seguridad_2.py vigila que fuera de las pruebas esté encendido.
DOBLE_FACTOR_ADMIN = not EN_PRUEBAS

# registros/seguridad.log: nunca guarda contraseñas, códigos, claves ni datos sensibles.
REGISTROS_DIR = Path(config('REGISTROS_DIR', default=str(BASE_DIR / 'registros')))
if not EN_PRUEBAS:
    REGISTROS_DIR.mkdir(parents=True, exist_ok=True)

# Las peticiones y los errores 404/500 salen siempre en la terminal, también con
# DEBUG=False, para tener pistas en la presentación. Nunca llegan al navegador.
CONSOLA = {'class': 'logging.NullHandler'} if EN_PRUEBAS else {'class': 'logging.StreamHandler'}

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'seguridad': {'format': '{asctime} {levelname} {message}', 'style': '{'},
        'servidor': {'()': 'django.utils.log.ServerFormatter',
                     'format': '[{server_time}] {message}', 'style': '{'},
    },
    'handlers': {
        'consola': CONSOLA,
        'consola_servidor': {**CONSOLA, 'formatter': 'servidor'},
        'archivo_seguridad': {'class': 'logging.NullHandler'} if EN_PRUEBAS else {
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': str(REGISTROS_DIR / 'seguridad.log'),
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 10,
            'encoding': 'utf-8',
            'delay': True,
            'formatter': 'seguridad',
        },
    },
    'loggers': {
        'django.server': {'handlers': ['consola_servidor'], 'level': 'INFO', 'propagate': False},
        # Sin propagate, con DEBUG=True el error saldría dos veces
        'django.request': {'handlers': ['consola'], 'level': 'WARNING', 'propagate': False},
        'usuarios': {'handlers': ['consola'], 'level': 'WARNING', 'propagate': False},
        'seguridad': {'handlers': ['archivo_seguridad'], 'level': 'INFO', 'propagate': False},
        'django.security': {'handlers': ['archivo_seguridad'], 'level': 'WARNING'},
    },
}
