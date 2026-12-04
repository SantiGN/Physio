"""Pruebas de la pantalla de una conversación del chat (solo diseño: CSS y un script de scroll).

Correr solo estas: python manage.py test usuarios.tests_chat_pantalla --noinput
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from .models import Conversacion, Mensaje, PerfilEspecialista, Usuario

CONTRASENA = 'Fisio-2026-segura'
ESTATICOS = Path(settings.BASE_DIR) / 'static'


class PantallaDelChatTests(TestCase):

    def setUp(self):
        self.luis = Usuario.objects.create_user('luis', 'l@example.com', CONTRASENA,
                                                first_name='Luis', last_name='Pérez',
                                                rol=Usuario.Rol.DOCTOR)
        PerfilEspecialista.objects.create(
            usuario=self.luis, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
            municipio='Zapopan', estado='Jalisco', direccion='Calle 1',
            estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)
        self.ana = Usuario.objects.create_user('ana', 'a@example.com', CONTRASENA,
                                               first_name='Ana', last_name='López')
        self.conversacion = Conversacion.objects.create(paciente=self.ana,
                                                        especialista=self.luis)
        Mensaje.objects.create(conversacion=self.conversacion, remitente=self.ana, texto='Hola')
        self.client.force_login(self.ana)

    def test_la_conversacion_carga_su_css_y_su_clase(self):
        html = self.client.get(reverse('chat_conversacion',
                                       args=[self.conversacion.pk])).content.decode()
        self.assertIn('<body class="chat-conversacion">', html)
        self.assertIn('css/chat-conversacion.css', html)
        self.assertIn('css/chat.css', html)
        self.assertIn('js/chat.js', html)
        self.assertIn('js/chat-pantalla.js', html)

    def test_la_lista_de_conversaciones_no_cambia(self):
        html = self.client.get(reverse('chat')).content.decode()
        self.assertNotIn('chat-conversacion', html)
        self.assertNotIn('chat-pantalla.js', html)
        self.assertIn('css/chat.css', html)

    def test_la_conversacion_nueva_tambien_usa_la_pantalla(self):
        otro = Usuario.objects.create_user('beto', 'b@example.com', CONTRASENA,
                                           rol=Usuario.Rol.PACIENTE)
        self.client.force_login(otro)
        perfil = PerfilEspecialista.objects.get(usuario=self.luis)
        html = self.client.get(reverse('chat_especialista', args=[perfil.pk])).content.decode()
        self.assertIn('chat-conversacion', html)

    def test_el_css_solo_toca_esta_pantalla(self):
        """Toda regla va bajo body.chat-conversacion: nada afecta a otras pantallas."""
        css = (ESTATICOS / 'css' / 'chat-conversacion.css').read_text(encoding='utf-8')
        css = re.sub(r'/\*.*?\*/', '', css, flags=re.S)  # sin comentarios
        sin_bloques = re.sub(r'\{[^{}]*\}', '{}', css)    # solo selectores y @media
        for selector in re.findall(r'([^{}@]+)\{\}', sin_bloques):
            for parte in selector.split(','):
                parte = parte.strip()
                if parte:
                    self.assertTrue(parte.startswith('body.chat-conversacion'), parte)

    def test_medidas_de_la_pantalla(self):
        css = (ESTATICOS / 'css' / 'chat-conversacion.css').read_text(encoding='utf-8')
        self.assertIn('@media (min-width: 900px)', css)
        self.assertIn('max-width: 800px', css)
        self.assertIn('max-width: 70%', css)
        self.assertIn('height: 100dvh', css)
        self.assertIn('overflow-y: auto', css)
        self.assertIn('overflow-wrap: anywhere', css)

    def test_el_contador_va_dentro_del_campo(self):
        html = self.client.get(reverse('chat_conversacion',
                                       args=[self.conversacion.pk])).content.decode()
        caja = html.split('<div class="chat-caja">', 1)[1].split('</div>', 1)[0]
        self.assertIn('<textarea', caja)
        self.assertIn('id="contador-mensaje"', caja)

    def test_el_contador_empieza_oculto_y_aparece_desde_900(self):
        url = reverse('chat_conversacion', args=[self.conversacion.pk])
        html = self.client.get(url).content.decode()
        self.assertRegex(html, r'data-desde="900" hidden>')
        self.assertIn('maxlength="1000"', html)
        js = (ESTATICOS / 'js' / 'chat.js').read_text(encoding='utf-8')
        self.assertIn('contador.hidden = caja.value.length < desde', js)

    def test_con_900_o_mas_el_servidor_ya_lo_muestra(self):
        """Si el formulario regresa con un texto largo (error), el contador se ve sin JavaScript."""
        url = reverse('chat_conversacion', args=[self.conversacion.pk])
        html = self.client.post(url, {'texto': 'a' * 1001}).content.decode()
        self.assertRegex(html, r'data-desde="900">')

    def test_usa_la_paleta_y_no_agrega_colores_nuevos(self):
        css = (ESTATICOS / 'css' / 'chat-conversacion.css').read_text(encoding='utf-8')
        self.assertNotRegex(css, r'#[0-9a-fA-F]{3,8}\b')  # solo variables de estilos.css

    def test_el_script_no_toca_el_servidor_ni_los_mensajes(self):
        js = (ESTATICOS / 'js' / 'chat-pantalla.js').read_text(encoding='utf-8')
        for prohibido in ('fetch(', 'XMLHttpRequest', 'innerHTML', 'createElement'):
            self.assertNotIn(prohibido, js)

    def test_base_html_y_la_logica_del_chat_siguen_igual(self):
        """Los mensajes se siguen enviando igual."""
        url = reverse('chat_conversacion', args=[self.conversacion.pk])
        respuesta = self.client.post(url, {'texto': 'Otro mensaje'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(Mensaje.objects.count(), 2)
