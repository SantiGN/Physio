"""python manage.py servir: la app con waitress para la presentación (modo producción).

Lo arranca scripts/servir.ps1 (después de collectstatic). Por qué waitress y no runserver:
- runserver abre un hilo nuevo por CADA conexión, sin límite: muchas conexiones lentas a
  propósito lo saturan. waitress usa un número fijo de hilos (HILOS) y un tope de
  conexiones abiertas (CONEXIONES_MAX); las demás esperan o se cierran.
- waitress corta las peticiones más grandes que CUERPO_MAX_BYTES aunque no digan su
  tamaño (Transfer-Encoding: chunked), y los encabezados gigantes.
- Cierra las conexiones que no hacen nada después de ESPERA_SEGUNDOS.
- Funciona en Windows y no muestra errores internos al navegador.

Se NIEGA a arrancar si DEBUG no es False: con DEBUG=True Django muestra páginas con el
código y la configuración.
Escucha solo en 127.0.0.1 (tu computadora): de afuera solo se llega por el túnel de
Cloudflare, que corre en la misma computadora. --red escucha en la wifi (0.0.0.0).
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

HILOS = 8
CONEXIONES_MAX = 200
ESPERA_SEGUNDOS = 30           # conexión sin actividad: se cierra (contra "slowloris")
ENCABEZADOS_MAX_BYTES = 64 * 1024
# Un poco más que PETICION_MAX_BYTES (20 MB): el formulario mismo también ocupa algo
CUERPO_MAX_BYTES = settings.PETICION_MAX_BYTES + 1024 * 1024


class Command(BaseCommand):
    help = 'Sirve la app con waitress (modo presentación). Requiere DEBUG=False.'

    def add_arguments(self, parser):
        parser.add_argument('--puerto', type=int, default=8000)
        parser.add_argument(
            '--red', action='store_true',
            help='Escuchar en la red (0.0.0.0) para celulares en la misma wifi. '
                 'Sin esto, solo en 127.0.0.1.')
        parser.add_argument(
            '--solo-revisar', action='store_true',
            help='Solo revisa que DEBUG sea False y termina (lo usa scripts/servir.ps1).')

    def handle(self, *args, puerto, red, solo_revisar, **opciones):
        if settings.DEBUG:
            raise CommandError(
                'DEBUG está en True. Para la presentación pon DEBUG=False (en el .env o en '
                "esta ventana con $env:DEBUG = 'False') y vuelve a intentarlo.")
        if not (1 <= puerto <= 65535):
            raise CommandError('El puerto debe estar entre 1 y 65535.')
        if solo_revisar:
            self.stdout.write('DEBUG=False: listo para el modo presentación.')
            return

        from waitress import serve

        from config.wsgi import application

        host = '0.0.0.0' if red else '127.0.0.1'
        self.stdout.write(self.style.SUCCESS(
            f'Physio en http://127.0.0.1:{puerto}/ con waitress ({HILOS} hilos). '
            f'Ctrl+C para detener.'))
        if settings.DETRAS_DE_CLOUDFLARE:
            self.stdout.write(f'Túnel de Cloudflare: {settings.SITIO_URL}/')
        serve(
            application,
            host=host,
            port=puerto,
            threads=HILOS,
            connection_limit=CONEXIONES_MAX,
            channel_timeout=ESPERA_SEGUNDOS,
            cleanup_interval=10,
            max_request_header_size=ENCABEZADOS_MAX_BYTES,
            max_request_body_size=CUERPO_MAX_BYTES,
            ident=settings.NOMBRE_APP,       # encabezado Server sin "waitress" ni versión
            expose_tracebacks=False,         # nunca mandar errores internos al navegador
            # Sin túnel, waitress borra los encabezados X-Forwarded-* (nadie los manda de
            # verdad). Con túnel se dejan: cloudflared manda X-Forwarded-Proto: https y
            # Django lo lee con SECURE_PROXY_SSL_HEADER (config/cloudflare.py).
            clear_untrusted_proxy_headers=not settings.DETRAS_DE_CLOUDFLARE,
        )
