"""Pruebas de reseñas y comentarios (RF-10, RF-11, RF-13).

Correr solo estas: python manage.py test usuarios.tests_resenas --noinput
"""
import re
from datetime import timedelta
from io import StringIO

from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.models import LogEntry
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import (
    Cita, ComentarioResena, MotivoOcultar, PerfilEspecialista, Resena, Usuario, nombre_abreviado,
)
from .resenas import resumen

CONTRASENA = 'Fisio-2026-segura'


def crear_paciente(usuario, nombre='Ana', apellido='López García'):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=Usuario.Rol.PACIENTE)


def crear_especialista(usuario, nombre, apellido, ciudad='Guadalajara', estado='Jalisco'):
    doctor = Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=Usuario.Rol.DOCTOR)
    return PerfilEspecialista.objects.create(
        usuario=doctor, especialidad='Fisioterapia deportiva', ciudad=ciudad,
        municipio=ciudad, estado=estado, direccion='Calle 1',
        estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)


def crear_cita(paciente, perfil, dias_atras=3, estado=Cita.Estado.COMPLETADA):
    """Cita de hace unos días (por defecto, completada)."""
    return Cita.objects.create(
        paciente=paciente, especialista=perfil.usuario, estado=estado,
        fecha_hora=timezone.now() - timedelta(days=dias_atras))


def crear_resena(paciente, perfil, estrellas=5, texto='', motivo='', dias_atras=3, **datos):
    """Reseña con su cita completada. motivo: si viene, la reseña queda oculta."""
    cita = crear_cita(paciente, perfil, dias_atras)
    resena = Resena.objects.create(cita=cita, calificacion=estrellas, comentario=texto, **datos)
    if motivo:
        resena.ocultar(motivo, admin=None)
    return resena


OFENSIVO = MotivoOcultar.OFENSIVO
SPAM = MotivoOcultar.SPAM_FALSA


class ResenasBase(TestCase):
    """Luis es especialista. Ana y Beto tuvieron una cita completada con él.
    Carla solo tiene una cita confirmada (futura). Marta es otra especialista."""

    def setUp(self):
        self.luis = crear_especialista('luis_fisio', 'Luis', 'Pérez')
        self.marta = crear_especialista('marta_fisio', 'Marta', 'Ruiz')
        self.ana = crear_paciente('ana', 'Ana', 'López García')
        self.beto = crear_paciente('beto', 'Beto', 'Sánchez')
        self.carla = crear_paciente('carla', 'Carla', 'Díaz')
        self.cita_ana = crear_cita(self.ana, self.luis)
        self.cita_beto = crear_cita(self.beto, self.luis, dias_atras=5)
        self.cita_carla = Cita.objects.create(
            paciente=self.carla, especialista=self.luis.usuario,
            fecha_hora=timezone.now() + timedelta(days=2), estado=Cita.Estado.CONFIRMADA)
        self.url_perfil = reverse('perfil_especialista', args=[self.luis.pk])


# ===== Calificar (RF-10) =====

class CalificarCitaTests(ResenasBase):

    def url(self, cita):
        return reverse('calificar_cita', args=[cita.pk])

    def test_ruta(self):
        self.assertEqual(self.url(self.cita_ana), f'/mis-citas/{self.cita_ana.pk}/calificar/')

    def test_formulario_con_botones_de_opcion_y_csrf(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url(self.cita_ana))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'type="radio"', count=5)
        self.assertContains(respuesta, 'name="calificacion"', count=5)
        self.assertContains(respuesta, 'csrfmiddlewaretoken')
        self.assertContains(respuesta, 'Luis Pérez')
        self.assertContains(respuesta, 'maxlength="500"')

    def test_califica_su_cita_completada(self):
        self.client.force_login(self.ana)
        respuesta = self.client.post(self.url(self.cita_ana),
                                     {'calificacion': '4', 'comentario': '  Muy buena atención. '})
        self.assertRedirects(respuesta, f"{reverse('mis_citas')}#cita-{self.cita_ana.pk}",
                             fetch_redirect_response=False)
        resena = Resena.objects.get(cita=self.cita_ana)
        self.assertEqual(resena.calificacion, 4)
        self.assertEqual(resena.comentario, 'Muy buena atención.')
        self.assertTrue(resena.visible)

    def test_comentario_es_opcional(self):
        self.client.force_login(self.ana)
        self.client.post(self.url(self.cita_ana), {'calificacion': '5'})
        self.assertEqual(Resena.objects.get(cita=self.cita_ana).comentario, '')

    def test_no_califica_cita_ajena(self):
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(self.url(self.cita_ana)).status_code, 404)
        respuesta = self.client.post(self.url(self.cita_ana), {'calificacion': '1'})
        self.assertEqual(respuesta.status_code, 404)
        self.assertFalse(Resena.objects.exists())

    def test_no_califica_cita_no_completada(self):
        self.client.force_login(self.carla)
        for estado in (Cita.Estado.CONFIRMADA, Cita.Estado.SOLICITADA, Cita.Estado.CANCELADA,
                       Cita.Estado.RECHAZADA):
            with self.subTest(estado=estado):
                Cita.objects.filter(pk=self.cita_carla.pk).update(estado=estado)
                respuesta = self.client.post(self.url(self.cita_carla), {'calificacion': '5'},
                                             follow=True)
                self.assertRedirects(respuesta, reverse('mis_citas'))
                self.assertContains(respuesta, 'Solo puedes calificar citas completadas.')
        self.assertFalse(Resena.objects.exists())

    def test_no_califica_dos_veces(self):
        self.client.force_login(self.ana)
        self.client.post(self.url(self.cita_ana), {'calificacion': '5'})
        respuesta = self.client.post(self.url(self.cita_ana), {'calificacion': '1'}, follow=True)
        self.assertContains(respuesta, 'Ya calificaste esta cita.')
        self.assertEqual(Resena.objects.filter(cita=self.cita_ana).count(), 1)
        self.assertEqual(Resena.objects.get(cita=self.cita_ana).calificacion, 5)
        # El formulario ya no se muestra
        self.assertRedirects(self.client.get(self.url(self.cita_ana)), reverse('mis_citas'))

    def test_la_base_no_deja_dos_resenas_por_cita(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=5)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Resena.objects.create(cita=self.cita_ana, calificacion=3)

    def test_calificacion_fuera_de_1_a_5(self):
        self.client.force_login(self.ana)
        for valor in ('0', '6', '-1', '10', 'cinco', '4.5', ''):
            with self.subTest(valor=valor):
                respuesta = self.client.post(self.url(self.cita_ana), {'calificacion': valor})
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, 'Elige de 1 a 5 estrellas.')
        self.assertFalse(Resena.objects.exists())

    def test_la_base_rechaza_calificacion_fuera_de_rango(self):
        for valor in (0, 6):
            with self.subTest(valor=valor), self.assertRaises(IntegrityError), \
                    transaction.atomic():
                Resena.objects.create(cita=self.cita_ana, calificacion=valor)

    def test_comentario_maximo_500(self):
        self.client.force_login(self.ana)
        respuesta = self.client.post(self.url(self.cita_ana),
                                     {'calificacion': '5', 'comentario': 'a' * 501})
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Resena.objects.exists())
        self.client.post(self.url(self.cita_ana), {'calificacion': '5', 'comentario': 'a' * 500})
        self.assertEqual(len(Resena.objects.get().comentario), 500)

    def test_no_se_puede_cambiar_visible_desde_el_formulario(self):
        self.client.force_login(self.ana)
        self.client.post(self.url(self.cita_ana), {'calificacion': '5', 'visible': ''})
        self.assertTrue(Resena.objects.get().visible)

    def test_sin_sesion_va_a_entrar_y_regresa(self):
        url = self.url(self.cita_ana)
        self.assertRedirects(self.client.get(url), f"{reverse('entrar')}?next={url}",
                             fetch_redirect_response=False)
        self.assertRedirects(self.client.post(url, {'calificacion': '5'}),
                             f"{reverse('entrar')}?next={url}", fetch_redirect_response=False)
        self.assertFalse(Resena.objects.exists())

    def test_otro_rol_403(self):
        self.client.force_login(self.luis.usuario)
        self.assertEqual(self.client.get(self.url(self.cita_ana)).status_code, 403)

    def test_post_requiere_token_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.ana)
        self.assertEqual(cliente.post(self.url(self.cita_ana), {'calificacion': '5'}).status_code,
                         403)
        self.assertFalse(Resena.objects.exists())

    def test_mis_citas_boton_calificar_y_luego_ya_calificaste(self):
        self.client.force_login(self.ana)
        html = self.client.get(reverse('mis_citas')).content.decode()
        tarjeta = html.split(f'id="cita-{self.cita_ana.pk}"')[1].split('</li>')[0]
        self.assertIn(f'href="{self.url(self.cita_ana)}"', tarjeta)
        self.assertIn('>Calificar</a>', tarjeta)

        self.client.post(self.url(self.cita_ana), {'calificacion': '4'})
        html = self.client.get(reverse('mis_citas')).content.decode()
        tarjeta = html.split(f'id="cita-{self.cita_ana.pk}"')[1].split('</li>')[0]
        self.assertIn('Ya calificaste esta cita', tarjeta)
        self.assertIn('4 de 5 estrellas', tarjeta)
        self.assertNotIn('>Calificar</a>', tarjeta)

    def test_mis_citas_sin_boton_en_citas_no_completadas(self):
        self.client.force_login(self.carla)
        self.assertNotContains(self.client.get(reverse('mis_citas')), '>Calificar</a>')

    def test_estrellas_empiezan_vacias_aunque_no_cargue_el_css(self):
        self.client.force_login(self.ana)
        html = self.client.get(self.url(self.cita_ana)).content.decode()
        estrellas = re.findall(r'<svg class="estrella"[^>]*>', html)
        self.assertEqual(len(estrellas), 5)
        for svg in estrellas:
            self.assertIn('fill="none"', svg)
        self.assertNotIn(' checked', html.split('estrellas-opciones')[1].split('</fieldset>')[0])

    def test_vuelve_con_la_estrella_elegida_si_hay_error(self):
        self.client.force_login(self.ana)
        respuesta = self.client.post(self.url(self.cita_ana),
                                     {'calificacion': '3', 'comentario': 'a' * 501})
        html = respuesta.content.decode()
        self.assertRegex(html, r'value="3" checked')
        self.assertEqual(html.count(' checked'), 1)

    def test_aviso_va_arriba_del_boton_enviar(self):
        self.client.force_login(self.ana)
        html = self.client.get(self.url(self.cita_ana)).content.decode()
        aviso = html.index('Tu reseña será pública en el perfil del especialista')
        self.assertLess(aviso, html.index('Enviar calificación'))
        self.assertLess(html.index('Tu reseña será pública sin tu nombre'),
                        html.index('Enviar calificación'))

    def test_casilla_publicar_sin_mi_nombre(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url(self.cita_ana))
        self.assertContains(respuesta, 'Publicar sin mi nombre')
        self.assertContains(respuesta, 'type="checkbox" name="anonima"')
        # Por defecto se publica con nombre
        self.client.post(self.url(self.cita_ana), {'calificacion': '5'})
        self.assertFalse(Resena.objects.get(cita=self.cita_ana).anonima)
        # Con la casilla marcada: sin nombre
        self.client.force_login(self.beto)
        self.client.post(self.url(self.cita_beto), {'calificacion': '4', 'anonima': 'on'})
        self.assertTrue(Resena.objects.get(cita=self.cita_beto).anonima)

    def test_con_la_casilla_marcada_el_servidor_elige_el_aviso_sin_nombre(self):
        self.client.force_login(self.ana)
        html = self.client.post(self.url(self.cita_ana),
                                {'calificacion': '', 'anonima': 'on'}).content.decode()
        self.assertIn('<span class="aviso-con-nombre" hidden>', html)
        self.assertIn('<span class="aviso-sin-nombre">', html)

    def test_mis_citas_avisa_si_la_resena_fue_ocultada(self):
        resena = Resena.objects.create(cita=self.cita_ana, calificacion=1, comentario='Feo')
        self.client.force_login(self.ana)
        html = self.client.get(reverse('mis_citas')).content.decode()
        self.assertNotIn('ocultada por moderación', html)
        resena.ocultar(MotivoOcultar.DATOS_PERSONALES, admin=None)
        html = self.client.get(reverse('mis_citas')).content.decode()
        tarjeta = html.split(f'id="cita-{self.cita_ana.pk}"')[1].split('</li>')[0]
        self.assertIn('Tu reseña fue ocultada por moderación:', tarjeta)
        self.assertIn('datos personales', tarjeta)
        self.assertIn(f'href="{reverse("reportar_incidencia", args=["otro"])}"', tarjeta)
        self.assertIn('pide una revisión en Ayuda', tarjeta)


# ===== Perfil público: promedio, lista, nombre abreviado =====

class PerfilConResenasTests(ResenasBase):

    def test_sin_resenas(self):
        respuesta = self.client.get(self.url_perfil)
        self.assertContains(respuesta, 'Aún no hay reseñas.')

    def test_promedio_y_numero(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=5, comentario='Excelente')
        Resena.objects.create(cita=self.cita_beto, calificacion=4)
        respuesta = self.client.get(self.url_perfil)  # sin sesión
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'Aún no hay reseñas.')
        self.assertContains(respuesta, '<strong>4.5</strong>')
        self.assertContains(respuesta, '(2 reseñas)')
        self.assertContains(respuesta, 'Excelente')
        self.assertContains(respuesta, 'Cita completada')
        self.assertEqual(resumen(self.luis.usuario), {'promedio': 4.5, 'total': 2})

    def test_una_resena_en_singular(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=4)
        self.assertContains(self.client.get(self.url_perfil), '(1 reseña)')

    def test_resena_oculta_se_muestra_con_motivo_sin_texto_ni_nombre(self):
        Resena.objects.create(cita=self.cita_beto, calificacion=4, comentario='Visible')
        oculta = Resena.objects.create(cita=self.cita_ana, calificacion=1,
                                       comentario='Texto ofensivo de prueba')
        ComentarioResena.objects.create(resena=oculta, paciente=self.beto,
                                        comentario='Respuesta a la oculta')
        oculta.ocultar(OFENSIVO, admin=None)
        html = self.client.get(self.url_perfil).content.decode()
        tarjeta = html.split(f'id="resena-{oculta.pk}"')[1].split('</li>')[0]
        self.assertIn('Reseña ocultada por moderación: lenguaje ofensivo', tarjeta)
        self.assertNotIn('Texto ofensivo de prueba', html)
        self.assertNotIn('Ana L.', html)
        self.assertNotIn('estrellas', tarjeta)
        self.assertNotIn('Respuesta a la oculta', html)  # sus comentarios tampoco
        self.assertIn('Visible', html)

    def test_oculta_cuenta_en_el_promedio_salvo_spam(self):
        Resena.objects.create(cita=self.cita_beto, calificacion=5)
        crear_resena(self.carla, self.luis, estrellas=2, motivo=OFENSIVO)
        # Ofensivo: la opinión era real, cuenta -> (5 + 2) / 2
        self.assertEqual(resumen(self.luis.usuario), {'promedio': 3.5, 'total': 2})
        for motivo in (MotivoOcultar.DATOS_PERSONALES, MotivoOcultar.ILEGAL):
            with self.subTest(motivo=motivo):
                Resena.objects.filter(calificacion=2).update(motivo_oculta=motivo)
                self.assertEqual(resumen(self.luis.usuario)['total'], 2)
        # Spam o reseña falsa: no cuenta
        crear_resena(self.ana, self.luis, estrellas=1, motivo=SPAM)
        self.assertEqual(resumen(self.luis.usuario), {'promedio': 3.5, 'total': 2})
        respuesta = self.client.get(self.url_perfil)
        self.assertContains(respuesta, '<strong>3.5</strong>')
        self.assertContains(respuesta, '(2 reseñas)')
        self.assertContains(respuesta, 'Reseña ocultada por moderación: spam o reseña falsa')

    def test_solo_spam_no_tiene_promedio_pero_se_ve_el_aviso(self):
        crear_resena(self.carla, self.luis, estrellas=1, motivo=SPAM)
        respuesta = self.client.get(self.url_perfil)
        self.assertEqual(resumen(self.luis.usuario), {'promedio': None, 'total': 0})
        self.assertNotContains(respuesta, 'class="promedio"')
        self.assertNotContains(respuesta, 'Aún no hay reseñas.')
        self.assertContains(respuesta, 'Reseña ocultada por moderación: spam o reseña falsa')

    def test_aviso_de_que_no_se_ocultan_por_ser_negativas(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=1)
        self.assertContains(self.client.get(self.url_perfil),
                            'Las reseñas no se ocultan por ser negativas')

    def test_publicada_sin_nombre(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=5, comentario='Muy bien',
                              anonima=True)
        respuesta = self.client.get(self.url_perfil)
        self.assertContains(respuesta, 'Paciente de Physio')
        self.assertNotContains(respuesta, 'Ana L.')
        self.assertNotContains(respuesta, 'Ana')

    def test_nombre_del_paciente_abreviado(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=5)
        respuesta = self.client.get(self.url_perfil)
        self.assertContains(respuesta, 'Ana L.')
        for privado in ('López', 'García', 'ana@correo-privado.example', '>ana<'):
            self.assertNotContains(respuesta, privado)

    def test_nombre_abreviado(self):
        casos = [
            (('Ana', 'López García'), 'Ana L.'),
            (('Miguel Ángel', 'Cruz Herrera'), 'Miguel Ángel C.'),
            (('  José ', ' ávila'), 'José Á.'),
            (('Luis', ''), 'Luis'),
            (('', ''), 'Paciente'),
        ]
        for (nombre, apellido), esperado in casos:
            with self.subTest(nombre=nombre, apellido=apellido):
                usuario = Usuario(first_name=nombre, last_name=apellido)
                self.assertEqual(nombre_abreviado(usuario), esperado)

    def test_texto_se_escapa(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=5,
                              comentario='<script>alert("x")</script><b>negritas</b>')
        Usuario.objects.filter(pk=self.beto.pk).update(first_name='<img src=x onerror=alert(1)>')
        resena = Resena.objects.create(cita=self.cita_beto, calificacion=4)
        otra = crear_resena(self.carla, self.luis)
        ComentarioResena.objects.create(resena=otra, paciente=self.ana,
                                        comentario='<i>hola</i>')
        html = self.client.get(self.url_perfil).content.decode()
        self.assertNotIn('<script>alert', html)
        self.assertNotIn('<b>negritas', html)
        self.assertNotIn('<img src=x', html)
        self.assertNotIn('<i>hola', html)
        self.assertIn('&lt;script&gt;', html)
        self.assertIn('&lt;img src=x onerror=alert(1)&gt;', html)
        self.assertIn('&lt;i&gt;hola&lt;/i&gt;', html)
        self.assertTrue(resena.pk)

    def test_de_la_mas_reciente_a_la_mas_antigua_y_paginada(self):
        # 7 reseñas: la de "hace 1 día" es la más reciente
        for numero in range(1, 8):
            paciente = crear_paciente(f'p{numero}', f'Paciente{numero}', 'Prueba')
            resena = crear_resena(paciente, self.luis, texto=f'Reseña número {numero}.')
            Resena.objects.filter(pk=resena.pk).update(
                fecha=timezone.now() - timedelta(days=numero))
        html = self.client.get(self.url_perfil).content.decode()
        posiciones = [html.index(f'Reseña número {n}.') for n in range(1, 6)]
        self.assertEqual(posiciones, sorted(posiciones))
        self.assertNotIn('Reseña número 6.', html)
        self.assertIn('Página 1 de 2', html)
        self.assertIn('(7 reseñas)', html)
        segunda = self.client.get(self.url_perfil, {'pagina_resenas': 2}).content.decode()
        self.assertIn('Reseña número 6.', segunda)
        self.assertIn('Reseña número 7.', segunda)
        self.assertNotIn('Reseña número 1.', segunda)
        # Una página inválida no falla
        self.assertEqual(self.client.get(self.url_perfil, {'pagina_resenas': 'x'}).status_code,
                         200)

    def test_comentarios_visibles_debajo_de_la_resena(self):
        resena = Resena.objects.create(cita=self.cita_ana, calificacion=5, comentario='Muy bien')
        ComentarioResena.objects.create(resena=resena, paciente=self.beto,
                                        comentario='Coincido contigo')
        oculto = ComentarioResena.objects.create(resena=resena, paciente=self.carla,
                                                 comentario='Mi teléfono es 55 1234 5678')
        oculto.ocultar(MotivoOcultar.DATOS_PERSONALES, admin=None)
        html = self.client.get(self.url_perfil).content.decode()
        tarjeta = html.split(f'id="resena-{resena.pk}"')[1]
        self.assertIn('Coincido contigo', tarjeta)
        self.assertIn('Beto S.', tarjeta)
        self.assertIn('Comentario ocultado por moderación: datos personales', tarjeta)
        self.assertNotIn('55 1234 5678', html)
        self.assertNotIn('Carla D.', html)

    def test_promedio_en_la_cabecera_del_perfil(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=4)
        self.assertContains(self.client.get(self.url_perfil), 'class="perfil-promedio"')


class BuscadorConCalificacionTests(ResenasBase):

    def test_tarjeta_muestra_el_promedio(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=5)
        Resena.objects.create(cita=self.cita_beto, calificacion=4)
        crear_resena(self.carla, self.luis, estrellas=1, motivo=SPAM)  # no cuenta
        respuesta = self.client.get(reverse('buscar_especialistas'))
        self.assertContains(respuesta, '<strong>4.5</strong>')
        self.assertContains(respuesta, '(2 reseñas)')

    def test_tarjeta_cuenta_oculta_por_ofensiva(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=5)
        crear_resena(self.carla, self.luis, estrellas=2, motivo=OFENSIVO)
        respuesta = self.client.get(reverse('buscar_especialistas'))
        self.assertContains(respuesta, '<strong>3.5</strong>')
        self.assertContains(respuesta, '(2 reseñas)')

    def test_sin_resenas_no_muestra_promedio(self):
        self.assertNotContains(self.client.get(reverse('buscar_especialistas')),
                               'class="promedio"')

    def test_con_lugar_ordena_por_calificacion_sin_contar_spam(self):
        # Luis 4.5; Marta 5 + una de 1 oculta por spam (no cuenta: sigue en 5)
        Resena.objects.create(cita=self.cita_ana, calificacion=5)
        Resena.objects.create(cita=self.cita_beto, calificacion=4)
        crear_resena(self.carla, self.marta, estrellas=5)
        crear_resena(self.ana, self.marta, estrellas=1, motivo=SPAM)
        sin_resenas = crear_especialista('aaron_fisio', 'Aarón', 'Abad')
        respuesta = self.client.get(reverse('buscar_especialistas'), {'estado': 'Jalisco'})
        orden = [p.pk for p in respuesta.context['pagina'].object_list]
        self.assertEqual(orden, [self.marta.pk, self.luis.pk, sin_resenas.pk])
        marta = respuesta.context['pagina'].object_list[0]
        self.assertEqual((marta.promedio, marta.total_resenas), (5, 1))


# ===== Comentar (RF-11) =====

class ComentarResenaTests(ResenasBase):

    def setUp(self):
        super().setUp()
        self.resena = Resena.objects.create(cita=self.cita_ana, calificacion=5,
                                            comentario='Muy buena atención')
        self.url = reverse('comentar_resena', args=[self.resena.pk])

    def test_paciente_con_cita_completada_comenta(self):
        self.client.force_login(self.beto)
        respuesta = self.client.post(self.url, {'comentario': '  Coincido. '})
        self.assertRedirects(respuesta, f'{self.url_perfil}#resena-{self.resena.pk}',
                             fetch_redirect_response=False)
        comentario = ComentarioResena.objects.get()
        self.assertEqual((comentario.paciente, comentario.comentario), (self.beto, 'Coincido.'))
        self.assertTrue(comentario.visible)

    def test_sin_cita_completada_con_ese_especialista_no_comenta(self):
        self.client.force_login(self.carla)  # solo tiene una cita confirmada
        respuesta = self.client.post(self.url, {'comentario': 'Hola'}, follow=True)
        self.assertContains(respuesta, 'Solo pueden comentar los pacientes que tuvieron una cita '
                                       'completada con este especialista.')
        # Una cita completada con OTRA especialista tampoco cuenta
        crear_cita(self.carla, self.marta)
        self.client.post(self.url, {'comentario': 'Hola'})
        self.assertFalse(ComentarioResena.objects.exists())

    def test_el_autor_no_comenta_su_propia_resena(self):
        self.client.force_login(self.ana)
        self.client.post(self.url, {'comentario': 'Me respondo'})
        self.assertFalse(ComentarioResena.objects.exists())

    def test_un_comentario_por_paciente_por_resena(self):
        self.client.force_login(self.beto)
        self.client.post(self.url, {'comentario': 'Primero'})
        respuesta = self.client.post(self.url, {'comentario': 'Segundo'}, follow=True)
        self.assertContains(respuesta, 'Ya comentaste esta reseña.')
        self.assertEqual(ComentarioResena.objects.count(), 1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            ComentarioResena.objects.create(resena=self.resena, paciente=self.beto,
                                            comentario='Tercero')

    def test_especialista_y_otros_roles_no_comentan(self):
        for rol in (Usuario.Rol.DOCTOR, Usuario.Rol.SOPORTE, Usuario.Rol.ADMIN):
            with self.subTest(rol=rol):
                usuario = Usuario.objects.create_user(f'u_{rol}', f'{rol}@x.example', CONTRASENA,
                                                      rol=rol)
                self.client.force_login(usuario)
                self.client.post(self.url, {'comentario': 'Hola'})
        self.client.force_login(self.luis.usuario)
        self.client.post(self.url, {'comentario': 'Gracias'})
        self.assertFalse(ComentarioResena.objects.exists())

    def test_sin_sesion_va_a_entrar_y_regresa_al_perfil(self):
        respuesta = self.client.post(self.url, {'comentario': 'Hola'})
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next={self.url_perfil}",
                             fetch_redirect_response=False)
        self.assertFalse(ComentarioResena.objects.exists())

    def test_resena_oculta_o_inexistente_da_404(self):
        self.client.force_login(self.beto)
        self.resena.ocultar(OFENSIVO, admin=None)
        self.assertEqual(self.client.post(self.url, {'comentario': 'Hola'}).status_code, 404)
        self.assertEqual(self.client.post(reverse('comentar_resena', args=[99999]),
                                          {'comentario': 'Hola'}).status_code, 404)
        self.assertFalse(ComentarioResena.objects.exists())

    def test_especialista_no_publico_da_404(self):
        PerfilEspecialista.objects.filter(pk=self.luis.pk).update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(self.beto)
        self.assertEqual(self.client.post(self.url, {'comentario': 'Hola'}).status_code, 404)

    def test_solo_por_post_con_token(self):
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.beto)
        self.assertEqual(cliente.post(self.url, {'comentario': 'Hola'}).status_code, 403)
        self.assertFalse(ComentarioResena.objects.exists())

    def test_maximo_300_y_no_vacio(self):
        self.client.force_login(self.beto)
        for texto in ('a' * 301, '   ', ''):
            with self.subTest(largo=len(texto)):
                self.client.post(self.url, {'comentario': texto})
        self.assertFalse(ComentarioResena.objects.exists())
        self.client.post(self.url, {'comentario': 'a' * 300})
        self.assertEqual(ComentarioResena.objects.count(), 1)

    def test_regresa_a_la_misma_pagina_de_resenas(self):
        self.client.force_login(self.beto)
        respuesta = self.client.post(self.url, {'comentario': 'Hola', 'pagina_resenas': '2'})
        self.assertEqual(respuesta['Location'],
                         f'{self.url_perfil}?pagina_resenas=2#resena-{self.resena.pk}')
        # Algo que no es un número se ignora
        ComentarioResena.objects.all().delete()
        respuesta = self.client.post(self.url, {'comentario': 'Hola',
                                                'pagina_resenas': '//malo.example'})
        self.assertEqual(respuesta['Location'], f'{self.url_perfil}#resena-{self.resena.pk}')

    def test_boton_comentar_solo_para_quien_puede(self):
        boton = '<summary class="boton-chico">Comentar</summary>'
        self.client.force_login(self.beto)
        self.assertContains(self.client.get(self.url_perfil), boton, count=1)
        self.client.post(self.url, {'comentario': 'Hola'})
        respuesta = self.client.get(self.url_perfil)
        self.assertNotContains(respuesta, boton)
        self.assertContains(respuesta, 'Ya comentaste esta reseña.')

        for usuario in (self.ana, self.carla, self.luis.usuario):  # autora, sin cita, especialista
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                self.assertNotContains(self.client.get(self.url_perfil), boton)

    def test_sin_sesion_invita_a_iniciar_sesion_y_regresar(self):
        respuesta = self.client.get(self.url_perfil)
        self.assertNotContains(respuesta, 'Comentar</summary>')
        self.assertContains(respuesta, f"{reverse('entrar')}?next=%2Fespecialistas%2F{self.luis.pk}%2F")


# ===== Especialista: "Mis reseñas" y vista previa =====

class MisResenasEspecialistaTests(ResenasBase):

    def test_mi_perfil_muestra_promedio_y_lista_solo_lectura(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=5, comentario='Excelente')
        crear_resena(self.carla, self.luis, estrellas=1, texto='Texto spam', motivo=SPAM)
        self.client.force_login(self.luis.usuario)
        respuesta = self.client.get(reverse('mi_perfil'))
        self.assertContains(respuesta, 'Mis reseñas')
        self.assertContains(respuesta, '<strong>5.0</strong>')
        self.assertContains(respuesta, '(1 reseña)')
        self.assertContains(respuesta, 'Excelente')
        self.assertContains(respuesta, 'Ana L.')
        # La oculta: igual que en público, solo el motivo
        self.assertContains(respuesta, 'Reseña ocultada por moderación: spam o reseña falsa')
        self.assertNotContains(respuesta, 'Texto spam')
        self.assertNotContains(respuesta, 'Comentar</summary>')
        self.assertNotContains(respuesta, 'Inicia sesión')

    def test_el_especialista_no_ve_el_nombre_de_una_resena_sin_nombre(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=5, anonima=True)
        self.client.force_login(self.luis.usuario)
        for url in (reverse('mi_perfil'), reverse('vista_previa_perfil'), self.url_perfil):
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertContains(respuesta, 'Paciente de Physio')
                self.assertNotContains(respuesta, 'Ana L.')

    def test_el_especialista_no_puede_ocultar_editar_ni_borrar(self):
        """No tiene acceso al panel ni rutas para cambiar reseñas (RF-13)."""
        resena = Resena.objects.create(cita=self.cita_ana, calificacion=1, comentario='Mala')
        self.client.force_login(self.luis.usuario)
        urls_admin = [
            reverse('admin:usuarios_resena_changelist'),
            reverse('admin:usuarios_resena_change', args=[resena.pk]),
            reverse('admin:usuarios_resena_delete', args=[resena.pk]),
        ]
        for url in urls_admin:
            with self.subTest(url=url):
                # Sin is_staff el admin manda a su pantalla de entrar (no deja hacer nada)
                self.assertEqual(self.client.get(url).status_code, 302)
                self.client.post(url, {'visible': '', 'motivo_oculta': 'spam_falsa',
                                       'comentario': 'Cambiada', 'post': 'yes',
                                       'action': 'ocultar_spam_falsa',
                                       ACTION_CHECKBOX_NAME: [resena.pk]})
        # Tampoco con las rutas de la app (calificar es solo del paciente; comentar no cambia la reseña)
        self.assertEqual(self.client.post(reverse('calificar_cita', args=[self.cita_ana.pk]),
                                          {'calificacion': '5'}).status_code, 403)
        self.client.post(reverse('comentar_resena', args=[resena.pk]), {'comentario': 'Falso'})
        resena.refresh_from_db()
        self.assertTrue(resena.visible)
        self.assertEqual((resena.calificacion, resena.comentario), (1, 'Mala'))
        self.assertFalse(ComentarioResena.objects.exists())
        # Mi perfil no tiene ningún formulario que apunte a reseñas
        html = self.client.get(reverse('mi_perfil')).content.decode()
        self.assertNotIn('/resenas/', html)
        self.assertNotIn('name="motivo_oculta"', html)

    def test_mi_perfil_sin_resenas(self):
        self.client.force_login(self.luis.usuario)
        self.assertContains(self.client.get(reverse('mi_perfil')), 'Aún no hay reseñas.')

    def test_solo_ve_sus_propias_resenas(self):
        crear_resena(self.carla, self.marta, texto='Reseña de Marta')
        self.client.force_login(self.luis.usuario)
        self.assertNotContains(self.client.get(reverse('mi_perfil')), 'Reseña de Marta')

    def test_vista_previa_muestra_las_resenas(self):
        Resena.objects.create(cita=self.cita_ana, calificacion=4, comentario='Buena')
        self.client.force_login(self.luis.usuario)
        respuesta = self.client.get(reverse('vista_previa_perfil'))
        self.assertContains(respuesta, 'Buena')
        self.assertNotContains(respuesta, 'Comentar</summary>')


# ===== datos_ejemplo =====

class DatosEjemploResenasTests(TestCase):

    @override_settings(DEBUG=True)
    def test_resenas_respaldadas_variadas_y_sin_duplicar(self):
        for _ in range(2):  # correrlo dos veces no duplica
            call_command('datos_ejemplo', stdout=StringIO())
        self.assertEqual(Resena.objects.count(), 13)
        ocultas = Resena.objects.filter(visible=False)
        self.assertEqual(sorted(ocultas.values_list('motivo_oculta', flat=True)),
                         [OFENSIVO, SPAM])
        self.assertEqual(Resena.objects.filter(anonima=True).count(), 1)
        self.assertEqual(ComentarioResena.objects.count(), 4)
        self.assertEqual(list(ComentarioResena.objects.filter(visible=False)
                              .values_list('motivo_oculta', flat=True)),
                         [MotivoOcultar.DATOS_PERSONALES])
        self.assertGreaterEqual(len({r.cita.especialista_id for r in Resena.objects.all()}), 5)
        self.assertGreaterEqual(len(set(Resena.objects.values_list('calificacion', flat=True))), 3)
        for resena in Resena.objects.select_related('cita__especialista__perfil_especialista'):
            with self.subTest(resena=resena.pk):
                self.assertEqual(resena.cita.estado, Cita.Estado.COMPLETADA)
                self.assertLess(resena.cita.fecha_hora, timezone.now())
                self.assertEqual(resena.cita.especialista.perfil_especialista.estado_verificacion,
                                 PerfilEspecialista.Verificacion.VERIFICADO)
        # Quien comenta tuvo una cita completada con ese especialista y no es el autor
        for comentario in ComentarioResena.objects.select_related('resena__cita'):
            with self.subTest(comentario=comentario.pk):
                self.assertNotEqual(comentario.paciente_id, comentario.resena.cita.paciente_id)
                self.assertTrue(Cita.objects.filter(
                    paciente=comentario.paciente, estado=Cita.Estado.COMPLETADA,
                    especialista=comentario.resena.cita.especialista).exists())
        # La cita completada de ejemplo_ana queda sin calificar (para probar "Calificar")
        self.assertFalse(Resena.objects.filter(cita__paciente__username='ejemplo_ana').exists())


# ===== Administrador: solo ocultar o mostrar (RF-13) =====

class AdminResenasTests(ResenasBase):

    def setUp(self):
        super().setUp()
        self.admin = Usuario.objects.create_superuser(
            'jefa', 'jefa@correo-privado.example', CONTRASENA, rol=Usuario.Rol.ADMIN)
        self.client.force_login(self.admin)
        self.resena = Resena.objects.create(cita=self.cita_ana, calificacion=5,
                                            comentario='Texto original')
        self.comentario = ComentarioResena.objects.create(
            resena=self.resena, paciente=self.beto, comentario='Comentario original')

    def test_no_se_crean_ni_se_borran_desde_el_admin(self):
        for modelo in ('resena', 'comentarioresena'):
            with self.subTest(modelo=modelo):
                self.assertEqual(self.client.get(reverse(f'admin:usuarios_{modelo}_add')).status_code,
                                 403)
        url_borrar = reverse('admin:usuarios_resena_delete', args=[self.resena.pk])
        self.assertEqual(self.client.post(url_borrar, {'post': 'yes'}).status_code, 403)
        self.assertTrue(Resena.objects.exists())

    def test_ocultar_con_motivo_guarda_quien_cuando_y_queda_en_el_historial(self):
        url = reverse('admin:usuarios_resena_change', args=[self.resena.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        # "visible" desmarcado (no se envía); el texto y las estrellas se ignoran
        respuesta = self.client.post(url, {'motivo_oculta': 'ofensivo', 'comentario': 'Cambiado',
                                           'calificacion': '1', '_save': 'Guardar'})
        self.assertEqual(respuesta.status_code, 302)
        self.resena.refresh_from_db()
        self.assertFalse(self.resena.visible)
        self.assertEqual(self.resena.motivo_oculta, OFENSIVO)
        self.assertEqual(self.resena.oculta_por, self.admin)
        self.assertIsNotNone(self.resena.oculta_en)
        self.assertEqual((self.resena.comentario, self.resena.calificacion), ('Texto original', 5))
        self.assertTrue(LogEntry.objects.filter(
            object_id=str(self.resena.pk), user=self.admin,
            change_message='Reseña: oculto por moderación. Motivo: Lenguaje ofensivo.').exists())

    def test_sin_motivo_no_se_puede_ocultar(self):
        url = reverse('admin:usuarios_resena_change', args=[self.resena.pk])
        respuesta = self.client.post(url, {'motivo_oculta': '', '_save': 'Guardar'})
        self.assertEqual(respuesta.status_code, 200)  # vuelve con el error
        self.assertContains(respuesta, 'Elige el motivo para ocultarlo.')
        self.resena.refresh_from_db()
        self.assertTrue(self.resena.visible)
        # Un motivo fuera de la lista tampoco
        self.client.post(url, {'motivo_oculta': 'no_me_gusta', '_save': 'Guardar'})
        self.resena.refresh_from_db()
        self.assertTrue(self.resena.visible)
        self.assertFalse(self.resena.ocultar('no_me_gusta', self.admin))
        # Y la base de datos tampoco lo deja
        with self.assertRaises(IntegrityError), transaction.atomic():
            Resena.objects.filter(pk=self.resena.pk).update(visible=False)

    def test_mostrar_otra_vez_borra_el_motivo(self):
        self.resena.ocultar(SPAM, self.admin)
        url = reverse('admin:usuarios_resena_change', args=[self.resena.pk])
        self.client.post(url, {'visible': 'on', 'motivo_oculta': 'spam_falsa', '_save': 'Guardar'})
        self.resena.refresh_from_db()
        self.assertTrue(self.resena.visible)
        self.assertEqual((self.resena.motivo_oculta, self.resena.oculta_por, self.resena.oculta_en),
                         ('', None, None))

    def test_el_admin_ve_al_autor_de_una_resena_sin_nombre(self):
        Resena.objects.filter(pk=self.resena.pk).update(anonima=True)
        respuesta = self.client.get(reverse('admin:usuarios_resena_change',
                                            args=[self.resena.pk]))
        self.assertContains(respuesta, 'ana')  # el usuario de la autora
        self.assertContains(respuesta, 'Texto original')

    def test_comentario_solo_cambia_visible_y_motivo(self):
        url = reverse('admin:usuarios_comentarioresena_change', args=[self.comentario.pk])
        self.client.post(url, {'motivo_oculta': 'datos_personales', 'comentario': 'Cambiado',
                               '_save': 'Guardar'})
        self.comentario.refresh_from_db()
        self.assertFalse(self.comentario.visible)
        self.assertEqual(self.comentario.motivo_oculta, MotivoOcultar.DATOS_PERSONALES)
        self.assertEqual(self.comentario.oculta_por, self.admin)
        self.assertEqual(self.comentario.comentario, 'Comentario original')

    def test_acciones_ocultar_por_motivo_y_mostrar_anotan_el_historial(self):
        url = reverse('admin:usuarios_resena_changelist')
        self.client.post(url, {'action': 'ocultar_spam_falsa',
                               ACTION_CHECKBOX_NAME: [self.resena.pk]})
        self.resena.refresh_from_db()
        self.assertFalse(self.resena.visible)
        self.assertEqual((self.resena.motivo_oculta, self.resena.oculta_por), (SPAM, self.admin))
        self.assertTrue(LogEntry.objects.filter(
            change_message='Reseña: oculto por moderación. Motivo: Spam o reseña falsa.').exists())
        # El perfil público se revisa como visitante: al administrador la app lo manda al panel
        respuesta = Client().get(self.url_perfil)
        self.assertContains(respuesta, 'Reseña ocultada por moderación: spam o reseña falsa')
        self.assertNotContains(respuesta, 'Texto original')

        self.client.post(url, {'action': 'mostrar', ACTION_CHECKBOX_NAME: [self.resena.pk]})
        self.resena.refresh_from_db()
        self.assertTrue(self.resena.visible)
        self.assertEqual(self.resena.motivo_oculta, '')
        self.assertTrue(LogEntry.objects.filter(
            change_message='Reseña: se muestra otra vez.').exists())

    def test_no_hay_accion_de_ocultar_sin_motivo(self):
        acciones = self.client.get(reverse('admin:usuarios_resena_changelist')).content.decode()
        for motivo in MotivoOcultar:
            self.assertIn(f'value="ocultar_{motivo.value}"', acciones)
        self.assertNotIn('value="ocultar"', acciones)

    def test_eliminar_la_cuenta_del_paciente_borra_sus_resenas_y_comentarios(self):
        url = reverse('admin:usuarios_usuario_delete', args=[self.ana.pk])
        self.assertEqual(self.client.get(url).status_code, 200)  # sin aviso de permisos
        self.client.post(url, {'post': 'yes'})
        self.assertFalse(Usuario.objects.filter(pk=self.ana.pk).exists())
        self.assertFalse(Resena.objects.exists())
        self.assertFalse(ComentarioResena.objects.exists())
        # Al borrar la cuenta de Beto también se va su comentario
        resena = Resena.objects.create(cita=self.cita_beto, calificacion=4)
        ComentarioResena.objects.create(resena=resena, paciente=self.carla, comentario='x')
        self.carla.delete()
        self.assertFalse(ComentarioResena.objects.exists())
