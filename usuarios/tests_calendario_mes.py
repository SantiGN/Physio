"""Pruebas del cambio de mes del calendario, "No atiende(s)" y el teléfono del perfil."""
import re
import shutil
import subprocess
from pathlib import Path
from unittest import mock, skipUnless

from django.test import TestCase
from django.urls import reverse

from .models import Usuario
from .tests import AHORA, LUNES, MARTES, agregar_horario, crear_especialista

NODE = shutil.which('node')
RAIZ = Path(__file__).resolve().parent


class CalendarioDosMesesTests(TestCase):
    """El calendario de 28 días desde el lunes 23 de noviembre cruza a diciembre."""

    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        for dia in range(7):
            agregar_horario(self.luis, dia, '09:00', '13:00')
        self.url = reverse('agendar_cita', args=[self.luis.pk])

    def html(self):
        with mock.patch('usuarios.agenda.ahora_local', return_value=AHORA):
            return self.client.get(self.url).content.decode()

    def test_los_dias_llevan_su_mes_y_hay_dos_meses(self):
        meses = re.findall(r'class="calendario-dia[^"]*"\s+href="#[^"]*" data-mes="([^"]*)"',
                           self.html())
        self.assertEqual(len(meses), 28)
        self.assertEqual(meses[0], meses[6])           # 23 al 30 de noviembre
        self.assertNotEqual(meses[0], meses[-1])       # diciembre al final
        self.assertEqual(len(set(meses)), 2)

    def test_encabezado_empieza_en_el_mes_actual(self):
        html = self.html()
        mes = re.search(r'data-mes aria-live="polite">([^<]*)</p>', html).group(1)
        self.assertIn(mes, html)
        self.assertEqual(mes, re.search(r'data-mes="([^"]*)"', html).group(1))

    def test_flechas_de_mes_sin_javascript_empiezan_ocultas(self):
        html = self.html()
        self.assertRegex(html, r'data-dias-anterior hidden aria-label="Mes anterior"')
        self.assertRegex(html, r'data-dias-siguiente hidden aria-label="Mes siguiente"')


@skipUnless(NODE, 'Hace falta Node.js para probar el JavaScript del calendario')
class FlechasDeMesJavaScriptTests(TestCase):
    """Corre usuarios/js_tests/calendario_mes.js: ">" y "<" saltan de mes, el mes actual
    no tiene "<", un mes sin días disponibles oculta su flecha y tocar un día cambia el mes."""

    def test_flechas_en_las_dos_direcciones(self):
        resultado = subprocess.run(
            [NODE, str(RAIZ / 'js_tests' / 'calendario_mes.js')],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(resultado.returncode, 0, resultado.stderr + resultado.stdout)
        self.assertIn('calendario_mes: ok', resultado.stdout)


class NoAtiendeTests(TestCase):
    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        agregar_horario(self.luis, LUNES, '09:00', '13:00')

    def test_mi_agenda_dice_no_atiendes(self):
        self.client.force_login(self.luis.usuario)
        html = self.client.get(reverse('mi_agenda')).content.decode()
        self.assertIn('<p class="agenda-resumen">No atiendes</p>', html)
        self.assertNotIn('>No atiende<', html)

    def test_paciente_sigue_viendo_no_atiende(self):
        with mock.patch('usuarios.agenda.ahora_local', return_value=AHORA):
            html = self.client.get(reverse('agendar_cita', args=[self.luis.pk])).content.decode()
        self.assertIn('<p class="dia-no-atiende">No atiende</p>', html)
        self.assertNotIn('No atiendes', html)


class TelefonoEnPerfilPublicoTests(TestCase):
    """El teléfono solo se ve en el perfil público si activó mostrar_telefono."""

    def setUp(self):
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')  # teléfono 55 9876 5432
        self.url = reverse('perfil_especialista', args=[self.perfil.pk])

    def cambiar(self, mostrar):
        Usuario.objects.filter(pk=self.perfil.usuario.pk).update(mostrar_telefono=mostrar)

    def test_oculto_por_defecto_y_visible_si_lo_activa(self):
        for mostrar, visible in ((False, False), (True, True)):
            with self.subTest(mostrar_telefono=mostrar):
                self.cambiar(mostrar)
                html = self.client.get(self.url).content.decode()
                self.assertEqual('55 9876 5432' in html, visible)
                self.assertEqual('tel:5598765432' in html, visible)

    def test_no_aparece_en_busqueda_ni_en_agendar_cita(self):
        self.cambiar(True)
        for ruta in (reverse('inicio'), reverse('buscar_especialistas'),
                     reverse('agendar_cita', args=[self.perfil.pk])):
            with self.subTest(ruta=ruta):
                self.assertNotContains(self.client.get(ruta), '55 9876 5432')
