"""Manda un correo de prueba con la configuración actual y dice si salió o por qué falló.

Uso:
    python manage.py probar_correo tu-correo@gmail.com

- Muestra qué configuración se está usando (servidor, puerto, cuenta) pero NUNCA la
  contraseña: solo dice si está puesta o no. Si el texto de un error trajera la
  contraseña, se cambia por ****.
- A diferencia de usuarios/correo.py (que en la app no deja que un error tumbe la
  página), aquí el envío se hace en este mismo momento y el error se explica en
  palabras sencillas. Si falla, el comando termina con error (código 1).
- Si el .env no trae EMAIL_HOST_USER y EMAIL_HOST_PASSWORD, el correo sale en esta
  terminal (backend de consola) y NO le llega a nadie: el comando lo avisa.
Pasos para configurar Gmail: PRESENTACION.md, sección "Correo de verdad (Gmail)".
"""
import smtplib
import socket
import ssl

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import EmailMessage
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.utils import timezone

# Qué decir para cada tipo de error. El orden importa: los más específicos primero
# (SMTPAuthenticationError también es un SMTPResponseException).
EXPLICACIONES = (
    (smtplib.SMTPAuthenticationError,
     'Gmail rechazó la cuenta o la contraseña. Revisa que EMAIL_HOST_PASSWORD sea una '
     '"contraseña de aplicación" de 16 letras (no la contraseña normal de la cuenta), '
     'escrita sin espacios, y que EMAIL_HOST_USER sea la misma cuenta que la generó. '
     'La cuenta necesita tener activada la verificación en dos pasos.'),
    (smtplib.SMTPSenderRefused,
     'El servidor no aceptó el remitente. Con Gmail el remitente debe ser la misma '
     'cuenta de EMAIL_HOST_USER.'),
    (smtplib.SMTPRecipientsRefused,
     'El servidor no aceptó la dirección de destino. Revisa que esté bien escrita.'),
    (smtplib.SMTPNotSupportedError,
     'El servidor no acepta conexión cifrada (STARTTLS) en ese puerto. Con Gmail usa '
     'EMAIL_HOST=smtp.gmail.com y EMAIL_PORT=587.'),
    (ssl.SSLError,
     'Falló la conexión cifrada. Con Gmail usa EMAIL_PORT=587 (no 465).'),
    (smtplib.SMTPServerDisconnected,
     'El servidor cortó la conexión. Revisa EMAIL_HOST y EMAIL_PORT (Gmail: '
     'smtp.gmail.com y 587).'),
    (socket.gaierror,
     'No se encontró el servidor de correo. Revisa tu conexión a internet y que '
     'EMAIL_HOST esté bien escrito (Gmail: smtp.gmail.com).'),
    (TimeoutError,
     'El servidor no respondió en 10 segundos. Revisa tu internet; algunas redes '
     '(por ejemplo, la de la escuela) bloquean el puerto 587: prueba con otra red o '
     'con los datos del celular.'),
    (ConnectionRefusedError,
     'El servidor rechazó la conexión. Revisa EMAIL_PORT (Gmail: 587).'),
    (OSError,
     'No se pudo conectar con el servidor de correo. Revisa tu internet, EMAIL_HOST y '
     'EMAIL_PORT.'),
)

CONSOLA = 'django.core.mail.backends.console.EmailBackend'
MEMORIA = 'django.core.mail.backends.locmem.EmailBackend'
SMTP = 'django.core.mail.backends.smtp.EmailBackend'


def explicar(error):
    for tipo, texto in EXPLICACIONES:
        if isinstance(error, tipo):
            return texto
    return 'Error inesperado al enviar el correo.'


def detalle_del_servidor(error):
    """Código y respuesta del servidor SMTP (por ejemplo "535 5.7.8 Username and
    Password not accepted"), si los hay. Si no, solo el nombre del error."""
    codigo = getattr(error, 'smtp_code', None)
    respuesta = getattr(error, 'smtp_error', b'')
    if isinstance(respuesta, bytes):
        respuesta = respuesta.decode('utf-8', 'replace')
    respuesta = ' '.join(str(respuesta).split())[:200]
    if codigo:
        return f'{type(error).__name__} {codigo} {respuesta}'.strip()
    return type(error).__name__


class Command(BaseCommand):
    help = 'Manda un correo de prueba con la configuración actual y dice si se envió.'

    def add_arguments(self, parser):
        parser.add_argument('correo', help='Dirección a la que se manda el correo de prueba.')

    def handle(self, *args, correo, **opciones):
        try:
            validate_email(correo)
        except ValidationError:
            raise CommandError(f'"{correo}" no es una dirección de correo válida.')

        config = settings.MAILERS.get('default', {})
        backend = config.get('BACKEND', '')
        datos = config.get('OPTIONS', {})
        self.contrasena = datos.get('password') or ''

        self.stdout.write('Configuración de correo:')
        if backend == SMTP:
            self.stdout.write(f'  Servidor:   {datos.get("host")}:{datos.get("port")}'
                              f' (cifrado STARTTLS: {"sí" if datos.get("use_tls") else "no"})')
            self.stdout.write(f'  Cuenta:     {datos.get("username") or "(vacía)"}')
            self.stdout.write('  Contraseña: ' + ('puesta (no se muestra)' if self.contrasena
                                                   else 'FALTA'))
        elif backend == CONSOLA:
            self.stdout.write(self.style.WARNING(
                '  Correo de consola: falta EMAIL_HOST_USER o EMAIL_HOST_PASSWORD en el .env.\n'
                '  El correo se imprime aquí abajo y NO le llega a nadie.'))
        elif backend == MEMORIA:
            self.stdout.write('  Correo en memoria (modo de pruebas): no sale a internet.')
        else:
            self.stdout.write(f'  Backend: {backend}')
        self.stdout.write(f'  Remitente:  {settings.DEFAULT_FROM_EMAIL}')
        self.stdout.write(f'Enviando a {correo}...')

        ahora = timezone.localtime().strftime('%d/%m/%Y %H:%M')
        mensaje = EmailMessage(
            subject=f'{settings.NOMBRE_APP}: correo de prueba',
            body=(f'Este es un correo de prueba de {settings.NOMBRE_APP}, enviado el {ahora} '
                  'con "python manage.py probar_correo".\n\n'
                  'Si lo recibiste, el correo de la aplicación ya funciona.\n'),
            to=[correo])
        try:
            mensaje.send()
        except Exception as error:
            raise CommandError(
                'NO se envió el correo.\n'
                f'  Motivo: {explicar(error)}\n'
                f'  Detalle: {self.ocultar(detalle_del_servidor(error))}')

        if backend == SMTP:
            self.stdout.write(self.style.SUCCESS(
                f'Correo enviado a {correo}. Revisa la bandeja de entrada (y la carpeta de '
                'spam). Si no llega en unos minutos, revisa "Enviados" en la cuenta de Gmail.'))
        else:
            self.stdout.write(self.style.WARNING(
                'El correo NO salió a internet (ver arriba). Configura EMAIL_HOST_USER y '
                'EMAIL_HOST_PASSWORD en el .env y vuelve a probar.'))

    def ocultar(self, texto):
        """Por si acaso: la contraseña nunca se imprime, aunque venga en un error."""
        if self.contrasena:
            texto = texto.replace(self.contrasena, '****')
        return texto
