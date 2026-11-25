"""El pie (Términos, Privacidad y Ayuda) va fuera del contenedor, de borde a borde."""
from django.test import TestCase
from django.urls import reverse

from .tests import crear_especialista


class PieDePaginaTests(TestCase):
    def setUp(self):
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')

    def comprobar(self, ruta):
        html = self.client.get(ruta).content.decode()
        self.assertEqual(html.count('class="pie-enlaces"'), 1)
        # Después de cerrar <main>: no queda dentro del contenedor angosto
        self.assertGreater(html.index('class="pie-enlaces"'), html.index('</main>'))
        for texto in ('Términos y condiciones', 'Política de privacidad', 'Ayuda'):
            self.assertIn(texto, html[html.index('class="pie-enlaces"'):])

    def test_inicio(self):
        self.comprobar(reverse('inicio'))

    def test_perfil_publico(self):
        self.comprobar(reverse('perfil_especialista', args=[self.perfil.pk]))

    def test_buscador_no_lo_lleva(self):
        html = self.client.get(reverse('buscar_especialistas')).content.decode()
        self.assertNotIn('pie-enlaces', html)
