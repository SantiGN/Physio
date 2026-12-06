"""La app con waitress para la presentación (modo producción).

A diferencia de runserver, usa hilos y conexiones limitados, corta cuerpos y encabezados
gigantes y cierra conexiones inactivas (slowloris). Se niega a arrancar con DEBUG=True.
Escucha solo en 127.0.0.1; --red escucha en la wifi.
"""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

HILOS = 8
CONEXIONES_MAX = 200
ESPERA_SEGUNDOS = 30           # contra "slowloris"
ENCABEZADOS_MAX_BYTES = 64 * 1024
# Un poco más que PETICION_MAX_BYTES: el formulario también ocupa algo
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
            ident=settings.NOMBRE_APP,
            expose_tracebacks=False,
            # Sin túnel se borran los X-Forwarded-*; con túnel cloudflared manda X-Forwarded-Proto.
            clear_untrusted_proxy_headers=not settings.DETRAS_DE_CLOUDFLARE,
        )
