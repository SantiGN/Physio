"""python manage.py probar_correo <correo> (feature/pendientes-demo).

Se revisa que mande el correo, que explique por qué falló y que NUNCA muestre la
contraseña. En las pruebas el correo va a la memoria (mail.outbox): no sale nada a
internet; los errores de Gmail se simulan con mock.
"""
import smtplib
import socket
from io import StringIO
from unittest import mock

from django.core import mail
from django.core.mail import EmailMessage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

CONTRASENA = 'abcdefghijklmnop'
GMAIL = {'default': {
    'BACKEND': 'django.core.mail.backends.smtp.EmailBackend',
    'OPTIONS': {'host': 'smtp.gmail.com', 'port': 587, 'username': 'physio.prueba@gmail.com',
                'password': CONTRASENA, 'use_tls': True, 'timeout': 10},
}}


def correr(*argumentos):
    salida = StringIO()
    call_command('probar_correo', *argumentos, stdout=salida, stderr=StringIO())
    return salida.getvalue()


class ProbarCorreoTests(SimpleTestCase):
    def test_manda_el_correo_de_prueba(self):
        salida = correr('alguien@ejemplo.com')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['alguien@ejemplo.com'])
        self.assertIn('correo de prueba', mail.outbox[0].subject)
        self.assertIn('Enviando a alguien@ejemplo.com', salida)

    def test_direccion_invalida_no_manda_nada(self):
        with self.assertRaisesMessage(CommandError, 'no es una dirección de correo válida'):
            correr('no-es-correo')
        self.assertEqual(mail.outbox, [])

    @override_settings(MAILERS={'default': {
        'BACKEND': 'django.core.mail.backends.console.EmailBackend'}})
    def test_avisa_si_solo_es_correo_de_consola(self):
        with mock.patch.object(EmailMessage, 'send'):
            salida = correr('alguien@ejemplo.com')
        self.assertIn('NO le llega a nadie', salida)
        self.assertIn('NO salió a internet', salida)

    @override_settings(MAILERS=GMAIL)
    def test_con_gmail_muestra_la_configuracion_sin_la_contrasena(self):
        with mock.patch.object(EmailMessage, 'send'):
            salida = correr('alguien@ejemplo.com')
        self.assertIn('smtp.gmail.com:587', salida)
        self.assertIn('physio.prueba@gmail.com', salida)
        self.assertIn('puesta (no se muestra)', salida)
        self.assertIn('Correo enviado a alguien@ejemplo.com', salida)
        self.assertNotIn(CONTRASENA, salida)

    @override_settings(MAILERS=GMAIL)
    def test_contrasena_rechazada_explica_la_contrasena_de_aplicacion(self):
        error = smtplib.SMTPAuthenticationError(
            535, b'5.7.8 Username and Password not accepted')
        with mock.patch.object(EmailMessage, 'send', side_effect=error):
            with self.assertRaises(CommandError) as falla:
                correr('alguien@ejemplo.com')
        texto = str(falla.exception)
        self.assertIn('NO se envió el correo', texto)
        self.assertIn('contraseña de aplicación', texto)
        self.assertIn('535', texto)

    @override_settings(MAILERS=GMAIL)
    def test_la_contrasena_nunca_sale_aunque_venga_en_el_error(self):
        error = smtplib.SMTPAuthenticationError(535, f'rechazada {CONTRASENA}'.encode())
        with mock.patch.object(EmailMessage, 'send', side_effect=error):
            with self.assertRaises(CommandError) as falla:
                salida = StringIO()
                call_command('probar_correo', 'alguien@ejemplo.com', stdout=salida)
        self.assertNotIn(CONTRASENA, str(falla.exception))
        self.assertNotIn(CONTRASENA, salida.getvalue())
        self.assertIn('****', str(falla.exception))

    @override_settings(MAILERS=GMAIL)
    def test_explica_cada_falla_de_conexion(self):
        for error, texto in ((TimeoutError(), 'no respondió en 10 segundos'),
                             (socket.gaierror(11001, 'getaddrinfo failed'),
                              'No se encontró el servidor'),
                             (ConnectionRefusedError(), 'rechazó la conexión'),
                             (smtplib.SMTPServerDisconnected(), 'cortó la conexión')):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(EmailMessage, 'send', side_effect=error):
                    with self.assertRaisesMessage(CommandError, texto):
                        correr('alguien@ejemplo.com')
