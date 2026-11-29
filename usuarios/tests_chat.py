"""Pruebas del chat (RF-09): conversaciones y mensajes.

Correr solo estas: python manage.py test usuarios.tests_chat --noinput
"""
import time
from datetime import timedelta
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import chat, legal
from .admin import ConversacionAdmin, MensajeInline
from .management.commands.datos_ejemplo import CONVERSACIONES_DE_ANA
from .middleware import CLAVE_ULTIMA_ACTIVIDAD
from .models import Conversacion, Mensaje, PerfilEspecialista, Usuario
from .tests_admin import codigo_negado

CONTRASENA = 'Fisio-2026-segura'
VERIFICADO = PerfilEspecialista.Verificacion.VERIFICADO


def crear_paciente(usuario, nombre='Ana', apellido='López'):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=Usuario.Rol.PACIENTE)


def crear_especialista(usuario, nombre, apellido, estado=VERIFICADO):
    doctor = Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=Usuario.Rol.DOCTOR,
        telefono='33 9999 0000', mostrar_telefono=True)
    return PerfilEspecialista.objects.create(
        usuario=doctor, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
        municipio='Zapopan', estado='Jalisco', direccion='Calle 1',
        estado_verificacion=estado)


def crear_mensaje(conversacion, remitente, texto='Hola', leido=False):
    return Mensaje.objects.create(conversacion=conversacion, remitente=remitente,
                                  texto=texto, leido=leido)


class ChatBase(TestCase):
    """Ana (paciente) ya conversa con Luis (especialista verificado).
    Beto es otro paciente y Marta otra especialista. Soporte y una administradora
    (rol admin y superusuaria) no participan."""

    def setUp(self):
        self.luis = crear_especialista('luis_fisio', 'Luis', 'Pérez')
        self.marta = crear_especialista('marta_fisio', 'Marta', 'Ruiz')
        self.ana = crear_paciente('ana', 'Ana', 'López')
        self.beto = crear_paciente('beto', 'Beto', 'Sánchez')
        self.soporte = Usuario.objects.create_user(
            'soporte1', 'soporte1@example.com', CONTRASENA, rol=Usuario.Rol.SOPORTE)
        self.admin = Usuario.objects.create_user(
            'jefa', 'jefa@example.com', CONTRASENA, rol=Usuario.Rol.ADMIN,
            is_staff=True, is_superuser=True)
        self.conversacion = Conversacion.objects.create(
            paciente=self.ana, especialista=self.luis.usuario)
        self.m1 = crear_mensaje(self.conversacion, self.ana, 'Hola, Luis.')
        self.m2 = crear_mensaje(self.conversacion, self.luis.usuario, 'Hola, Ana. ¿Cómo estás?')
        self.url = reverse('chat_conversacion', args=[self.conversacion.pk])
        self.url_nuevos = reverse('chat_nuevos', args=[self.conversacion.pk])

    def url_con(self, perfil):
        return reverse('chat_especialista', args=[perfil.pk])

    def ajenos(self):
        """Todas las personas que NO participan en la conversación de Ana y Luis."""
        return {'otro paciente': self.beto, 'otra especialista': self.marta.usuario,
                'soporte': self.soporte, 'administradora': self.admin}


# ===== Rutas y pantallas =====

class RutasTests(ChatBase):

    def test_rutas(self):
        pk = self.conversacion.pk
        self.assertEqual(reverse('chat'), '/chat/')
        self.assertEqual(self.url, f'/chat/{pk}/')
        self.assertEqual(self.url_nuevos, f'/chat/{pk}/nuevos/')
        self.assertEqual(self.url_con(self.luis), f'/chat/especialista/{self.luis.pk}/')

    def test_ya_no_es_proximamente_y_extiende_base(self):
        self.client.force_login(self.ana)
        for url in (reverse('chat'), self.url, self.url_con(self.marta)):
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.status_code, 200)
                self.assertNotContains(respuesta, 'Próximamente')
                self.assertTemplateUsed(respuesta, 'base.html')
                self.assertContains(respuesta, 'css/chat.css')
                self.assertContains(respuesta, 'js/sesion.js')  # aviso de inactividad

    def test_el_menu_del_paciente_y_del_especialista_lleva_al_chat(self):
        for usuario in (self.ana, self.luis.usuario):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                respuesta = self.client.get(reverse('chat'))
                self.assertContains(respuesta, f'href="{reverse("chat")}" aria-current="page"')


class ListaDeConversacionesTests(ChatBase):

    def test_sin_sesion_pide_entrar_y_regresa(self):
        respuesta = self.client.get(reverse('chat'))
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next=/chat/",
                             fetch_redirect_response=False)

    def test_soporte_y_administrador_no_tienen_chat(self):
        for usuario in (self.soporte, self.admin):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(reverse('chat')).status_code, codigo_negado(usuario, 403))

    def test_muestra_nombre_ultimo_mensaje_hora_y_no_leidos(self):
        crear_mensaje(self.conversacion, self.luis.usuario, 'Te espero el lunes ' + 'x' * 80)
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse('chat'))
        self.assertContains(respuesta, 'Luis Pérez')
        self.assertContains(respuesta, '2 sin leer')        # los dos de Luis
        self.assertContains(respuesta, 'Te espero el lunes')
        self.assertNotContains(respuesta, 'x' * 80)         # recortado
        hora = timezone.localtime(Mensaje.objects.latest('pk').fecha_hora)
        self.assertContains(respuesta, f'{hora.hour}:{hora.minute:02d}')

    def test_el_especialista_ve_al_paciente_y_sus_no_leidos(self):
        self.client.force_login(self.luis.usuario)
        respuesta = self.client.get(reverse('chat'))
        self.assertContains(respuesta, 'Ana López')
        self.assertContains(respuesta, '1 sin leer')

    def test_ordenadas_por_el_mensaje_mas_reciente(self):
        con_marta = Conversacion.objects.create(paciente=self.ana, especialista=self.marta.usuario)
        reciente = crear_mensaje(con_marta, self.ana, 'Mensaje para Marta')
        # La conversación con Luis es más nueva, pero su último mensaje es más viejo
        Mensaje.objects.filter(conversacion=self.conversacion).update(
            fecha_hora=timezone.now() - timedelta(days=1))
        self.client.force_login(self.ana)
        html = self.client.get(reverse('chat')).content.decode()
        self.assertLess(html.index('Marta Ruiz'), html.index('Luis Pérez'))
        # Si Luis escribe ahora, su conversación sube
        Mensaje.objects.filter(pk=reciente.pk).update(fecha_hora=timezone.now() - timedelta(days=2))
        html = self.client.get(reverse('chat')).content.decode()
        self.assertLess(html.index('Luis Pérez'), html.index('Marta Ruiz'))

    def test_solo_aparecen_las_conversaciones_propias(self):
        otra = Conversacion.objects.create(paciente=self.beto, especialista=self.marta.usuario)
        crear_mensaje(otra, self.beto, 'Secreto de Beto')
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse('chat'))
        self.assertNotContains(respuesta, 'Secreto de Beto')
        self.assertNotContains(respuesta, 'Marta Ruiz')

    def test_sin_conversaciones(self):
        self.client.force_login(self.beto)
        self.assertContains(self.client.get(reverse('chat')), 'Todavía no tienes conversaciones.')

    def test_no_muestra_correos_ni_telefonos(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse('chat'))
        self.assertNotContains(respuesta, '@correo-privado.example')
        self.assertNotContains(respuesta, '33 9999 0000')


# ===== Solo los participantes =====

class SoloParticipantesTests(ChatBase):

    def test_los_dos_participantes_la_ven(self):
        for usuario in (self.ana, self.luis.usuario):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                respuesta = self.client.get(self.url)
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, 'Hola, Luis.')
                self.assertContains(respuesta, 'Hola, Ana. ¿Cómo estás?')

    def test_cualquier_otro_recibe_404_al_ver_escribir_y_consultar(self):
        for nombre, usuario in self.ajenos().items():
            with self.subTest(quien=nombre):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.url).status_code, codigo_negado(usuario, 404))
                self.assertEqual(self.client.post(self.url, {'texto': 'Intruso'}).status_code, codigo_negado(usuario, 404))
                respuesta = self.client.get(self.url_nuevos, {'despues': 0})
                self.assertEqual(respuesta.status_code, codigo_negado(usuario, 404))
                self.assertNotContains(respuesta, 'Hola, Luis.', status_code=codigo_negado(usuario, 404))
        self.assertFalse(Mensaje.objects.filter(texto='Intruso').exists())

    def test_conversacion_inexistente_da_404(self):
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(reverse('chat_conversacion', args=[99999])).status_code,
                         404)

    def test_sin_sesion_pide_entrar_y_regresa_a_la_conversacion(self):
        respuesta = self.client.get(self.url)
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next={self.url}",
                             fetch_redirect_response=False)
        self.assertEqual(self.client.get(self.url_nuevos, {'despues': 0}).status_code, 401)

    def test_mis_burbujas_a_la_derecha_y_las_del_otro_a_la_izquierda(self):
        self.client.force_login(self.ana)
        html = self.client.get(self.url).content.decode()
        self.assertIn(f'chat-burbuja chat-burbuja-mia" id="mensaje-{self.m1.pk}"', html)
        self.assertIn(f'chat-burbuja chat-burbuja-otro" id="mensaje-{self.m2.pk}"', html)
        # No solo color y lado: cada burbuja dice quién la escribió
        self.assertIn('<span class="chat-burbuja-autor">Tú</span>', html)
        self.assertIn('<span class="chat-burbuja-autor">Luis</span>', html)

    def test_muestra_fecha_y_hora(self):
        self.client.force_login(self.ana)
        local = timezone.localtime(self.m1.fecha_hora)
        self.assertContains(self.client.get(self.url), local.strftime('%d/%m/%Y ')
                            + f'{local.hour}:{local.minute:02d}')

    def test_formulario_con_csrf_contador_y_enviar(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'name="csrfmiddlewaretoken"')
        self.assertContains(respuesta, 'maxlength="1000"')
        self.assertContains(respuesta, 'id="contador-mensaje"')
        self.assertContains(respuesta, '/ 1000')
        self.assertContains(respuesta, 'Enviar')
        self.assertContains(respuesta, 'method="post"')

    def test_enviar_necesita_token_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.ana)
        self.assertEqual(cliente.post(self.url, {'texto': 'Sin token'}).status_code, 403)
        self.assertFalse(Mensaje.objects.filter(texto='Sin token').exists())


# ===== Quién puede escribir =====

class QuienPuedeChatearTests(ChatBase):

    def test_paciente_crea_la_conversacion_con_su_primer_mensaje(self):
        self.client.force_login(self.beto)
        url = self.url_con(self.marta)
        # Abrir la pantalla todavía no crea nada
        respuesta = self.client.get(url)
        self.assertContains(respuesta, 'Escribe tu primer mensaje a Marta.')
        self.assertFalse(Conversacion.objects.filter(paciente=self.beto).exists())
        respuesta = self.client.post(url, {'texto': '  Hola, Marta  '})
        conversacion = Conversacion.objects.get(paciente=self.beto, especialista=self.marta.usuario)
        mensaje = conversacion.mensajes.get()
        self.assertEqual(mensaje.texto, 'Hola, Marta')
        self.assertEqual(mensaje.remitente, self.beto)
        # ?desde=perfil-N: llegó por "¡Escríbeme!", así Regresar vuelve al perfil
        self.assertRedirects(
            respuesta, reverse('chat_conversacion', args=[conversacion.pk])
            + f'?desde=perfil-{self.marta.pk}#mensaje-{mensaje.pk}',
            fetch_redirect_response=False)

    def test_si_ya_existe_el_boton_lleva_a_la_misma_conversacion(self):
        self.client.force_login(self.ana)
        self.assertRedirects(self.client.get(self.url_con(self.luis)),
                             f'{self.url}?desde=perfil-{self.luis.pk}',
                             fetch_redirect_response=False)
        # Y un POST ahí agrega el mensaje a esa misma (nunca hay dos por pareja)
        self.client.post(self.url_con(self.luis), {'texto': 'Otra vez yo'})
        self.assertEqual(Conversacion.objects.filter(paciente=self.ana).count(), 1)
        self.assertTrue(self.conversacion.mensajes.filter(texto='Otra vez yo').exists())

    def test_la_base_de_datos_no_permite_dos_por_pareja(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Conversacion.objects.create(paciente=self.ana, especialista=self.luis.usuario)

    def test_el_especialista_no_inicia_conversaciones(self):
        self.client.force_login(self.luis.usuario)
        url = self.url_con(self.marta)
        for metodo in ('get', 'post'):
            with self.subTest(metodo=metodo):
                respuesta = getattr(self.client, metodo)(url, {'texto': 'Hola, colega'})
                self.assertRedirects(respuesta, reverse('perfil_especialista', args=[self.marta.pk]),
                                     fetch_redirect_response=False)
        self.assertFalse(Conversacion.objects.filter(especialista=self.marta.usuario).exists())
        self.assertFalse(Mensaje.objects.filter(texto='Hola, colega').exists())
        with self.assertRaises(chat.NoSePuedeEscribir):
            chat.empezar(self.luis.usuario, self.marta.usuario, 'Hola')

    def test_soporte_y_administrador_tampoco(self):
        for usuario in (self.soporte, self.admin):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                respuesta = self.client.post(self.url_con(self.marta), {'texto': 'Hola'})
                self.assertEqual(respuesta.status_code, codigo_negado(usuario, 403))
        self.assertFalse(Conversacion.objects.filter(especialista=self.marta.usuario).exists())

    def test_el_especialista_responde_una_conversacion_que_ya_existe(self):
        self.client.force_login(self.luis.usuario)
        respuesta = self.client.post(self.url, {'texto': 'Claro, te espero.'})
        self.assertEqual(respuesta.status_code, 302)
        mensaje = self.conversacion.mensajes.latest('pk')
        self.assertEqual((mensaje.texto, mensaje.remitente), ('Claro, te espero.', self.luis.usuario))

    def test_no_se_chatea_con_especialistas_no_verificados(self):
        pendiente = crear_especialista('pepe', 'Pepe', 'Gil',
                                       estado=PerfilEspecialista.Verificacion.PENDIENTE)
        rechazado = crear_especialista('rita', 'Rita', 'Paz',
                                       estado=PerfilEspecialista.Verificacion.RECHAZADO)
        self.client.force_login(self.beto)
        for perfil in (pendiente, rechazado):
            with self.subTest(perfil=perfil.usuario.username):
                url = self.url_con(perfil)
                self.assertEqual(self.client.get(url).status_code, 404)
                self.assertEqual(self.client.post(url, {'texto': 'Hola'}).status_code, 404)
                with self.assertRaises(chat.NoSePuedeEscribir):
                    chat.empezar(self.beto, perfil.usuario, 'Hola')
        self.assertFalse(Conversacion.objects.filter(paciente=self.beto).exists())

    def test_numero_de_perfil_inexistente_da_404(self):
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(reverse('chat_especialista', args=[99999])).status_code,
                         404)

    def test_especialista_desactivado_tampoco(self):
        Usuario.objects.filter(pk=self.marta.usuario.pk).update(is_active=False)
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(self.url_con(self.marta)).status_code, 404)

    def test_si_deja_de_estar_verificado_se_lee_pero_no_se_escribe(self):
        PerfilEspecialista.objects.filter(pk=self.luis.pk).update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        for usuario in (self.ana, self.luis.usuario):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                respuesta = self.client.get(self.url)
                self.assertContains(respuesta, 'Hola, Luis.')
                self.assertContains(respuesta, chat.AVISO_NO_DISPONIBLE)
                self.assertNotContains(respuesta, 'name="texto"')
                self.client.post(self.url, {'texto': 'No debería guardarse'})
        self.assertFalse(Mensaje.objects.filter(texto='No debería guardarse').exists())

    def test_sin_sesion_el_boton_pide_entrar_y_regresa_al_chat(self):
        url = self.url_con(self.marta)
        perfil = self.client.get(reverse('perfil_especialista', args=[self.marta.pk]))
        self.assertContains(perfil, f'href="{reverse("entrar")}?next={url}"')
        self.assertRedirects(self.client.get(url), f"{reverse('entrar')}?next={url}",
                             fetch_redirect_response=False)
        respuesta = self.client.post(f"{reverse('entrar')}?next={url}",
                                     {'username': 'beto', 'password': CONTRASENA, 'next': url})
        self.assertRedirects(respuesta, url, fetch_redirect_response=False)
        self.assertContains(self.client.get(url), 'Escribe tu primer mensaje a Marta.')

    def test_regresar_de_la_conversacion_nueva_vuelve_al_perfil(self):
        self.client.force_login(self.beto)
        respuesta = self.client.get(self.url_con(self.marta))
        perfil = reverse('perfil_especialista', args=[self.marta.pk])
        self.assertContains(respuesta, f'class="boton-regresar" href="{perfil}"')


# ===== Texto del mensaje =====

class TextoDelMensajeTests(ChatBase):

    def test_vacio_o_solo_espacios_no_se_guarda(self):
        self.client.force_login(self.ana)
        antes = Mensaje.objects.count()
        for texto in ('', '   ', '\n\t  \n'):
            with self.subTest(texto=repr(texto)):
                respuesta = self.client.post(self.url, {'texto': texto})
                self.assertEqual(respuesta.status_code, 400)
                self.assertContains(respuesta, 'Escribe un mensaje.', status_code=400)
        # Tampoco abre una conversación nueva
        self.client.force_login(self.beto)
        self.assertEqual(self.client.post(self.url_con(self.marta), {'texto': '   '}).status_code, 400)
        self.assertFalse(Conversacion.objects.filter(paciente=self.beto).exists())
        self.assertEqual(Mensaje.objects.count(), antes)

    def test_maximo_1000_caracteres(self):
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post(self.url, {'texto': 'a' * 1001}).status_code, 400)
        self.assertEqual(self.client.post(self.url, {'texto': 'a' * 1000}).status_code, 302)
        self.assertTrue(Mensaje.objects.filter(texto='a' * 1000).exists())

    def test_la_base_tampoco_guarda_un_mensaje_vacio(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Mensaje.objects.create(conversacion=self.conversacion, remitente=self.ana, texto='')

    def test_el_texto_siempre_se_escapa(self):
        malo = '<script>alert(1)</script><img src=x onerror=alert(2)>'
        crear_mensaje(self.conversacion, self.luis.usuario, malo)
        self.client.force_login(self.ana)
        for url in (self.url, reverse('chat')):
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertNotContains(respuesta, '<script>alert(1)')
                self.assertNotContains(respuesta, '<img src=x')
                self.assertContains(respuesta, '&lt;script&gt;alert(1)')

    def test_las_plantillas_no_usan_safe(self):
        for nombre in ('lista.html', 'conversacion.html', 'burbuja.html'):
            with self.subTest(plantilla=nombre):
                texto = Path(settings.BASE_DIR, 'templates', 'chat', nombre).read_text(
                    encoding='utf-8')
                self.assertNotIn('|safe', texto)
                self.assertNotIn('autoescape off', texto)

    def test_chat_js_no_inserta_html(self):
        js = Path(settings.BASE_DIR, 'static', 'js', 'chat.js').read_text(encoding='utf-8')
        self.assertIn('textContent', js)
        self.assertNotIn('innerHTML', js)
        self.assertNotIn('insertAdjacentHTML', js)


# ===== Límite por minuto =====

class LimitePorMinutoTests(ChatBase):

    def llenar(self, cuantos, hace=timedelta(0)):
        Mensaje.objects.bulk_create([
            Mensaje(conversacion=self.conversacion, remitente=self.ana, texto=f'Mensaje {i}')
            for i in range(cuantos)])
        if hace:
            Mensaje.objects.filter(texto__startswith='Mensaje ').update(
                fecha_hora=timezone.now() - hace)

    def test_el_mensaje_31_del_minuto_se_rechaza(self):
        # m1 de setUp ya cuenta: con 29 más son 30 en el último minuto
        self.llenar(chat.MAX_MENSAJES_POR_MINUTO - 1)
        self.client.force_login(self.ana)
        respuesta = self.client.post(self.url, {'texto': 'Uno de más'})
        self.assertEqual(respuesta.status_code, 429)
        self.assertContains(respuesta, 'Espera un minuto', status_code=429)
        self.assertFalse(Mensaje.objects.filter(texto='Uno de más').exists())

    def test_el_mensaje_30_si_pasa(self):
        self.llenar(chat.MAX_MENSAJES_POR_MINUTO - 2)
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post(self.url, {'texto': 'El 30'}).status_code, 302)

    def test_es_por_usuario_y_los_de_hace_mas_de_un_minuto_no_cuentan(self):
        self.llenar(chat.MAX_MENSAJES_POR_MINUTO - 1)
        # Ana llegó al límite, pero Luis puede responder
        self.client.force_login(self.luis.usuario)
        self.assertEqual(self.client.post(self.url, {'texto': 'Luis responde'}).status_code, 302)
        # Un minuto después, Ana puede escribir otra vez
        Mensaje.objects.filter(remitente=self.ana).update(
            fecha_hora=timezone.now() - timedelta(seconds=61))
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post(self.url, {'texto': 'Ya pasó un minuto'}).status_code,
                         302)

    def test_tambien_al_empezar_una_conversacion(self):
        self.llenar(chat.MAX_MENSAJES_POR_MINUTO - 1)
        self.client.force_login(self.ana)
        respuesta = self.client.post(self.url_con(self.marta), {'texto': 'Hola, Marta'})
        self.assertEqual(respuesta.status_code, 429)
        self.assertFalse(Mensaje.objects.filter(texto='Hola, Marta').exists())


# ===== Marcar como leído =====

class MarcarLeidoTests(ChatBase):

    def test_al_abrir_se_marcan_leidos_solo_los_del_otro(self):
        self.client.force_login(self.ana)
        self.client.get(self.url)
        self.m1.refresh_from_db()
        self.m2.refresh_from_db()
        self.assertTrue(self.m2.leido)    # de Luis: Ana ya lo vio
        self.assertFalse(self.m1.leido)   # de Ana: Luis todavía no lo ve

    def test_no_toca_otras_conversaciones(self):
        otra = Conversacion.objects.create(paciente=self.ana, especialista=self.marta.usuario)
        de_marta = crear_mensaje(otra, self.marta.usuario, 'De Marta')
        self.client.force_login(self.ana)
        self.client.get(self.url)
        de_marta.refresh_from_db()
        self.assertFalse(de_marta.leido)

    def test_la_lista_ya_no_muestra_no_leidos_despues_de_abrir(self):
        self.client.force_login(self.ana)
        self.assertContains(self.client.get(reverse('chat')), '1 sin leer')
        self.client.get(self.url)
        self.assertNotContains(self.client.get(reverse('chat')), 'sin leer')
        self.assertEqual(chat.total_no_leidos(self.ana), 0)
        self.assertEqual(chat.total_no_leidos(self.luis.usuario), 1)

    def test_un_ajeno_que_intenta_abrirla_no_marca_nada(self):
        for usuario in self.ajenos().values():
            self.client.force_login(usuario)
            self.client.get(self.url)
            self.client.get(self.url_nuevos, {'despues': 0})
        self.assertFalse(Mensaje.objects.filter(leido=True).exists())


# ===== Mensajes nuevos sin recargar (JSON) =====

class MensajesNuevosTests(ChatBase):

    def consultar(self, despues, usuario=None):
        self.client.force_login(usuario or self.ana)
        return self.client.get(self.url_nuevos, {'despues': despues})

    def test_solo_devuelve_los_posteriores_al_numero_dado(self):
        m3 = crear_mensaje(self.conversacion, self.luis.usuario, 'Tercero')
        respuesta = self.consultar(self.m1.pk)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta['Content-Type'], 'application/json')
        ids = [m['id'] for m in respuesta.json()['mensajes']]
        self.assertEqual(ids, [self.m2.pk, m3.pk])
        self.assertEqual(self.consultar(m3.pk).json()['mensajes'], [])

    def test_solo_de_esa_conversacion(self):
        otra = Conversacion.objects.create(paciente=self.ana, especialista=self.marta.usuario)
        crear_mensaje(otra, self.marta.usuario, 'De otra conversación')
        textos = [m['texto'] for m in self.consultar(0).json()['mensajes']]
        self.assertEqual(textos, ['Hola, Luis.', 'Hola, Ana. ¿Cómo estás?'])

    def test_dice_cuales_son_mios_y_la_fecha(self):
        mensajes = self.consultar(0).json()['mensajes']
        self.assertEqual([m['mio'] for m in mensajes], [True, False])
        local = timezone.localtime(self.m1.fecha_hora)
        self.assertEqual(mensajes[0]['fecha'],
                         local.strftime('%d/%m/%Y ') + f'{local.hour}:{local.minute:02d}')

    def test_no_incluye_correos_telefonos_ni_nombres(self):
        respuesta = self.consultar(0)
        contenido = respuesta.content.decode()
        for dato in ('@correo-privado.example', '33 9999 0000', 'luis_fisio', 'Pérez', 'López'):
            self.assertNotIn(dato, contenido)
        self.assertEqual(set(respuesta.json()['mensajes'][0]), {'id', 'texto', 'mio', 'fecha'})

    def test_el_texto_va_como_dato_no_como_html(self):
        crear_mensaje(self.conversacion, self.luis.usuario, '<b>hola</b>')
        mensajes = self.consultar(self.m2.pk).json()['mensajes']
        self.assertEqual(mensajes[0]['texto'], '<b>hola</b>')  # chat.js lo pone con textContent

    def test_marca_leidos_los_nuevos_del_otro(self):
        self.consultar(0)
        self.m2.refresh_from_db()
        self.assertTrue(self.m2.leido)

    def test_numero_invalido_da_400(self):
        for valor in ('', 'hola', '-1', '1.5', '9' * 30):
            with self.subTest(valor=valor):
                self.assertEqual(self.consultar(valor).status_code, 400)

    def test_maximo_50_por_consulta(self):
        Mensaje.objects.bulk_create([
            Mensaje(conversacion=self.conversacion, remitente=self.luis.usuario, texto=f'n{i}')
            for i in range(60)])
        self.assertEqual(len(self.consultar(0).json()['mensajes']), chat.MAX_NUEVOS_POR_CONSULTA)

    def test_solo_get(self):
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post(self.url_nuevos, {'despues': 0}).status_code, 405)

    def test_no_renueva_la_sesion(self):
        self.client.force_login(self.ana)
        sesion = self.client.session
        hace_10_minutos = time.time() - 600
        sesion[CLAVE_ULTIMA_ACTIVIDAD] = hace_10_minutos
        sesion.save()
        self.assertEqual(self.client.get(self.url_nuevos, {'despues': 0}).status_code, 200)
        self.assertEqual(self.client.session[CLAVE_ULTIMA_ACTIVIDAD], hace_10_minutos)
        # En cambio, abrir la conversación (una acción de la persona) sí la renueva
        self.client.get(self.url)
        self.assertGreater(self.client.session[CLAVE_ULTIMA_ACTIVIDAD], hace_10_minutos + 500)

    def test_la_pagina_le_pasa_los_datos_a_chat_js(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, f'data-url-nuevos="{self.url_nuevos}"')
        self.assertContains(respuesta, f'data-ultimo="{self.m2.pk}"')
        self.assertContains(respuesta, 'js/chat.js')

    def test_sin_javascript_recargar_muestra_los_nuevos(self):
        self.client.force_login(self.ana)
        self.client.get(self.url)
        crear_mensaje(self.conversacion, self.luis.usuario, 'Llegó después')
        self.assertContains(self.client.get(self.url), 'Llegó después')


# ===== Administrador: solo consulta =====

class AdminChatTests(ChatBase):

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.url_admin = reverse('admin:usuarios_conversacion_change',
                                 args=[self.conversacion.pk])

    def test_consulta_la_conversacion_con_sus_mensajes(self):
        respuesta = self.client.get(self.url_admin)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Hola, Luis.')
        self.assertContains(respuesta, 'Hola, Ana. ¿Cómo estás?')
        self.assertEqual(self.client.get(
            reverse('admin:usuarios_conversacion_changelist')).status_code, 200)

    def test_consultar_desde_el_admin_no_marca_leido(self):
        self.client.get(reverse('admin:usuarios_conversacion_changelist'))
        self.client.get(self.url_admin)
        self.assertFalse(Mensaje.objects.filter(leido=True).exists())

    def test_no_crea_edita_ni_borra(self):
        from django.contrib import admin as admin_django
        modelo = admin_django.site._registry[Conversacion]
        peticion = self.client.get(self.url_admin).wsgi_request
        self.assertFalse(modelo.has_add_permission(peticion))
        self.assertFalse(modelo.has_change_permission(peticion, self.conversacion))
        self.assertFalse(modelo.has_delete_permission(peticion, self.conversacion))
        inline = MensajeInline(Conversacion, admin_django.site)
        self.assertFalse(inline.has_add_permission(peticion, self.conversacion))
        self.assertFalse(inline.has_change_permission(peticion, self.conversacion))
        self.assertFalse(inline.has_delete_permission(peticion, self.conversacion))
        self.assertIsInstance(modelo, ConversacionAdmin)
        # Los mensajes no tienen pantalla propia (no hay mensajes sueltos que editar)
        self.assertNotIn(Mensaje, admin_django.site._registry)
        # Un POST al detalle no cambia nada
        self.client.post(self.url_admin, {'mensajes-0-texto': 'Editado'})
        self.m1.refresh_from_db()
        self.assertEqual(self.m1.texto, 'Hola, Luis.')
        respuesta = self.client.post(reverse('admin:usuarios_conversacion_delete',
                                             args=[self.conversacion.pk]), {'post': 'yes'})
        self.assertEqual(respuesta.status_code, 403)
        self.assertTrue(Conversacion.objects.filter(pk=self.conversacion.pk).exists())

    def test_la_administradora_no_la_ve_desde_la_app(self):
        """Desde la app no la abre: la app la manda a la portada del panel interno."""
        self.assertRedirects(self.client.get(self.url), reverse('admin:index'),
                             fetch_redirect_response=False)

    def test_eliminar_la_cuenta_borra_sus_conversaciones(self):
        respuesta = self.client.get(reverse('admin:usuarios_usuario_delete',
                                            args=[self.ana.pk]))
        self.assertFalse(respuesta.context['perms_lacking'])
        self.ana.delete()
        self.assertFalse(Conversacion.objects.exists())
        self.assertFalse(Mensaje.objects.exists())


# ===== Datos de ejemplo y textos legales =====

class DatosEjemploChatTests(TestCase):

    @override_settings(DEBUG=True)
    def test_crea_conversaciones_de_ana_sin_duplicar(self):
        for _ in range(2):
            call_command('datos_ejemplo', stdout=StringIO())
        ana = Usuario.objects.get(username='ejemplo_ana')
        conversaciones = Conversacion.objects.filter(paciente=ana)
        self.assertEqual(conversaciones.count(), 3)
        for conversacion in conversaciones:
            self.assertTrue(PerfilEspecialista.objects.filter(
                usuario=conversacion.especialista, estado_verificacion=VERIFICADO).exists())
        total = sum(len(mensajes) for mensajes in CONVERSACIONES_DE_ANA.values())
        self.assertEqual(Mensaje.objects.filter(conversacion__paciente=ana).count(), total)
        self.assertGreater(chat.total_no_leidos(ana), 0)


class TextosLegalesDelChatTests(TestCase):
    terminos = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_TERMINOS)
    privacidad = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_PRIVACIDAD)

    def test_el_chat_ya_no_dice_todavia_no_disponible(self):
        inicio = self.terminos.index('Chat:')
        self.assertNotIn('todavía no está disponible', self.terminos[inicio:inicio + 200])
        self.assertNotIn('Cuando exista el chat', self.privacidad)

    def test_el_administrador_puede_consultar_para_moderar(self):
        self.assertIn('El Administrador de Physio puede consultar los chats solo para moderar',
                      self.terminos)
        self.assertIn('no marca los mensajes como leídos', self.terminos)
        self.assertIn('moderar, incluidos los chats', self.privacidad)
        self.assertIn('Soporte no tiene acceso a los chats', self.terminos)

    def test_los_limites_salen_del_codigo(self):
        self.assertIn(f'hasta {Mensaje.MAX_TEXTO} caracteres', self.terminos)
        self.assertIn(f'{chat.MAX_MENSAJES_POR_MINUTO} mensajes por minuto', self.terminos)

    def test_privacidad_dice_que_datos_guarda_y_cuando_se_borran(self):
        self.assertIn('Del chat:', self.privacidad)
        self.assertIn('tus conversaciones del chat con todos sus mensajes', self.privacidad)

    def test_las_paginas_se_ven(self):
        for ruta in ('terminos', 'privacidad'):
            with self.subTest(ruta=ruta):
                self.assertContains(self.client.get(reverse(ruta)), 'chat')


# ===== Regresar de una conversación (?desde=) =====

def href_regresar(respuesta):
    """La dirección del botón Regresar de la conversación."""
    return respuesta.context['regresar_url']


class RegresarDeLaConversacionTests(ChatBase):
    """Desde "¡Escríbeme!" del perfil, Regresar vuelve a ese perfil; desde la lista
    del chat (o con cualquier otro ?desde=), a /chat/."""

    def setUp(self):
        super().setUp()
        self.url_perfil = reverse('perfil_especialista', args=[self.luis.pk])
        self.desde = f'perfil-{self.luis.pk}'

    def ver(self, desde=None, usuario=None):
        self.client.force_login(usuario or self.ana)
        return self.client.get(self.url, {'desde': desde} if desde is not None else {})

    def test_desde_el_perfil_regresa_al_perfil(self):
        # El botón del perfil lleva a la conversación con ?desde=perfil-N...
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url_con(self.luis), follow=True)
        self.assertEqual(respuesta.redirect_chain[-1][0], f'{self.url}?desde={self.desde}')
        # ...y ahí Regresar vuelve al perfil (el HTML lo trae en el botón)
        self.assertEqual(href_regresar(respuesta), self.url_perfil)
        self.assertContains(respuesta, f'class="boton-regresar" href="{self.url_perfil}"')

    def test_desde_la_lista_del_chat_regresa_a_la_lista(self):
        self.client.force_login(self.ana)
        lista = self.client.get(reverse('chat')).content.decode()
        self.assertIn(f'href="{self.url}"', lista)  # la lista no agrega ?desde=
        self.assertEqual(href_regresar(self.ver()), reverse('chat'))

    def test_al_enviar_un_mensaje_conserva_el_regreso(self):
        respuesta = self.ver(self.desde)
        self.assertContains(respuesta, f'action="{self.url}?desde={self.desde}"')
        respuesta = self.client.post(f'{self.url}?desde={self.desde}', {'texto': 'Hola otra vez'})
        mensaje = Mensaje.objects.get(texto='Hola otra vez')
        self.assertRedirects(respuesta, f'{self.url}?desde={self.desde}#mensaje-{mensaje.pk}',
                             fetch_redirect_response=False)
        # Sin ?desde=, el formulario y la redirección tampoco lo agregan
        self.assertContains(self.ver(), f'action="{self.url}"')

    def test_primer_mensaje_desde_el_perfil_conserva_el_regreso(self):
        self.client.force_login(self.beto)
        respuesta = self.client.post(self.url_con(self.marta), {'texto': 'Hola, Marta'},
                                     follow=True)
        self.assertEqual(href_regresar(respuesta),
                         reverse('perfil_especialista', args=[self.marta.pk]))

    def test_valores_que_no_estan_en_la_lista_regresan_al_chat(self):
        otro_doctor = crear_especialista('otro_fisio', 'Otro', 'Doctor')
        malos = ['', 'perfil', 'perfil-', f'perfil-{self.luis.pk}x', f'x-perfil-{self.luis.pk}',
                 'perfil-99999', 'perfil-1234567890', 'perfil-²', 'perfil-٣',
                 f'perfil-{otro_doctor.pk}',            # público, pero de OTRO especialista
                 f'perfil-{self.marta.pk}',
                 'https://malo.example/', '//malo.example', '/especialistas/1/',
                 'javascript:alert(1)', f' perfil-{self.luis.pk}', f'perfil-{self.luis.pk}\n']
        for malo in malos:
            with self.subTest(desde=malo):
                respuesta = self.ver(malo)
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(href_regresar(respuesta), reverse('chat'))
                self.assertEqual(respuesta.context['desde'], '')
                self.assertNotContains(respuesta, 'malo.example')
                self.assertNotContains(respuesta, 'javascript:')
                self.assertContains(respuesta, f'action="{self.url}"')

    def test_si_el_perfil_deja_de_ser_publico_regresa_al_chat(self):
        for cambio in ({'estado_verificacion': PerfilEspecialista.Verificacion.PENDIENTE},
                       {'estado_verificacion': PerfilEspecialista.Verificacion.RECHAZADO}):
            with self.subTest(cambio=cambio):
                PerfilEspecialista.objects.filter(pk=self.luis.pk).update(**cambio)
                self.assertEqual(href_regresar(self.ver(self.desde)), reverse('chat'))
        PerfilEspecialista.objects.filter(pk=self.luis.pk).update(estado_verificacion=VERIFICADO)
        Usuario.objects.filter(pk=self.luis.usuario.pk).update(is_active=False)
        self.assertEqual(href_regresar(self.ver(self.desde)), reverse('chat'))

    def test_el_especialista_siempre_regresa_a_su_lista(self):
        respuesta = self.ver(self.desde, usuario=self.luis.usuario)
        self.assertEqual(href_regresar(respuesta), reverse('chat'))

    def test_desde_no_abre_conversaciones_ajenas(self):
        for nombre, usuario in self.ajenos().items():
            with self.subTest(usuario=nombre):
                self.assertIn(self.ver(self.desde, usuario=usuario).status_code, {codigo_negado(usuario, 403), codigo_negado(usuario, 404)})
