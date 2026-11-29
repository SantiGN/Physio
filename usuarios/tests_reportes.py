"""Pruebas de "Reportar usuario" (RF-18).

Correr solo estas: python manage.py test usuarios.tests_reportes --noinput
"""
import re
from datetime import timedelta

from django.core import mail
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from . import legal, reportes
from .models import Conversacion, Incidencia, Mensaje, PerfilEspecialista, Usuario
from .tests_admin import codigo_negado

CONTRASENA = 'Fisio-2026-segura'
VERIFICADO = PerfilEspecialista.Verificacion.VERIFICADO
ACOSO = Incidencia.MotivoReporte.ACOSO
REPORTE = Incidencia.Tipo.REPORTE_USUARIO


def crear_usuario(usuario, nombre, apellido, rol=Usuario.Rol.PACIENTE, **extra):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=rol, **extra)


def crear_especialista(usuario, nombre, apellido, estado=VERIFICADO):
    doctor = crear_usuario(usuario, nombre, apellido, Usuario.Rol.DOCTOR)
    return PerfilEspecialista.objects.create(
        usuario=doctor, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
        municipio='Zapopan', estado='Jalisco', direccion='Calle 1',
        estado_verificacion=estado)


def datos(motivo=ACOSO, descripcion='Me escribió insultos.'):
    return {'motivo': motivo, 'descripcion': descripcion}


class ReportesBase(TestCase):
    """Ana (paciente) conversa con Luis (especialista). Beto es otro paciente,
    Marta otra especialista; además hay Soporte y una administradora."""

    def setUp(self):
        self.luis = crear_especialista('luis_fisio', 'Luis', 'Pérez')
        self.marta = crear_especialista('marta_fisio', 'Marta', 'Ruiz')
        self.ana = crear_usuario('ana', 'Ana', 'López')
        self.beto = crear_usuario('beto', 'Beto', 'Sánchez')
        self.soporte = crear_usuario('soporte1', 'Sofi', 'Soporte', Usuario.Rol.SOPORTE)
        self.admin = crear_usuario('jefa', 'Jefa', 'Admin', Usuario.Rol.ADMIN,
                                   is_staff=True, is_superuser=True)
        self.conversacion = Conversacion.objects.create(
            paciente=self.ana, especialista=self.luis.usuario)
        self.mensaje = Mensaje.objects.create(
            conversacion=self.conversacion, remitente=self.luis.usuario,
            texto='Texto privado del chat')
        self.url_perfil = reverse('reportar_especialista', args=[self.luis.pk])
        self.url_chat = reverse('reportar_chat', args=[self.conversacion.pk])

    def reportar(self, usuario, url=None, **cambios):
        self.client.force_login(usuario)
        return self.client.post(url or self.url_perfil, datos(**cambios))


# ===== Dónde se reporta =====

class DondeSeReportaTests(ReportesBase):

    def test_rutas(self):
        self.assertEqual(self.url_perfil, f'/reportar/especialista/{self.luis.pk}/')
        self.assertEqual(self.url_chat, f'/reportar/chat/{self.conversacion.pk}/')

    def test_menu_de_tres_puntos_en_el_perfil(self):
        perfil = reverse('perfil_especialista', args=[self.luis.pk])
        for usuario in (None, self.ana, self.marta.usuario):
            with self.subTest(usuario=getattr(usuario, 'username', 'visitante')):
                self.client.logout()
                if usuario:
                    self.client.force_login(usuario)
                respuesta = self.client.get(perfil)
                self.assertContains(respuesta, '<details class="menu-perfil">')
                self.assertContains(respuesta, 'Más opciones')
                self.assertContains(respuesta, f'href="{self.url_perfil}"')
                self.assertContains(respuesta, 'Reportar')
                # El resto del perfil sigue igual
                self.assertContains(respuesta, '¡Escríbeme!')

    def test_el_especialista_no_ve_reportar_en_su_propio_perfil(self):
        self.client.force_login(self.luis.usuario)
        perfil = self.client.get(reverse('perfil_especialista', args=[self.luis.pk]))
        self.assertNotContains(perfil, self.url_perfil)
        vista_previa = self.client.get(reverse('vista_previa_perfil'))
        self.assertNotContains(vista_previa, 'menu-perfil')

    def test_boton_en_la_conversacion_con_texto_para_lectores(self):
        for usuario in (self.ana, self.luis.usuario):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                html = self.client.get(
                    reverse('chat_conversacion', args=[self.conversacion.pk])).content.decode()
                boton = re.search(r'<a class="boton-icono boton-reportar"[^>]*>.*?</a>', html, re.S)
                self.assertIsNotNone(boton)
                self.assertIn(f'href="{self.url_chat}"', boton.group(0))
                self.assertIn('<span class="solo-lector">Reportar', boton.group(0))
                self.assertIn('<svg', boton.group(0))  # ícono SVG, no un carácter suelto

    def test_sin_sesion_pide_entrar_y_regresa(self):
        for url in (self.url_perfil, self.url_chat):
            with self.subTest(url=url):
                self.client.logout()
                self.assertRedirects(self.client.get(url), f"{reverse('entrar')}?next={url}",
                                     fetch_redirect_response=False)
                self.assertRedirects(self.client.post(url, datos()),
                                     f"{reverse('entrar')}?next={url}",
                                     fetch_redirect_response=False)
        self.assertFalse(Incidencia.objects.exists())
        # Al entrar regresa al formulario
        respuesta = self.client.post(f"{reverse('entrar')}?next={self.url_perfil}",
                                     {'username': 'beto', 'password': CONTRASENA,
                                      'next': self.url_perfil})
        self.assertRedirects(respuesta, self.url_perfil, fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url_perfil), 'Reportar a Luis Pérez')

    def test_formulario_con_motivos_contador_y_csrf(self):
        self.client.force_login(self.beto)
        respuesta = self.client.get(self.url_perfil)
        for valor, texto in Incidencia.MotivoReporte.choices:
            self.assertContains(respuesta, f'value="{valor}"')
            self.assertContains(respuesta, texto)
        self.assertContains(respuesta, 'id="contador-descripcion"')
        self.assertContains(respuesta, '/ 500')
        self.assertContains(respuesta, 'maxlength="500"')
        self.assertContains(respuesta, 'name="csrfmiddlewaretoken"')
        self.assertContains(respuesta, 'no recibirá ningún aviso')

    def test_enviar_necesita_token_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.beto)
        self.assertEqual(cliente.post(self.url_perfil, datos()).status_code, 403)
        self.assertFalse(Incidencia.objects.exists())


# ===== Quién puede reportar a quién =====

class QuienReportaTests(ReportesBase):

    def test_nadie_puede_reportarse_a_si_mismo(self):
        self.client.force_login(self.luis.usuario)
        respuesta = self.client.get(self.url_perfil)
        self.assertRedirects(respuesta, reverse('perfil_especialista', args=[self.luis.pk]),
                             fetch_redirect_response=False)
        respuesta = self.client.post(self.url_perfil, datos())
        self.assertEqual(respuesta.status_code, 409)
        self.assertContains(respuesta, reportes.AVISO_A_SI_MISMO, status_code=409)
        with self.assertRaises(reportes.NoSePuedeReportar):
            reportes.reportar(self.ana, self.ana, ACOSO, 'x')
        self.assertFalse(Incidencia.objects.exists())

    def test_desde_un_chat_solo_los_participantes(self):
        for usuario in (self.beto, self.marta.usuario, self.soporte, self.admin):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.url_chat).status_code, codigo_negado(usuario, 404))
                self.assertEqual(self.client.post(self.url_chat, datos()).status_code, codigo_negado(usuario, 404))
        self.assertFalse(Incidencia.objects.exists())

    def test_perfil_no_publico_o_inexistente_da_404(self):
        pendiente = crear_especialista('pepe', 'Pepe', 'Gil',
                                       estado=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(self.beto)
        for url in (reverse('reportar_especialista', args=[pendiente.pk]),
                    reverse('reportar_especialista', args=[99999]),
                    reverse('reportar_chat', args=[99999])):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)


# ===== Formulario =====

class FormularioTests(ReportesBase):

    def test_motivo_invalido_o_vacio(self):
        for motivo in ('', 'insultos', 'reporte_usuario', '<script>'):
            with self.subTest(motivo=motivo):
                respuesta = self.reportar(self.beto, motivo=motivo)
                self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Incidencia.objects.exists())

    def test_descripcion_obligatoria_y_maximo_500(self):
        for texto in ('', '    ', 'a' * 501):
            with self.subTest(largo=len(texto)):
                self.assertEqual(self.reportar(self.beto, descripcion=texto).status_code, 400)
        self.assertFalse(Incidencia.objects.exists())
        self.assertEqual(self.reportar(self.beto, descripcion='a' * 500).status_code, 302)

    def test_no_se_puede_elegir_a_quien_se_reporta_desde_el_formulario(self):
        self.client.force_login(self.beto)
        self.client.post(self.url_perfil, {**datos(), 'usuario_reportado': self.ana.pk,
                                           'tipo': 'fallo', 'estado': 'resuelta',
                                           'conversacion': self.conversacion.pk})
        incidencia = Incidencia.objects.get()
        self.assertEqual(incidencia.usuario_reportado, self.luis.usuario)
        self.assertEqual(incidencia.tipo, REPORTE)
        self.assertEqual(incidencia.estado, Incidencia.Estado.ABIERTA)
        self.assertIsNone(incidencia.conversacion)


# ===== La incidencia que se guarda =====

class IncidenciaGuardadaTests(ReportesBase):

    def test_desde_el_perfil(self):
        respuesta = self.reportar(self.beto, motivo=Incidencia.MotivoReporte.PERFIL_FALSO,
                                  descripcion='  Dice tener una cédula que no existe.  ')
        incidencia = Incidencia.objects.get()
        self.assertEqual(incidencia.tipo, REPORTE)
        self.assertEqual(incidencia.usuario_reportado, self.luis.usuario)
        self.assertEqual(incidencia.reportante, self.beto)
        self.assertEqual(incidencia.correo_contacto, self.beto.email)
        self.assertEqual(incidencia.motivo_reporte, Incidencia.MotivoReporte.PERFIL_FALSO)
        self.assertEqual(incidencia.descripcion, 'Dice tener una cédula que no existe.')
        self.assertEqual(incidencia.origen_reporte, Incidencia.OrigenReporte.PERFIL)
        self.assertIsNone(incidencia.conversacion)
        self.assertEqual(incidencia.estado, Incidencia.Estado.ABIERTA)
        self.assertRegex(incidencia.folio, r'^INC-\d{4}-\d{6}$')
        # Lleva a la confirmación propia de los reportes, que muestra el folio
        self.assertRedirects(respuesta, reverse('reporte_enviado'),
                             fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse('reporte_enviado')), incidencia.folio)

    def test_desde_el_chat_guarda_la_conversacion_y_reporta_al_otro(self):
        self.reportar(self.ana, self.url_chat)
        self.reportar(self.luis.usuario, self.url_chat)  # el especialista reporta a Ana
        de_ana = Incidencia.objects.get(reportante=self.ana)
        de_luis = Incidencia.objects.get(reportante=self.luis.usuario)
        self.assertEqual(de_ana.usuario_reportado, self.luis.usuario)
        self.assertEqual(de_luis.usuario_reportado, self.ana)
        for incidencia in (de_ana, de_luis):
            self.assertEqual(incidencia.conversacion, self.conversacion)
            self.assertEqual(incidencia.origen_reporte, Incidencia.OrigenReporte.CHAT)
            self.assertEqual(incidencia.tipo, REPORTE)

    def test_queda_en_mis_reportes_de_quien_reporta(self):
        self.reportar(self.beto)
        folio = Incidencia.objects.get().folio
        self.assertContains(self.client.get(reverse('mis_reportes')), folio)


# ===== Confirmación "Recibimos tu reporte" =====

class ConfirmacionTests(ReportesBase):

    def confirmacion(self, usuario, url):
        respuesta = self.reportar(usuario, url)
        self.assertRedirects(respuesta, reverse('reporte_enviado'),
                             fetch_redirect_response=False)
        return self.client.get(reverse('reporte_enviado'))

    def regresar(self, respuesta):
        return re.search(r'class="boton-regresar" href="([^"]*)"',
                         respuesta.content.decode()).group(1)

    def test_ruta(self):
        self.assertEqual(reverse('reporte_enviado'), '/reportar/enviado/')

    def test_textos_y_folio(self):
        respuesta = self.confirmacion(self.beto, self.url_perfil)
        folio = Incidencia.objects.get().folio
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'reportes/enviado.html')
        self.assertTemplateUsed(respuesta, 'base.html')
        self.assertContains(respuesta, '<h1 class="enviada-titulo">Recibimos tu reporte</h1>',
                            html=True)
        self.assertContains(respuesta, 'Folio')
        self.assertContains(respuesta, folio)
        self.assertContains(respuesta, 'Lo revisaremos')
        self.assertContains(respuesta, 'La otra persona no sabrá que la reportaste.')
        self.assertContains(respuesta, f'href="{reverse("mis_reportes")}"')

    def test_regresar_vuelve_al_perfil(self):
        respuesta = self.confirmacion(self.beto, self.url_perfil)
        perfil = reverse('perfil_especialista', args=[self.luis.pk])
        self.assertEqual(self.regresar(respuesta), perfil)
        self.assertContains(respuesta, f'href="{perfil}">Regresar al perfil</a>')

    def test_regresar_vuelve_al_chat(self):
        respuesta = self.confirmacion(self.ana, self.url_chat)
        chat_url = reverse('chat_conversacion', args=[self.conversacion.pk])
        self.assertEqual(self.regresar(respuesta), chat_url)
        self.assertContains(respuesta, f'href="{chat_url}">Regresar al chat</a>')

    def test_se_ve_una_sola_vez(self):
        self.confirmacion(self.beto, self.url_perfil)
        self.assertRedirects(self.client.get(reverse('reporte_enviado')), reverse('inicio'),
                             fetch_redirect_response=False)

    def test_sin_reporte_o_sin_sesion(self):
        self.client.force_login(self.beto)
        self.assertRedirects(self.client.get(reverse('reporte_enviado')), reverse('inicio'),
                             fetch_redirect_response=False)
        self.client.logout()
        url = reverse('reporte_enviado')
        self.assertRedirects(self.client.get(url), f"{reverse('entrar')}?next={url}",
                             fetch_redirect_response=False)

    def test_otra_persona_no_ve_el_folio_ajeno(self):
        self.confirmacion(self.beto, self.url_perfil)
        folio = Incidencia.objects.get().folio
        otro = Client()
        otro.force_login(self.ana)
        respuesta = otro.get(reverse('reporte_enviado'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertNotIn(folio, respuesta.content.decode())

    def test_regresar_usa_una_lista_cerrada(self):
        """Lo que haya en la sesión solo puede llevar al chat propio, a un perfil
        público o al inicio. Nunca a una dirección escrita por alguien."""
        ajena = Conversacion.objects.create(paciente=self.beto, especialista=self.marta.usuario)
        pendiente = crear_especialista('pepe', 'Pepe', 'Gil',
                                       estado=PerfilEspecialista.Verificacion.PENDIENTE)
        casos = [
            ({'origen': 'chat', 'pk': ajena.pk}, reverse('inicio')),       # chat ajeno
            ({'origen': 'perfil', 'pk': pendiente.pk}, reverse('inicio')),  # perfil no público
            ({'origen': 'https://malo.example', 'pk': 1}, reverse('inicio')),
            ({'origen': 'chat', 'pk': '//malo.example'}, reverse('inicio')),
            ({'origen': 'perfil', 'pk': None}, reverse('inicio')),
            ({'origen': 'chat', 'pk': self.conversacion.pk},
             reverse('chat_conversacion', args=[self.conversacion.pk])),
            ({'origen': 'perfil', 'pk': self.luis.pk},
             reverse('perfil_especialista', args=[self.luis.pk])),
        ]
        self.client.force_login(self.ana)
        for datos_sesion, esperado in casos:
            with self.subTest(datos=datos_sesion):
                sesion = self.client.session
                sesion['reporte_enviado'] = {'folio': 'INC-2026-000001', **datos_sesion}
                sesion.save()
                respuesta = self.client.get(reverse('reporte_enviado'))
                self.assertEqual(self.regresar(respuesta), esperado)
                self.assertNotContains(respuesta, 'malo.example')

    def test_el_formulario_tambien_regresa_al_origen(self):
        self.client.force_login(self.ana)
        chat_url = reverse('chat_conversacion', args=[self.conversacion.pk])
        self.assertContains(self.client.get(self.url_chat),
                            f'class="boton-regresar" href="{chat_url}"')


# ===== Límites =====

class LimitesTests(ReportesBase):

    def crear_reportes(self, cuantos, hace=timedelta(0), estado=Incidencia.Estado.RESUELTA):
        """Reportes de Beto contra distintas personas (resueltos: no chocan con el de pareja)."""
        for i in range(cuantos):
            otro = crear_usuario(f'otro{i}_{hace.days}', 'Otro', str(i))
            incidencia = Incidencia.objects.create(
                tipo=REPORTE, reportante=self.beto, usuario_reportado=otro,
                correo_contacto=self.beto.email, descripcion='x', motivo_reporte=ACOSO,
                estado=estado)
            if hace:
                Incidencia.objects.filter(pk=incidencia.pk).update(
                    fecha_creacion=timezone.now() - hace)

    def test_maximo_5_reportes_al_dia(self):
        self.crear_reportes(reportes.MAX_REPORTES_POR_DIA)
        respuesta = self.reportar(self.beto)
        self.assertEqual(respuesta.status_code, 429)
        self.assertContains(respuesta, 'reportes hoy', status_code=429)
        self.assertFalse(Incidencia.objects.filter(usuario_reportado=self.luis.usuario).exists())
        # Al abrir el formulario también avisa
        respuesta = self.client.get(self.url_perfil)
        self.assertEqual(respuesta.status_code, 302)

    def test_el_quinto_si_pasa_y_los_de_otro_dia_no_cuentan(self):
        self.crear_reportes(reportes.MAX_REPORTES_POR_DIA - 1)
        self.crear_reportes(3, hace=timedelta(days=2))
        self.assertEqual(self.reportar(self.beto).status_code, 302)

    def test_uno_abierto_por_pareja(self):
        self.assertEqual(self.reportar(self.beto).status_code, 302)
        primero = Incidencia.objects.get()
        respuesta = self.reportar(self.beto, motivo=Incidencia.MotivoReporte.SPAM)
        self.assertEqual(respuesta.status_code, 409)
        self.assertContains(respuesta, primero.folio, status_code=409)
        self.assertEqual(Incidencia.objects.count(), 1)
        # En atención o escalado sigue abierto
        for estado in (Incidencia.Estado.EN_ATENCION, Incidencia.Estado.ESCALADA):
            Incidencia.objects.filter(pk=primero.pk).update(estado=estado)
            self.assertEqual(self.reportar(self.beto).status_code, 409)
        # Otra persona sí puede reportar a Luis, y Beto puede reportar a otra persona
        self.assertEqual(self.reportar(self.ana).status_code, 302)
        self.assertEqual(self.reportar(
            self.beto, reverse('reportar_especialista', args=[self.marta.pk])).status_code, 302)
        # Resuelto el primero, Beto puede volver a reportar a Luis
        Incidencia.objects.filter(pk=primero.pk).update(estado=Incidencia.Estado.RESUELTA)
        self.assertEqual(self.reportar(self.beto).status_code, 302)

    def test_desde_el_chat_y_desde_el_perfil_cuentan_como_la_misma_pareja(self):
        self.reportar(self.ana, self.url_chat)
        self.assertEqual(self.reportar(self.ana).status_code, 409)


# ===== Panel de Soporte =====

class PanelSoporteTests(ReportesBase):

    def setUp(self):
        super().setUp()
        self.reportar(self.ana, self.url_chat, descripcion='Me insultó en el chat.')
        self.del_chat = Incidencia.objects.get()
        self.fallo = Incidencia.objects.create(
            tipo=Incidencia.Tipo.FALLO, correo_contacto='x@example.com',
            descripcion='La página falla.')
        self.client.force_login(self.soporte)

    def test_la_lista_distingue_los_reportes_de_usuario(self):
        html = self.client.get(reverse('panel_soporte')).content.decode()
        tarjeta = re.search(rf'<li class="soporte-tarjeta soporte-tarjeta-reporte">.*?'
                            rf'{self.del_chat.folio}.*?</li>', html, re.S).group(0)
        self.assertIn('Reporte de usuario', tarjeta)
        self.assertIn('Luis Pérez (luis_fisio, especialista)', tarjeta)
        self.assertIn('Acoso u ofensas', tarjeta)
        self.assertIn('Desde: chat', tarjeta)

    def test_filtro_por_tipo(self):
        respuesta = self.client.get(reverse('panel_soporte'), {'tipo': REPORTE})
        self.assertContains(respuesta, self.del_chat.folio)
        self.assertNotContains(respuesta, self.fallo.folio)
        self.assertContains(respuesta, '?tipo=reporte_usuario" aria-current="page"')
        # Se combina con el estado y un valor desconocido se ignora
        respuesta = self.client.get(reverse('panel_soporte'), {'tipo': REPORTE,
                                                              'estado': 'resuelta'})
        self.assertNotContains(respuesta, self.del_chat.folio)
        respuesta = self.client.get(reverse('panel_soporte'), {'tipo': 'inventado'})
        self.assertContains(respuesta, self.fallo.folio)

    def test_soporte_no_ve_el_chat(self):
        detalle = self.client.get(reverse('detalle_incidencia', args=[self.del_chat.pk]))
        self.assertContains(detalle, 'Viene de un chat.')
        self.assertContains(detalle, 'escala esta incidencia al administrador')
        self.assertContains(detalle, 'Me insultó en el chat.')  # lo que escribió quien reporta
        lista = self.client.get(reverse('panel_soporte'))
        for respuesta in (detalle, lista):
            self.assertNotContains(respuesta, 'Texto privado del chat')
            self.assertNotContains(respuesta, reverse('chat_conversacion',
                                                      args=[self.conversacion.pk]))
            self.assertNotContains(respuesta, 'usuarios/conversacion')
        # Y tampoco puede abrirlo directamente
        self.assertEqual(self.client.get(reverse('chat_conversacion',
                                                 args=[self.conversacion.pk])).status_code, 404)

    def test_soporte_lo_escala_y_el_administrador_ve_el_enlace_a_la_conversacion(self):
        self.client.post(reverse('escalar_incidencia', args=[self.del_chat.pk]),
                         {'escalar-nota': 'Hay que revisar el chat.'})
        self.del_chat.refresh_from_db()
        self.assertEqual(self.del_chat.estado, Incidencia.Estado.ESCALADA)

        self.client.force_login(self.admin)
        lista = self.client.get(reverse('admin:usuarios_incidencia_changelist'))
        self.assertContains(lista, self.del_chat.folio)  # por defecto, las escaladas
        detalle = self.client.get(reverse('admin:usuarios_incidencia_change',
                                          args=[self.del_chat.pk]))
        url_conversacion = reverse('admin:usuarios_conversacion_change',
                                   args=[self.conversacion.pk])
        self.assertContains(detalle, f'href="{url_conversacion}"')
        self.assertContains(detalle, 'Acoso u ofensas')
        # Consulta silenciosa: abrir la conversación no marca nada como leído
        self.assertContains(self.client.get(url_conversacion), 'Texto privado del chat')
        self.mensaje.refresh_from_db()
        self.assertFalse(self.mensaje.leido)

    def test_el_reporte_del_perfil_no_tiene_conversacion_en_el_admin(self):
        self.client.force_login(self.beto)
        self.client.post(self.url_perfil, datos())
        incidencia = Incidencia.objects.get(reportante=self.beto)
        self.client.force_login(self.admin)
        detalle = self.client.get(reverse('admin:usuarios_incidencia_change',
                                          args=[incidencia.pk]))
        self.assertContains(detalle, 'No viene de un chat.')


# ===== La persona reportada no ve nada =====

class ReportadoNoVeNadaTests(ReportesBase):

    def setUp(self):
        super().setUp()
        self.reportar(self.ana, self.url_chat)
        self.incidencia = Incidencia.objects.get()

    def test_no_recibe_aviso(self):
        self.assertEqual(mail.outbox, [])

    def test_no_aparece_en_sus_reportes_ni_en_sus_pantallas(self):
        self.client.force_login(self.luis.usuario)
        paginas = [reverse('mis_reportes'), reverse('chat'), reverse('mi_perfil'),
                   reverse('chat_conversacion', args=[self.conversacion.pk]),
                   reverse('citas_especialista')]
        for url in paginas:
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.status_code, 200)
                self.assertNotContains(respuesta, self.incidencia.folio)
                self.assertNotContains(respuesta, 'Me escribió insultos.')
                self.assertNotContains(respuesta, 'te reportó')

    def test_no_puede_abrir_la_incidencia_ni_el_panel(self):
        self.client.force_login(self.luis.usuario)
        self.assertEqual(self.client.get(reverse('panel_soporte')).status_code, 403)
        self.assertEqual(self.client.get(
            reverse('detalle_incidencia', args=[self.incidencia.pk])).status_code, 403)
        self.assertEqual(self.client.get(
            reverse('seguimiento_reporte')).status_code, 200)  # solo con folio + correo de Ana
        respuesta = self.client.post(reverse('seguimiento_reporte'), {
            'folio': self.incidencia.folio, 'correo': self.luis.usuario.email})
        self.assertEqual(respuesta.status_code, 404)


# ===== Textos legales =====

class TextosLegalesReportesTests(TestCase):
    terminos = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_TERMINOS)
    privacidad = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_PRIVACIDAD)

    def test_reportar_a_un_usuario_ya_no_es_todavia_no_disponible(self):
        inicio = self.terminos.index('Reportar a un usuario:')
        self.assertNotIn('todavía no está disponible', self.terminos[inicio:inicio + 300])
        self.assertNotIn('reportar directamente a un usuario', self.terminos)

    def test_dice_las_reglas_reales(self):
        self.assertIn(f'como máximo {reportes.MAX_REPORTES_POR_DIA} reportes al día',
                      self.terminos)
        self.assertIn('Nadie puede reportarse a sí mismo', self.terminos)
        self.assertIn('no recibe ningún aviso', self.terminos)
        self.assertIn('el personal de Soporte no ve los mensajes', self.terminos)
        self.assertIn('De los reportes a un usuario', self.privacidad)
        self.assertIn('La persona reportada no ve los reportes en su contra', self.privacidad)
