"""Vigila que el hasheador rápido de contraseñas solo exista durante las pruebas.

En config/settings.py las pruebas usan MD5 para ir más rápido. MD5 es inseguro para
contraseñas reales, así que estas pruebas comprueban las dos mitades de la regla:
- Durante las pruebas se usa MD5 (si dejara de pasar, las pruebas volverían a ser lentas).
- Fuera de las pruebas (la app de verdad) se usa el hasheador seguro de Django.
"""

import os
import subprocess
import sys

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.test import SimpleTestCase

MD5 = 'django.contrib.auth.hashers.MD5PasswordHasher'


class HasheadorDeContrasenasTests(SimpleTestCase):

    def test_durante_las_pruebas_se_usa_md5(self):
        self.assertEqual(settings.PASSWORD_HASHERS, [MD5])
        self.assertTrue(make_password('Fisio-2026-segura').startswith('md5$'))

    def test_la_app_de_verdad_no_usa_md5(self):
        """Un Python nuevo, que NO es "manage.py test", carga la configuración de la app."""
        codigo = ('import os; os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings");'
                  'from django.conf import settings;'
                  'print("|".join(settings.PASSWORD_HASHERS))')
        resultado = subprocess.run(
            [sys.executable, '-c', codigo], cwd=settings.BASE_DIR, env=dict(os.environ),
            capture_output=True, text=True, timeout=60)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        hasheadores = resultado.stdout.strip().split('|')
        self.assertNotIn(MD5, hasheadores)
        self.assertEqual(hasheadores[0], 'django.contrib.auth.hashers.PBKDF2PasswordHasher')

    def test_los_comandos_de_la_app_tampoco_lo_usan(self):
        """runserver, migrate, shell... (cualquier comando que no sea "test")."""
        for comando in ('runserver', 'migrate', 'shell', 'check'):
            with self.subTest(comando=comando):
                codigo = ('import sys; sys.argv = ["manage.py", %r];'
                          'import os; os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings");'
                          'from django.conf import settings;'
                          'print(settings.PASSWORD_HASHERS[0])' % comando)
                resultado = subprocess.run(
                    [sys.executable, '-c', codigo], cwd=settings.BASE_DIR, env=dict(os.environ),
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(resultado.returncode, 0, resultado.stderr)
                self.assertIn('PBKDF2', resultado.stdout)
