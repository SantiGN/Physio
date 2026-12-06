"""El chat con las cuentas de datos_ejemplo, entrando con usuario y contraseña.

Reproduce el 500 con DEBUG=False cuando falta un CSS en el manifiesto de collectstatic
(ver usuarios/estaticos.py).
"""
import json
import shutil
import tempfile
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from .management.commands.datos_ejemplo import CONTRASENA_EJEMPLO
from .models import Conversacion

ALMACEN_DE_LA_APP = settings.STORAGES_PRODUCCION['staticfiles']['BACKEND']


class ChatConCuentasDeEjemploTests(TestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        # datos_ejemplo solo corre con DEBUG=True; se enciende solo para cargarlos.
        with override_settings(DEBUG=True):
            call_command('datos_ejemplo', stdout=StringIO())
        self.client.raise_request_exception = False  # un 500 se ve como 500, como en el navegador

    def entrar(self):
        respuesta = self.client.post(reverse('entrar'), {
            'username': 'ejemplo_ana', 'password': CONTRASENA_EJEMPLO})
        self.assertEqual(respuesta.status_code, 302)

    def abrir_conversaciones(self):
        conversaciones = Conversacion.objects.filter(paciente__username='ejemplo_ana')
        self.assertTrue(conversaciones.exists())
        for conversacion in conversaciones:
            with self.subTest(conversacion=conversacion.pk):
                respuesta = self.client.get(reverse('chat_conversacion', args=[conversacion.pk]))
                self.assertEqual(respuesta.status_code, 200)
                nuevos = self.client.get(
                    reverse('chat_nuevos', args=[conversacion.pk]) + '?despues=0')
                self.assertEqual(nuevos.status_code, 200)

    def test_la_lista_y_cada_conversacion_abren(self):
        self.entrar()
        self.assertEqual(self.client.get(reverse('chat')).status_code, 200)
        self.abrir_conversaciones()

    def test_con_debug_true_como_en_runserver(self):
        self.entrar()
        with override_settings(DEBUG=True):
            self.abrir_conversaciones()

    def test_modo_presentacion_con_staticfiles_desactualizado(self):
        """El caso del error: manifiesto viejo sin css/chat-conversacion.css."""
        carpeta = Path(tempfile.mkdtemp(prefix='physio-estaticos-'))
        self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
        rutas = {ruta.replace('\\', '/'): ruta.replace('\\', '/')
                 for finder in finders.get_finders() for ruta, _ in finder.list([])}
        rutas.pop('css/chat-conversacion.css')
        (carpeta / 'staticfiles.json').write_text(
            json.dumps({'paths': rutas, 'version': '1.1', 'hash': 'viejo'}), encoding='utf-8')
        almacenes = {**settings.STORAGES, 'staticfiles': {'BACKEND': ALMACEN_DE_LA_APP}}
        with override_settings(DEBUG=False, STATIC_ROOT=str(carpeta), STORAGES=almacenes):
            self.entrar()
            self.assertEqual(self.client.get(reverse('chat')).status_code, 200)
            with self.assertLogs('usuarios.estaticos', level='WARNING') as aviso:
                self.abrir_conversaciones()
        self.assertIn('css/chat-conversacion.css', aviso.output[0])
        self.assertIn('collectstatic', aviso.output[0])
