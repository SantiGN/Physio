"""Pruebas del Administrador (todo en el panel interno, con el recuadro "Pendientes"), del admin de django-axes, de la versión
de los CSS y JS y de los cambios del menú (Chat (N), Marketing).

Correr solo estas: python manage.py test usuarios.tests_admin --noinput
"""
import re
from html import unescape
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import admin
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.test import TestCase, override_settings
from django.urls import NoReverseMatch, reverse
from django.utils.html import escape
from django.utils import timezone

from axes.models import AccessAttempt, AccessFailureLog, AccessLog

from . import pendientes
from .models import (
    Cita, CodigoDescuento, Conversacion, Incidencia, Mensaje, MotivoOcultar,
    PerfilEspecialista, Resena, SolicitudVerificacion, Usuario,
)

CONTRASENA = 'Fisio-2026-segura'
VERIFICADO = PerfilEspecialista.Verificacion.VERIFICADO


def codigo_negado(usuario, codigo):
    """Código que recibe `usuario` al abrir una página de la app que no le toca.

    Lo usan también las pruebas de otros archivos (chat, soporte, promociones...).
    El administrador (es_administrador) no recibe 403 ni 404: la app lo manda a la
    portada del panel interno (302). A dónde lo manda lo revisa RedireccionAlPanelTests.
    """
    return 302 if usuario.es_administrador else codigo


def crear_usuario(usuario, rol=Usuario.Rol.PACIENTE, **extra):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=usuario.capitalize(), last_name='Prueba', rol=rol, **extra)


def crear_especialista(usuario, estado=VERIFICADO):
    doctor = crear_usuario(usuario, Usuario.Rol.DOCTOR)
    PerfilEspecialista.objects.create(
        usuario=doctor, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
        municipio='Zapopan', estado='Jalisco', direccion='Calle 1',
        estado_verificacion=estado)
    return doctor


class AdminBase(TestCase):
    """Una administradora "de verdad" (rol admin + staff + superusuaria), una cuenta
    hecha con createsuperuser (rol paciente por defecto) y una cuenta de cada rol."""

    def setUp(self):
        self.admin = crear_usuario('jefa', Usuario.Rol.ADMIN, is_staff=True, is_superuser=True)
        # createsuperuser no pregunta el rol: queda "paciente"
        self.superusuario = Usuario.objects.create_superuser(
            'root', 'root@correo-privado.example', CONTRASENA)
        self.paciente = crear_usuario('ana')
        self.doctor = crear_especialista('luis')
        self.soporte = crear_usuario('sop', Usuario.Rol.SOPORTE)
        self.marketing = crear_usuario('mkt', Usuario.Rol.MARKETING)
        self.panel = reverse('admin:index')


# ===== 1. El administrador trabaja solo en el panel interno =====

class QuienEsAdministradorTests(AdminBase):

    def test_es_administrador(self):
        self.assertTrue(self.admin.es_administrador)
        self.assertTrue(self.superusuario.es_administrador)
        self.assertEqual(self.superusuario.rol, Usuario.Rol.PACIENTE)
        for cuenta in (self.paciente, self.doctor, self.soporte, self.marketing):
            with self.subTest(rol=cuenta.rol):
                self.assertFalse(cuenta.es_administrador)

    def test_staff_con_otro_rol_sigue_con_su_pantalla(self):
        """Un especialista, Soporte o Marketing con is_staff no es "el administrador"."""
        for rol in (Usuario.Rol.DOCTOR, Usuario.Rol.SOPORTE, Usuario.Rol.MARKETING):
            with self.subTest(rol=rol):
                self.assertFalse(crear_usuario(f'staff_{rol}', rol, is_staff=True).es_administrador)

    def test_rol_admin_sin_staff_no_es_administrador(self):
        self.assertFalse(crear_usuario('sin_staff', Usuario.Rol.ADMIN).es_administrador)

    def test_ya_no_existe_admin_inicio(self):
        with self.assertRaises(NoReverseMatch):
            reverse('admin_inicio')
        self.client.force_login(self.paciente)
        self.assertEqual(self.client.get('/admin-inicio/').status_code, 404)


class EntrarComoAdministradorTests(AdminBase):

    def entrar(self, usuario, siguiente=None):
        url = reverse('entrar')
        if siguiente is not None:
            url += '?' + urlencode({'next': siguiente})
        return self.client.post(url, {'username': usuario, 'password': CONTRASENA})

    def test_al_entrar_va_a_la_portada_del_panel(self):
        for usuario in ('jefa', 'root'):
            with self.subTest(usuario=usuario):
                self.client.logout()
                self.assertRedirects(self.entrar(usuario), self.panel,
                                     fetch_redirect_response=False)

    def test_respeta_next_dentro_del_panel(self):
        destino = reverse('admin:usuarios_incidencia_changelist') + '?estado=escalada'
        self.assertRedirects(self.entrar('jefa', destino), destino, fetch_redirect_response=False)

    def test_ignora_next_fuera_del_panel(self):
        for malo in (reverse('mi_cuenta'), reverse('inicio'), '/chat/',
                     self.panel + '../mi-cuenta/', 'https://otro-sitio.example' + self.panel,
                     '//otro-sitio.example/', 'javascript:alert(1)'):
            with self.subTest(next=malo):
                self.client.logout()
                self.assertRedirects(self.entrar('jefa', malo), self.panel,
                                     fetch_redirect_response=False)

    def test_con_sesion_entrar_lo_manda_al_panel(self):
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.get(reverse('entrar')), self.panel,
                             fetch_redirect_response=False)

    def test_los_demas_roles_no_cambian(self):
        destinos = {'ana': reverse('inicio'), 'luis': reverse('mi_perfil'),
                    'sop': reverse('panel_soporte'), 'mkt': reverse('panel_marketing')}
        for usuario, destino in destinos.items():
            with self.subTest(usuario=usuario):
                self.client.logout()
                self.assertRedirects(self.entrar(usuario), destino, fetch_redirect_response=False)

    def test_los_demas_roles_siguen_usando_next_de_la_app(self):
        destino = reverse('mi_cuenta')
        self.assertRedirects(self.entrar('ana', destino), destino, fetch_redirect_response=False)


class RedireccionAlPanelTests(AdminBase):
    """Con sesión, cualquier página de la app manda al administrador al panel."""

    def test_paginas_de_la_app_redirigen_al_panel(self):
        perfil = PerfilEspecialista.objects.get(usuario=self.doctor)
        paginas = [reverse('inicio'), reverse('buscar_especialistas'), reverse('mi_cuenta'),
                   reverse('cambiar_contrasena'), reverse('eliminar_cuenta'), reverse('chat'),
                   reverse('ayuda'), reverse('terminos'), reverse('mis_citas'),
                   reverse('perfil_especialista', args=[perfil.pk]), reverse('panel_soporte')]
        for cuenta in (self.admin, self.superusuario):
            self.client.force_login(cuenta)
            for url in paginas:
                with self.subTest(usuario=cuenta.username, url=url):
                    self.assertRedirects(self.client.get(url), self.panel,
                                         fetch_redirect_response=False)

    def test_un_post_tampoco_pasa(self):
        """Tampoco puede guardar nada desde Mi cuenta de la app."""
        self.client.force_login(self.admin)
        respuesta = self.client.post(reverse('mi_cuenta'), {'email': 'nuevo@example.com'})
        self.assertRedirects(respuesta, self.panel, fetch_redirect_response=False)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.email, 'jefa@correo-privado.example')

    def test_el_panel_y_sus_enlaces_si_abren(self):
        self.client.force_login(self.admin)
        for nombre in ('admin:index', 'admin:password_change',
                       'admin:usuarios_incidencia_changelist'):
            with self.subTest(ruta=nombre):
                self.assertEqual(self.client.get(reverse(nombre)).status_code, 200)

    def test_cambia_su_contrasena_en_el_panel(self):
        self.client.force_login(self.admin)
        nueva = 'Otra-Clave-2026-segura'
        respuesta = self.client.post(reverse('admin:password_change'), {
            'old_password': CONTRASENA, 'new_password1': nueva, 'new_password2': nueva})
        self.assertRedirects(respuesta, reverse('admin:password_change_done'),
                             fetch_redirect_response=False)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password(nueva))

    def test_cierra_sesion_en_el_panel(self):
        self.client.force_login(self.admin)
        contenido = self.client.get(self.panel).content.decode()
        self.assertIn(f'action="{reverse("admin:logout")}"', contenido)
        self.assertIn(f'href="{reverse("admin:password_change")}"', contenido)
        self.client.post(reverse('admin:logout'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_sin_enlace_ver_el_sitio(self):
        """Llevaría a la app y de ahí de vuelta al panel: se quita."""
        self.client.force_login(self.admin)
        respuesta = self.client.get(self.panel)
        self.assertIsNone(respuesta.context['site_url'])

    def test_salir_de_la_app_si_funciona(self):
        self.client.force_login(self.admin)
        self.client.post(reverse('salir'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_rutas_que_usa_el_panel_no_se_redirigen(self):
        """El aviso de sesión (sesion.js) y las fotos protegidas que muestra el panel."""
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('sesion_estado')).status_code, 200)
        respuesta = self.client.get(reverse('ver_documento', args=[999, 'titulo']))
        self.assertEqual(respuesta.status_code, 404)  # la vista responde (no redirige)
        respuesta = self.client.get(reverse('imagen_incidencia', args=[999]))
        self.assertEqual(respuesta.status_code, 404)

    def test_los_demas_no_se_redirigen(self):
        staff_doctor = crear_especialista('staffdoc')
        staff_doctor.is_staff = True
        staff_doctor.save()
        casos = [(None, reverse('inicio')), (self.paciente, reverse('mi_cuenta')),
                 (self.doctor, reverse('mi_cuenta')), (self.soporte, reverse('panel_soporte')),
                 (self.marketing, reverse('panel_marketing')),
                 (staff_doctor, reverse('mi_perfil'))]
        for cuenta, url in casos:
            with self.subTest(usuario=getattr(cuenta, 'username', 'visitante'), url=url):
                self.client.logout()
                if cuenta:
                    self.client.force_login(cuenta)
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_base_html_ya_no_tiene_menu_del_administrador(self):
        self.client.force_login(self.paciente)
        contenido = self.client.get(reverse('mi_cuenta')).content.decode()
        self.assertNotIn('Menú del administrador', contenido)


class PendientesPanelTests(AdminBase):
    """Recuadro "Pendientes" en la portada del panel: cuenta lo que debe y enlaza
    a la lista ya filtrada."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def recuadro(self):
        """Solo el HTML del recuadro (la portada también tiene "Acciones recientes")."""
        respuesta = self.client.get(self.panel)
        self.assertEqual(respuesta.status_code, 200)
        contenido = respuesta.content.decode()
        inicio = contenido.index('<div id="pendientes"')
        return contenido[inicio:contenido.index('</table>', inicio)]

    def filas(self):
        return {p['titulo']: p for p in pendientes.pendientes()}

    def crear_datos(self):
        otro = crear_especialista('pedro', PerfilEspecialista.Verificacion.PENDIENTE)
        # Verificaciones: 2 pendientes y 1 aprobada
        for doctor, estado in ((self.doctor, 'pendiente'), (otro, 'pendiente'),
                               (otro, 'aprobada')):
            SolicitudVerificacion.objects.create(
                especialista=doctor, numero_cedula='1234567', estado=estado,
                ruta_titulo='titulo.jpg', ruta_cedula='cedula.jpg')
        # Incidencias: 2 escaladas normales, 1 reporte escalado y otras que no cuentan
        datos = [(Incidencia.Tipo.FALLO, Incidencia.Estado.ESCALADA),
                 (Incidencia.Tipo.CUENTA, Incidencia.Estado.ESCALADA),
                 (Incidencia.Tipo.REPORTE_USUARIO, Incidencia.Estado.ESCALADA),
                 (Incidencia.Tipo.REPORTE_USUARIO, Incidencia.Estado.ABIERTA),
                 (Incidencia.Tipo.OTRO, Incidencia.Estado.RESUELTA)]
        for tipo, estado in datos:
            Incidencia.objects.create(tipo=tipo, estado=estado, descripcion='Algo pasó',
                                      correo_contacto='persona@correo-privado.example',
                                      usuario_reportado=self.doctor)
        # Reseñas: 1 oculta hoy, 1 oculta hace un mes y 1 visible
        for numero in range(3):
            cita = Cita.objects.create(
                paciente=self.paciente, especialista=self.doctor,
                fecha_hora=timezone.now() - timedelta(days=40 + numero),
                estado=Cita.Estado.COMPLETADA)
            resena = Resena.objects.create(cita=cita, calificacion=3)
            if numero < 2:
                resena.ocultar(MotivoOcultar.values[0], self.admin)
            if numero == 1:
                Resena.objects.filter(pk=resena.pk).update(
                    oculta_en=timezone.now() - timedelta(days=30))
        # Códigos: 1 en contrapropuesta y 1 propuesto
        hoy = timezone.localdate()
        for codigo, estado in (('CAMBIOS-1', 'contrapropuesta'), ('NUEVO-01', 'propuesto')):
            CodigoDescuento.objects.create(
                especialista=self.doctor, codigo=codigo, beneficio='10% de descuento',
                estado=estado, vigencia_inicio=hoy, vigencia_fin=hoy + timedelta(days=30),
                creado_por=self.marketing)

    def test_usa_la_plantilla_propia_que_extiende_la_del_admin(self):
        respuesta = self.client.get(self.panel)
        self.assertTemplateUsed(respuesta, 'admin/index.html')
        contenido = respuesta.content.decode()
        self.assertIn('<caption>Pendientes</caption>', contenido)
        # Sigue estando la lista de apps del admin original, debajo del recuadro
        self.assertIn('id="content-main"', contenido)
        self.assertLess(contenido.index('id="pendientes"'),
                        contenido.index(reverse('admin:app_list', args=['usuarios'])))

    def test_sin_datos_todo_en_cero(self):
        filas = self.filas()
        self.assertEqual(len(filas), 5)
        self.assertTrue(all(p['total'] == 0 for p in filas.values()))
        recuadro = self.recuadro()
        self.assertEqual(recuadro.count('Nada pendiente'), 5)
        self.assertNotIn('Por revisar', recuadro)

    def test_conteos(self):
        self.crear_datos()
        totales = {titulo: p['total'] for titulo, p in self.filas().items()}
        self.assertEqual(totales, {
            'Solicitudes de verificación': 2,
            'Incidencias escaladas': 2,
            'Reportes de usuario escalados': 1,
            'Reseñas ocultas recientes': 1,
            'Códigos en contrapropuesta': 1,
        })
        recuadro = self.recuadro()
        self.assertEqual(recuadro.count('Por revisar'), 5)  # texto, no solo color
        self.assertIn('<strong>2</strong>', recuadro)

    def test_el_recuadro_enlaza_a_cada_lista_filtrada(self):
        recuadro = self.recuadro()
        for titulo, fila in self.filas().items():
            with self.subTest(fila=titulo):
                self.assertIn(f'<a href="{escape(fila["url"])}">{escape(titulo)}</a>', recuadro)

    def test_enlaces_al_panel_filtrado(self):
        filas = self.filas()
        lista = lambda modelo: reverse(f'admin:usuarios_{modelo}_changelist')  # noqa: E731
        self.assertEqual(filas['Solicitudes de verificación']['url'],
                         lista('solicitudverificacion') + '?estado=pendiente')
        self.assertEqual(filas['Reportes de usuario escalados']['url'],
                         lista('incidencia') + '?estado=escalada&tipo__exact=reporte_usuario')
        self.assertEqual(filas['Códigos en contrapropuesta']['url'],
                         lista('codigodescuento') + '?estado__exact=contrapropuesta')
        self.assertTrue(filas['Incidencias escaladas']['url'].startswith(
            lista('incidencia') + '?estado=escalada&tipo__in='))
        self.assertTrue(filas['Reseñas ocultas recientes']['url'].startswith(
            lista('resena') + '?visible__exact=0&oculta_en__gte='))

    def test_cada_enlace_muestra_en_el_panel_lo_mismo_que_cuenta(self):
        """El filtro del enlace es válido (el panel no lo rechaza) y da el mismo número."""
        self.crear_datos()
        for titulo, fila in self.filas().items():
            with self.subTest(fila=titulo):
                respuesta = self.client.get(fila['url'])
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta.context['cl'].result_count, fila['total'])

    def test_no_muestra_datos_personales(self):
        self.crear_datos()
        recuadro = self.recuadro()
        for dato in ('correo-privado.example', 'Luis', 'Pedro', 'CAMBIOS-1', '1234567'):
            self.assertNotIn(dato, recuadro)

    def test_quien_no_es_staff_no_ve_la_portada(self):
        for cuenta in (self.paciente, self.doctor, self.soporte, self.marketing):
            with self.subTest(rol=cuenta.rol):
                self.client.force_login(cuenta)
                respuesta = self.client.get(self.panel)
                self.assertEqual(respuesta.status_code, 302)
                self.assertIn(reverse('admin:login'), respuesta['Location'])


# ===== 2. Admin de django-axes sin date_hierarchy =====

class AxesAdminTests(TestCase):
    """Las listas de axes abren aunque MariaDB no tenga las tablas de zonas horarias:
    ya no usan date_hierarchy (que pedía CONVERT_TZ)."""

    def setUp(self):
        self.admin = crear_usuario('jefa', Usuario.Rol.ADMIN, is_staff=True, is_superuser=True)
        self.client.force_login(self.admin)
        datos = {'ip_address': '10.0.0.1', 'user_agent': 'Navegador de prueba',
                 'username': 'ana', 'path_info': '/entrar/', 'http_accept': 'text/html'}
        self.intento = AccessAttempt.objects.create(
            get_data='', post_data='', failures_since_start=5, **datos)
        self.registro = AccessLog.objects.create(**datos)
        self.fallo = AccessFailureLog.objects.create(locked_out=True, **datos)
        self.objetos = {'accessattempt': self.intento, 'accesslog': self.registro,
                        'accessfailurelog': self.fallo}
        # Ojo: force_login también deja su propio registro en AccessLog
        self.modelos = {'accessattempt': AccessAttempt, 'accesslog': AccessLog,
                        'accessfailurelog': AccessFailureLog}

    def test_estan_registrados_sin_date_hierarchy(self):
        for modelo in (AccessAttempt, AccessLog, AccessFailureLog):
            with self.subTest(modelo=modelo.__name__):
                modelo_admin = admin.site.get_model_admin(modelo)
                self.assertIsNone(modelo_admin.date_hierarchy)
                self.assertTrue(modelo_admin.search_fields)  # se queda la búsqueda
                self.assertTrue(modelo_admin.list_filter)    # y los filtros

    def test_las_listas_abren(self):
        for nombre in self.objetos:
            with self.subTest(lista=nombre):
                respuesta = self.client.get(reverse(f'admin:axes_{nombre}_changelist'))
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta.context['cl'].result_count,
                                 self.modelos[nombre].objects.count())
                self.assertContains(respuesta, 'Navegador de prueba')

    def test_busqueda_y_filtros(self):
        for nombre in self.objetos:
            url = reverse(f'admin:axes_{nombre}_changelist')
            with self.subTest(lista=nombre, prueba='búsqueda'):
                respuesta = self.client.get(url, {'q': '10.0.0.1'})
                self.assertEqual(respuesta.context['cl'].result_count, 1)
                respuesta = self.client.get(url, {'q': 'nadie'})
                self.assertEqual(respuesta.context['cl'].result_count, 0)
            with self.subTest(lista=nombre, prueba='filtro de fecha'):
                hoy = timezone.localdate()
                respuesta = self.client.get(url, {
                    'attempt_time__gte': f'{hoy:%Y-%m-%d} 00:00:00+00:00',
                    'attempt_time__lt': f'{hoy + timedelta(days=2):%Y-%m-%d} 00:00:00+00:00'})
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta.context['cl'].result_count,
                                 self.modelos[nombre].objects.count())

    def test_el_detalle_es_solo_lectura(self):
        for nombre, objeto in self.objetos.items():
            with self.subTest(detalle=nombre):
                url = reverse(f'admin:axes_{nombre}_change', args=[objeto.pk])
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.status_code, 200)
                self.assertFalse(respuesta.context['has_change_permission'])
                self.assertEqual(self.client.post(url, {'username': 'otro'}).status_code, 403)
                objeto.refresh_from_db()
                self.assertEqual(objeto.username, 'ana')
                self.assertEqual(
                    self.client.get(reverse(f'admin:axes_{nombre}_add')).status_code, 403)

    def test_solo_los_intentos_se_borran_para_desbloquear(self):
        borrar = 'admin:axes_{}_delete'
        self.assertEqual(self.client.get(
            reverse(borrar.format('accesslog'), args=[self.registro.pk])).status_code, 403)
        self.assertEqual(self.client.get(
            reverse(borrar.format('accessfailurelog'), args=[self.fallo.pk])).status_code, 403)
        respuesta = self.client.post(
            reverse(borrar.format('accessattempt'), args=[self.intento.pk]), {'post': 'yes'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(AccessAttempt.objects.exists())

    def test_quien_no_es_staff_no_entra(self):
        self.client.force_login(crear_usuario('ana2'))
        respuesta = self.client.get(reverse('admin:axes_accesslog_changelist'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse('admin:login'), respuesta['Location'])


# ===== 3. Versión de los CSS y JS =====

class VersionEstaticosTests(AdminBase):

    def pagina(self):
        return self.client.get(reverse('ayuda')).content.decode()

    @override_settings(DEBUG=True)
    def test_en_desarrollo_lleva_version_automatica(self):
        contenido = self.pagina()
        version = re.search(r'/static/css/estilos\.css\?v=(\d+)"', contenido)
        self.assertIsNotNone(version)
        self.assertIn(f'/static/js/barra.js?v={version.group(1)}"', contenido)
        self.assertIn(f'/static/css/ayuda.css?v={version.group(1)}"', contenido)

    @override_settings(DEBUG=True)
    def test_la_version_cambia_cuando_cambia_un_archivo(self):
        from . import context_processors
        antes = context_processors.ultima_modificacion_estaticos()
        self.assertGreater(antes, 0)
        from unittest import mock
        with mock.patch.object(context_processors.os.path, 'getmtime', return_value=antes + 60):
            self.assertIn(f'?v={antes + 60}"', self.pagina())

    def test_con_debug_falso_no_lleva_version(self):
        """En producción la huella la pone ManifestStaticFilesStorage, no ?v=."""
        contenido = self.pagina()
        self.assertIn('/static/css/estilos.css"', contenido)
        self.assertNotIn('estilos.css?v=', contenido)

    @override_settings(DEBUG=True)
    def test_nunca_quedan_dos_versiones_juntas(self):
        """Las páginas que ya tenían ?v=3 (calendario) usan solo una versión."""
        perfil = PerfilEspecialista.objects.get(usuario=self.doctor)
        contenido = self.client.get(reverse('agendar_cita', args=[perfil.pk])).content.decode()
        self.assertRegex(contenido, r'/static/css/calendario\.css\?v=\d+"')
        self.assertEqual(re.findall(r'\?v=[^"]*\?v=', contenido), [])

    def test_en_las_pruebas_no_se_usa_manifest(self):
        from django.contrib.staticfiles.storage import staticfiles_storage
        self.assertNotIn('Manifest', type(staticfiles_storage).__name__)


# ===== 4. base.html: estilos en el <head>, Chat (N) y Marketing =====

class EstilosEnElHeadTests(AdminBase):

    def assertEnHead(self, contenido, archivo):
        self.assertIn(archivo, contenido)
        self.assertLess(contenido.index(archivo), contenido.index('</head>'), archivo)
        self.assertEqual(contenido.count(archivo), 1, archivo)

    def test_ayuda(self):
        self.assertEnHead(self.client.get(reverse('ayuda')).content.decode(), 'css/ayuda.css')

    def test_chat_y_reportes(self):
        conversacion = Conversacion.objects.create(paciente=self.paciente, especialista=self.doctor)
        self.client.force_login(self.paciente)
        self.assertEnHead(self.client.get(reverse('chat')).content.decode(), 'css/chat.css')
        contenido = self.client.get(
            reverse('chat_conversacion', args=[conversacion.pk])).content.decode()
        self.assertEnHead(contenido, 'css/chat.css')
        self.assertEnHead(contenido, 'css/reportes.css')

    def test_promociones(self):
        self.client.force_login(self.marketing)
        self.assertEnHead(self.client.get(reverse('panel_marketing')).content.decode(),
                          'css/promociones.css')

    def test_estilos_css_va_primero(self):
        contenido = self.client.get(reverse('ayuda')).content.decode()
        self.assertLess(contenido.index('css/estilos.css'), contenido.index('css/ayuda.css'))


class MenuChatTests(AdminBase):

    def setUp(self):
        super().setUp()
        self.conversacion = Conversacion.objects.create(
            paciente=self.paciente, especialista=self.doctor)
        for texto in ('Hola', '¿Cómo vas?'):
            Mensaje.objects.create(conversacion=self.conversacion, remitente=self.doctor,
                                   texto=texto)
        # Uno propio sin leer por el otro: no cuenta para quien lo escribió
        Mensaje.objects.create(conversacion=self.conversacion, remitente=self.paciente,
                               texto='Bien')

    def enlace_chat(self, contenido):
        return re.search(r'<a class="barra-rol-enlace" href="/chat/"[^>]*>[^<]*</a>',
                         contenido).group(0)

    def test_chat_con_numero_de_sin_leer(self):
        self.client.force_login(self.paciente)
        self.assertIn('>Chat (2)</a>', self.enlace_chat(
            self.client.get(reverse('mis_citas')).content.decode()))
        self.client.force_login(self.doctor)
        self.assertIn('>Chat (1)</a>', self.enlace_chat(
            self.client.get(reverse('mi_perfil')).content.decode()))

    def test_sin_mensajes_sin_leer_solo_dice_chat(self):
        Mensaje.objects.update(leido=True)
        self.client.force_login(self.paciente)
        self.assertIn('>Chat</a>', self.enlace_chat(
            self.client.get(reverse('mis_citas')).content.decode()))

    def test_marcado_en_la_lista_y_en_la_conversacion(self):
        self.client.force_login(self.paciente)
        for url in (reverse('chat'), reverse('chat_conversacion', args=[self.conversacion.pk])):
            with self.subTest(url=url):
                enlace = self.enlace_chat(self.client.get(url).content.decode())
                self.assertIn('aria-current="page"', enlace)
        enlace = self.enlace_chat(self.client.get(reverse('mis_citas')).content.decode())
        self.assertNotIn('aria-current', enlace)

    def test_al_abrir_la_conversacion_baja_el_numero(self):
        self.client.force_login(self.paciente)
        self.client.get(reverse('chat_conversacion', args=[self.conversacion.pk]))
        self.assertIn('>Chat</a>', self.enlace_chat(
            self.client.get(reverse('mis_citas')).content.decode()))

    def test_solo_cuenta_sus_conversaciones(self):
        """Otro paciente no ve los mensajes sin leer de Ana."""
        self.client.force_login(crear_usuario('beto'))
        self.assertIn('>Chat</a>', self.enlace_chat(
            self.client.get(reverse('mis_citas')).content.decode()))


class MenuMarketingTests(AdminBase):

    def test_enlace_codigos_de_descuento(self):
        self.client.force_login(self.marketing)
        contenido = self.client.get(reverse('panel_marketing')).content.decode()
        self.assertIn('aria-label="Menú de Marketing"', contenido)
        self.assertIn(f'href="{reverse("panel_marketing")}" aria-current="page">'
                      'Códigos de descuento</a>', contenido)

    def test_otros_roles_no_lo_ven(self):
        for cuenta in (self.paciente, self.doctor, self.soporte):
            with self.subTest(rol=cuenta.rol):
                self.client.force_login(cuenta)
                respuesta = self.client.get(reverse('mi_cuenta'))
                self.assertEqual(respuesta.status_code, 200)
                contenido = respuesta.content.decode()
                self.assertNotIn('Menú de Marketing', contenido)


# ===== 5. Botón "Regresar" del panel interno =====

class RegresarPanelBase(AdminBase):
    """Datos: una incidencia escalada, una solicitud pendiente y una reseña."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.incidencia = Incidencia.objects.create(
            tipo=Incidencia.Tipo.FALLO, estado=Incidencia.Estado.ESCALADA,
            descripcion='Algo pasó', correo_contacto='persona@correo-privado.example')
        self.solicitud = SolicitudVerificacion.objects.create(
            especialista=self.doctor, numero_cedula='1234567',
            ruta_titulo='titulo.jpg', ruta_cedula='cedula.jpg')
        cita = Cita.objects.create(
            paciente=self.paciente, especialista=self.doctor,
            fecha_hora=timezone.now() - timedelta(days=3), estado=Cita.Estado.COMPLETADA)
        self.resena = Resena.objects.create(cita=cita, calificacion=4)
        self.lista_incidencias = reverse('admin:usuarios_incidencia_changelist')
        self.detalle_incidencia = reverse('admin:usuarios_incidencia_change',
                                          args=[self.incidencia.pk])
        self.lista_solicitudes = reverse('admin:usuarios_solicitudverificacion_changelist')
        self.detalle_solicitud = reverse('admin:usuarios_solicitudverificacion_change',
                                         args=[self.solicitud.pk])

    def boton(self, url, origen=None):
        """La etiqueta <a> del botón "Regresar" de `url` (None si no hay botón).

        origen: la página anterior (encabezado Referer). El servidor ya no lo usa:
        el "atrás" lo decide js/panel-regresar.js con document.referrer.
        """
        extra = {'HTTP_REFERER': origen} if origen is not None else {}
        respuesta = self.client.get(url, **extra)
        self.assertEqual(respuesta.status_code, 200)
        encontrado = re.search(r'<p class="panel-regresar">(<a class="button" [^>]*>)',
                               respuesta.content.decode())
        return encontrado.group(1) if encontrado else None

    def regresar(self, url, origen=None):
        """El enlace de RESPALDO del botón "Regresar" de `url` (None si no hay botón)."""
        boton = self.boton(url, origen)
        return unescape(re.search(r'href="([^"]*)"', boton).group(1)) if boton else None


class BotonRegresarTests(RegresarPanelBase):

    def test_no_sale_en_la_portada(self):
        self.assertIsNone(self.regresar(self.panel))

    def test_no_sale_en_la_pantalla_de_entrar_ni_en_ventanas_emergentes(self):
        self.assertIsNone(self.regresar(f'{self.lista_incidencias}?_popup=1'))
        self.client.logout()
        self.assertIsNone(self.regresar(reverse('admin:login')))

    def test_sale_arriba_del_titulo_con_el_estilo_del_admin(self):
        contenido = self.client.get(self.detalle_incidencia).content.decode()
        boton = contenido.index('<p class="panel-regresar"><a class="button"')
        self.assertLess(boton, contenido.index('<h1>'))
        self.assertIn('<span aria-hidden="true">&larr;</span> Regresar</a>', contenido)

    def test_sale_en_otras_paginas_del_panel(self):
        for url in (self.lista_incidencias, reverse('admin:usuarios_resena_changelist'),
                    reverse('admin:password_change'), reverse('admin:app_list', args=['usuarios']),
                    reverse('admin:usuarios_incidencia_history', args=[self.incidencia.pk]),
                    reverse('admin:usuarios_solicitudverificacion_rechazar',
                            args=[self.solicitud.pk])):
            with self.subTest(url=url):
                self.assertIsNotNone(self.regresar(url))

    def test_datos_para_el_javascript(self):
        """El JS solo usa "atrás" si la página anterior empieza con data-panel y no
        es entrar o salir del panel (data-excluir)."""
        boton = self.boton(self.detalle_incidencia)
        self.assertIn('data-panel-regresar', boton)
        self.assertIn(f'data-panel="{self.panel}"', boton)
        self.assertIn(f'data-excluir="{reverse("admin:login")} {reverse("admin:logout")}"', boton)
        self.assertNotIn('data-recien-enviado', boton)

    def test_carga_el_javascript_en_el_panel(self):
        contenido = self.client.get(self.detalle_incidencia).content.decode()
        self.assertEqual(contenido.count('/static/js/panel-regresar.js'), 1)
        # La app no lo carga (solo el panel)
        self.client.force_login(self.paciente)
        self.assertNotIn('panel-regresar.js', self.client.get(reverse('mi_cuenta')).content.decode())

    def test_el_javascript_revisa_que_la_pagina_anterior_sea_del_panel(self):
        js = (Path(settings.BASE_DIR) / 'static' / 'js' / 'panel-regresar.js').read_text('utf-8')
        for parte in ('history.back()', 'document.referrer', 'window.location.origin',
                      "getAttribute('data-panel')", "getAttribute('data-excluir')",
                      "hasAttribute('data-recien-enviado')", 'history.replaceState',
                      'evento.preventDefault()'):
            with self.subTest(parte=parte):
                self.assertIn(parte, js)
        self.assertNotIn('localStorage', js)

    # --- Respaldo por niveles (sin JavaScript o sin página anterior del panel) ---

    def test_respaldo_del_detalle_a_su_lista_con_filtros(self):
        filtros = urlencode({'_changelist_filters': 'estado=escalada&tipo__exact=fallo&p=2'})
        self.assertEqual(self.regresar(f'{self.detalle_incidencia}?{filtros}'),
                         f'{self.lista_incidencias}?estado=escalada&tipo__exact=fallo&p=2')
        self.assertEqual(self.regresar(self.detalle_incidencia), self.lista_incidencias)

    def test_respaldo_de_las_paginas_de_un_registro_a_su_lista(self):
        filtros = urlencode({'_changelist_filters': 'estado=pendiente'})
        for url in (reverse('admin:usuarios_incidencia_history', args=[self.incidencia.pk]),
                    reverse('admin:usuarios_solicitudverificacion_rechazar',
                            args=[self.solicitud.pk])):
            with self.subTest(url=url):
                lista = (self.lista_incidencias if 'incidencia' in url
                         else self.lista_solicitudes)
                self.assertEqual(self.regresar(f'{url}?{filtros}'), f'{lista}?estado=pendiente')

    def test_respaldo_de_la_lista_a_la_portada(self):
        for url in (self.lista_incidencias, f'{self.lista_solicitudes}?estado=aprobada&p=2',
                    pendientes.pendientes()[0]['url']):
            with self.subTest(url=url):
                self.assertEqual(self.regresar(url), self.panel)

    def test_respaldo_de_otras_paginas_a_la_portada(self):
        for url in (reverse('admin:password_change'), reverse('admin:app_list', args=['usuarios'])):
            with self.subTest(url=url):
                self.assertEqual(self.regresar(url), self.panel)

    def test_el_respaldo_no_depende_de_la_pagina_anterior(self):
        """Lo decide el servidor por niveles: ni otro sitio ni la app pueden cambiarlo."""
        origenes = ['https://otro-sitio.example' + self.lista_incidencias,
                    '//otro-sitio.example/', 'javascript:alert(1)', reverse('mi_cuenta'),
                    f'{self.lista_incidencias}?estado=resuelta']
        for origen in origenes:
            with self.subTest(origen=origen):
                self.assertEqual(self.regresar(self.detalle_incidencia, origen),
                                 self.lista_incidencias)
                self.assertEqual(self.regresar(self.lista_incidencias, origen), self.panel)

    def test_el_enlace_va_escapado(self):
        filtros = urlencode({'_changelist_filters': 'q="><script>alert(1)</script>'})
        contenido = self.client.get(f'{self.detalle_incidencia}?{filtros}').content.decode()
        self.assertNotIn('<script>alert(1)', contenido)
        self.assertTrue(self.regresar(f'{self.detalle_incidencia}?{filtros}').startswith(
            self.lista_incidencias + '?'))


class RecienEnviadoTests(RegresarPanelBase):
    """Después de guardar o de una acción, "Regresar" no vuelve al formulario enviado:
    la página a la que se llega lleva data-recien-enviado (el JS usa el respaldo)."""

    def recien_enviado(self, url):
        boton = self.boton(url)
        return boton is not None and 'data-recien-enviado' in boton

    def test_despues_de_guardar(self):
        filtros = 'estado=escalada'
        url = f'{self.detalle_incidencia}?{urlencode({"_changelist_filters": filtros})}'
        respuesta = self.client.post(url, {'estado': Incidencia.Estado.RESUELTA,
                                           '_save': 'Guardar'})
        lista = f'{self.lista_incidencias}?{filtros}'
        self.assertRedirects(respuesta, lista, fetch_redirect_response=False)
        self.assertTrue(self.recien_enviado(lista))
        # Solo esa página: la siguiente ya usa "atrás" normal
        self.assertFalse(self.recien_enviado(lista))
        self.assertFalse(self.recien_enviado(self.detalle_incidencia))

    def test_guardar_y_seguir_editando_usa_el_respaldo_a_la_lista(self):
        filtros = urlencode({'_changelist_filters': 'estado=escalada'})
        url = f'{self.detalle_incidencia}?{filtros}'
        respuesta = self.client.post(url, {'estado': Incidencia.Estado.RESUELTA,
                                           '_continue': 'Guardar y continuar editando'})
        self.assertEqual(respuesta.status_code, 302)
        boton = self.boton(respuesta['Location'])
        self.assertIn('data-recien-enviado', boton)
        self.assertIn(f'href="{escape(self.lista_incidencias + "?estado=escalada")}"', boton)

    def test_despues_de_una_accion_de_la_lista(self):
        lista = f"{reverse('admin:usuarios_resena_changelist')}?visible__exact=1"
        self.client.post(lista, {'action': f'ocultar_{MotivoOcultar.values[0]}',
                                 ACTION_CHECKBOX_NAME: [self.resena.pk]})
        self.assertTrue(self.recien_enviado(lista))

    def test_despues_de_aprobar_desde_el_detalle(self):
        url = reverse('admin:usuarios_solicitudverificacion_aprobar', args=[self.solicitud.pk])
        respuesta = self.client.post(url)
        self.assertTrue(self.recien_enviado(respuesta['Location']))

    def test_un_formulario_con_errores_no_cuenta(self):
        """Si no se guardó (Django responde 200 con los errores), no se anota nada."""
        url = reverse('admin:usuarios_solicitudverificacion_rechazar', args=[self.solicitud.pk])
        self.assertEqual(self.client.post(url, {'motivo': ''}).status_code, 200)
        self.assertFalse(self.recien_enviado(self.lista_incidencias))

    def test_sin_envio_no_se_marca(self):
        self.client.get(self.lista_incidencias)
        self.assertFalse(self.recien_enviado(self.detalle_incidencia))

    def test_un_envio_de_la_app_no_marca_el_panel(self):
        self.client.force_login(self.paciente)
        self.client.post(reverse('mi_cuenta'), {'email': 'ana@correo-privado.example',
                                                'first_name': 'Ana', 'last_name': 'Prueba'})
        self.client.force_login(self.admin)
        self.assertFalse(self.recien_enviado(self.lista_incidencias))


class FiltrosDespuesDeGuardarTests(RegresarPanelBase):
    """Después de guardar o de una acción, el panel regresa a la lista con sus filtros."""

    def test_guardar_una_incidencia_regresa_a_la_lista_filtrada(self):
        filtros = 'estado=escalada&tipo__exact=fallo'
        url = f'{self.detalle_incidencia}?{urlencode({"_changelist_filters": filtros})}'
        respuesta = self.client.post(url, {'estado': Incidencia.Estado.RESUELTA,
                                           'agregar_nota': 'Listo', '_save': 'Guardar'})
        self.assertRedirects(respuesta, f'{self.lista_incidencias}?{filtros}',
                             fetch_redirect_response=False)
        self.incidencia.refresh_from_db()
        self.assertEqual(self.incidencia.estado, Incidencia.Estado.RESUELTA)

    def test_ocultar_resenas_desde_la_lista_filtrada(self):
        lista = f"{reverse('admin:usuarios_resena_changelist')}?visible__exact=1&p=1"
        respuesta = self.client.post(lista, {
            'action': f'ocultar_{MotivoOcultar.values[0]}',
            ACTION_CHECKBOX_NAME: [self.resena.pk]})
        self.assertRedirects(respuesta, lista, fetch_redirect_response=False)
        self.resena.refresh_from_db()
        self.assertFalse(self.resena.visible)

    def test_rechazar_desde_la_lista_filtrada(self):
        lista = f'{self.lista_solicitudes}?estado=pendiente&q=1234567'
        datos = {'action': 'rechazar', ACTION_CHECKBOX_NAME: [self.solicitud.pk]}
        # Primero pide el motivo; su formulario se envía a la misma dirección filtrada
        pantalla = self.client.post(lista, datos)
        self.assertContains(pantalla, 'Motivo del rechazo')
        respuesta = self.client.post(lista, {**datos, 'confirmar': '1', 'motivo': 'Foto borrosa'})
        self.assertRedirects(respuesta, lista, fetch_redirect_response=False)
        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.RECHAZADA)

    def filtros_de_la_lista(self):
        return urlencode({'_changelist_filters': 'estado=pendiente&q=luis'})

    def test_los_botones_del_detalle_llevan_los_filtros(self):
        filtros = self.filtros_de_la_lista()
        contenido = self.client.get(f'{self.detalle_solicitud}?{filtros}').content.decode()
        for nombre in ('aprobar', 'rechazar'):
            url = reverse(f'admin:usuarios_solicitudverificacion_{nombre}',
                          args=[self.solicitud.pk])
            self.assertIn(escape(f'{url}?{filtros}'), contenido)

    def test_aprobar_desde_el_detalle_conserva_los_filtros(self):
        filtros = self.filtros_de_la_lista()
        url = reverse('admin:usuarios_solicitudverificacion_aprobar', args=[self.solicitud.pk])
        respuesta = self.client.post(f'{url}?{filtros}')
        destino = f'{self.detalle_solicitud}?{filtros}'
        self.assertRedirects(respuesta, destino, fetch_redirect_response=False)
        # Y desde ahí, "Regresar" lleva a la lista con esos filtros
        self.assertEqual(self.regresar(destino, destino),
                         f'{self.lista_solicitudes}?estado=pendiente&q=luis')

    def test_rechazar_desde_el_detalle_conserva_los_filtros(self):
        filtros = self.filtros_de_la_lista()
        url = reverse('admin:usuarios_solicitudverificacion_rechazar', args=[self.solicitud.pk])
        pantalla = self.client.get(f'{url}?{filtros}')
        destino = f'{self.detalle_solicitud}?{filtros}'
        self.assertEqual(pantalla.context['cancelar'], destino)
        respuesta = self.client.post(f'{url}?{filtros}', {'motivo': 'Foto borrosa'})
        self.assertRedirects(respuesta, destino, fetch_redirect_response=False)
