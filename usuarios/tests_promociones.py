"""Pruebas de las promociones: códigos de descuento (RF-19, RF-20) y rol Marketing.

Correr solo estas: python manage.py test usuarios.tests_promociones --noinput

"Hoy" es el lunes 23 de noviembre de 2026 a las 10:30 (hora de México).
Luis atiende los lunes de 9:00 a 13:00; las citas de prueba son el lunes 30 a las 9:00.
"""
import re
from datetime import date, datetime, time, timedelta
from io import StringIO
from unittest import mock
from zoneinfo import ZoneInfo

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import citas, legal, promociones
from .admin import CodigoDescuentoAdmin
from .models import (
    Cita, CodigoDescuento, Conversacion, HorarioAtencion, PerfilEspecialista, PropuestaCodigo,
    SolicitudVerificacion, Usuario,
)
from .tests_admin import codigo_negado

CONTRASENA = 'Fisio-2026-segura'
MEXICO = ZoneInfo('America/Mexico_City')
AHORA = datetime(2026, 11, 23, 10, 30, tzinfo=MEXICO)
HOY = AHORA.date()
DIA_CITA = date(2026, 11, 30)
VERIFICADO = PerfilEspecialista.Verificacion.VERIFICADO
PENDIENTE = PerfilEspecialista.Verificacion.PENDIENTE
PROPUESTO = CodigoDescuento.Estado.PROPUESTO
ACEPTADO = CodigoDescuento.Estado.ACEPTADO
RECHAZADO = CodigoDescuento.Estado.RECHAZADO
CONTRAPROPUESTA = CodigoDescuento.Estado.CONTRAPROPUESTA
Tipo = PropuestaCodigo.Tipo
localdate_real = timezone.localdate


def localdate_fijo(valor=None, zona=None):
    """timezone.localdate() sin argumentos devuelve HOY; con argumentos, lo de siempre."""
    if valor is None:
        return HOY
    return localdate_real(valor, zona) if zona else localdate_real(valor)


def crear_usuario(usuario, nombre, apellido, rol=Usuario.Rol.PACIENTE, **extra):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=rol, **extra)


def crear_especialista(usuario, nombre, apellido, estado=VERIFICADO, **extra):
    doctor = crear_usuario(usuario, nombre, apellido, Usuario.Rol.DOCTOR, **extra)
    return PerfilEspecialista.objects.create(
        usuario=doctor, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
        municipio='Zapopan', estado='Jalisco', direccion='Calle 1',
        estado_verificacion=estado)


def crear_codigo(especialista, codigo='VERANO-2026', estado=ACEPTADO, desde=-1, hasta=30,
                 beneficio='15% de descuento en la primera consulta', creado_por=None):
    """Código con vigencia de HOY + desde a HOY + hasta (días)."""
    return CodigoDescuento.objects.create(
        especialista=especialista, codigo=codigo, beneficio=beneficio, estado=estado,
        vigencia_inicio=HOY + timedelta(days=desde), vigencia_fin=HOY + timedelta(days=hasta),
        creado_por=creado_por)


class PromocionesBase(TestCase):
    """Luis y Marta son especialistas verificados; Pedro está pendiente.
    Ana y Beto son pacientes. Mónica y Mario son de Marketing. Hay Soporte y admin."""

    def setUp(self):
        cache.clear()  # el contador de intentos vive en la caché
        for objetivo, valor in (('usuarios.agenda.ahora_local', {'return_value': AHORA}),
                                ('django.utils.timezone.localdate',
                                 {'side_effect': localdate_fijo})):
            parche = mock.patch(objetivo, **valor)
            parche.start()
            self.addCleanup(parche.stop)
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        HorarioAtencion.objects.create(especialista=self.luis.usuario, dia_semana=0,
                                       hora_inicio=time(9), hora_fin=time(13))
        self.marta = crear_especialista('marta', 'Marta', 'Ruiz')
        self.pedro = crear_especialista('pedro', 'Pedro', 'Gil', estado=PENDIENTE)
        self.ana = crear_usuario('ana', 'Ana', 'López')
        self.beto = crear_usuario('beto', 'Beto', 'Sánchez')
        self.monica = crear_usuario('monica', 'Mónica', 'Mercado', Usuario.Rol.MARKETING)
        self.mario = crear_usuario('mario', 'Mario', 'Ventas', Usuario.Rol.MARKETING)
        self.soporte = crear_usuario('soporte1', 'Sofi', 'Soporte', Usuario.Rol.SOPORTE)
        self.admin = crear_usuario('jefa', 'Jefa', 'Admin', Usuario.Rol.ADMIN,
                                   is_staff=True, is_superuser=True)
        self.url_panel = reverse('panel_marketing')
        self.url_promos = reverse('mis_promociones')
        self.url_cita = reverse('solicitar_cita')

    def ver(self, usuario, url, pestana=None):
        """La página (panel o Mis promociones) en una pestaña."""
        self.client.force_login(usuario)
        return self.client.get(url, {'pestana': pestana} if pestana else {})

    def todas_las_pestanas(self, usuario, url):
        """El HTML de las cinco pestañas juntas (para buscar un código en cualquiera)."""
        return ''.join(self.ver(usuario, url, nombre).content.decode()
                       for nombre, _ in promociones.PESTANAS)

    def confirmar(self, codigo='', usuario=None, fecha='2026-11-30', hora='09:00'):
        """Botón "Confirmar cita" (POST) con el código escrito."""
        self.client.force_login(usuario or self.ana)
        return self.client.post(self.url_cita, {
            'perfil': self.luis.pk, 'fecha': fecha, 'hora': hora, 'codigo': codigo})


# ===== Rol Marketing =====

class RolMarketingTests(PromocionesBase):

    def test_el_rol_existe(self):
        self.assertEqual(Usuario.Rol.MARKETING, 'marketing')
        self.assertEqual(Usuario.Rol.MARKETING.label, 'Marketing')
        self.assertEqual(self.monica.get_rol_display(), 'Marketing')

    def test_al_entrar_va_a_su_panel(self):
        respuesta = self.client.post(reverse('entrar'),
                                     {'username': 'monica', 'password': CONTRASENA})
        self.assertRedirects(respuesta, self.url_panel, fetch_redirect_response=False)

    def test_rutas(self):
        self.assertEqual(self.url_panel, '/marketing/')
        self.assertEqual(self.url_promos, '/mis-promociones/')
        self.assertEqual(reverse('responder_codigo', args=[5, 'aceptar']),
                         '/mis-promociones/5/aceptar/')

    def test_las_paginas_extienden_base_con_aviso_de_sesion(self):
        self.client.force_login(self.monica)
        self.assertTemplateUsed(self.client.get(self.url_panel), 'base.html')
        self.client.force_login(self.luis.usuario)
        self.assertTemplateUsed(self.client.get(self.url_promos), 'base.html')


# ===== Panel de Marketing =====

def datos_codigo(especialista, **cambios):
    datos = {'especialista': especialista.pk, 'codigo': 'VERANO-2026',
             'beneficio': '15% de descuento en la primera consulta',
             'vigencia_inicio': '2026-11-23', 'vigencia_fin': '2026-12-31'}
    datos.update(cambios)
    return datos


class PanelMarketingAccesoTests(PromocionesBase):

    def test_visitante_va_a_entrar_y_regresa(self):
        esperado = f"{reverse('entrar')}?next={self.url_panel}"
        self.assertRedirects(self.client.get(self.url_panel), esperado,
                             fetch_redirect_response=False)
        self.assertRedirects(self.client.post(self.url_panel, datos_codigo(self.luis.usuario)),
                             esperado, fetch_redirect_response=False)
        self.assertFalse(CodigoDescuento.objects.exists())

    def test_otros_roles_reciben_403(self):
        for usuario in (self.ana, self.luis.usuario, self.soporte, self.admin):
            with self.subTest(rol=usuario.rol):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.url_panel).status_code, codigo_negado(usuario, 403))
                respuesta = self.client.post(self.url_panel, datos_codigo(self.luis.usuario))
                self.assertEqual(respuesta.status_code, codigo_negado(usuario, 403))
        self.assertFalse(CodigoDescuento.objects.exists())

    def test_marketing_ve_su_panel(self):
        self.client.force_login(self.monica)
        respuesta = self.client.get(self.url_panel)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '<h1>Códigos de descuento</h1>', html=True)
        self.assertContains(respuesta, 'Nuevo código')

    def test_solo_se_elige_un_especialista_verificado_y_activo(self):
        inactiva = crear_especialista('inactiva', 'Irma', 'Baja', is_active=False)
        self.client.force_login(self.monica)
        html = self.client.get(self.url_panel).content.decode()
        opciones = re.findall(r'<option value="(\d+)"', html)
        self.assertCountEqual(opciones, [str(self.luis.usuario.pk), str(self.marta.usuario.pk)])
        self.assertIn('Luis Pérez - Fisioterapia deportiva', html)
        self.assertNotIn(str(inactiva.usuario.pk), opciones)
        for ajeno in ('Pedro', 'Irma', '@correo-privado'):
            self.assertNotIn(ajeno, html)


class CrearCodigoTests(PromocionesBase):

    def crear(self, **cambios):
        self.client.force_login(self.monica)
        datos = datos_codigo(self.luis.usuario)
        datos.update(cambios)
        return self.client.post(self.url_panel, datos)

    def error(self, respuesta, campo):
        return respuesta.context['form'].errors.get(campo)

    def test_crear_bien(self):
        respuesta = self.crear(codigo='  verano-2026 ')
        self.assertRedirects(respuesta, f'{self.url_panel}?pestana=propuestos',
                             fetch_redirect_response=False)
        codigo = CodigoDescuento.objects.get()
        self.assertEqual(codigo.codigo, 'VERANO-2026')  # sin espacios y en mayúsculas
        self.assertEqual(codigo.estado, PROPUESTO)
        self.assertEqual(codigo.especialista, self.luis.usuario)
        self.assertEqual(codigo.creado_por, self.monica)
        self.assertEqual(codigo.vigencia_inicio, HOY)
        self.assertEqual(codigo.vigencia_fin, date(2026, 12, 31))
        self.assertIsNone(codigo.fecha_respuesta)
        panel = self.client.get(self.url_panel)
        self.assertContains(panel, 'Creaste el código VERANO-2026. Queda propuesto hasta que '
                                   'Luis Pérez lo acepte.')

    def test_estado_y_creador_los_pone_el_servidor(self):
        self.crear(estado=ACEPTADO, creado_por=self.mario.pk, fecha_respuesta='2026-11-23')
        codigo = CodigoDescuento.objects.get()
        self.assertEqual(codigo.estado, PROPUESTO)
        self.assertEqual(codigo.creado_por, self.monica)
        self.assertIsNone(codigo.fecha_respuesta)

    def test_no_se_crea_para_un_especialista_no_verificado_ni_para_otro_rol(self):
        for cuenta in (self.pedro.usuario, self.ana, self.monica):
            with self.subTest(usuario=cuenta.username):
                respuesta = self.crear(especialista=cuenta.pk)
                self.assertEqual(respuesta.status_code, 200)
                self.assertTrue(self.error(respuesta, 'especialista'))
        self.assertFalse(CodigoDescuento.objects.exists())

    def test_el_codigo_no_se_repite_aunque_cambien_mayusculas(self):
        crear_codigo(self.marta.usuario, codigo='VERANO-2026')
        respuesta = self.crear(codigo='Verano-2026')
        self.assertEqual(self.error(respuesta, 'codigo'), ['Ya existe un código igual. Elige otro.'])
        self.assertEqual(CodigoDescuento.objects.count(), 1)

    def test_formato_del_codigo(self):
        malos = ['', 'ABC12', 'CÓDIGO1', 'ABC$123', 'ABC_123', 'A' * 21, '<b>ABC</b>']
        for malo in malos:
            with self.subTest(codigo=malo):
                respuesta = self.crear(codigo=malo)
                self.assertEqual(respuesta.status_code, 200)
                self.assertTrue(self.error(respuesta, 'codigo'))
        self.assertFalse(CodigoDescuento.objects.exists())
        for bueno in ('ABC123', 'A' * 20, 'PROMO-2026-DIC'):
            with self.subTest(codigo=bueno):
                self.assertEqual(self.crear(codigo=bueno).status_code, 302)

    def test_beneficio_obligatorio_y_con_largo_maximo(self):
        for malo in ('', 'x' * (CodigoDescuento.MAX_BENEFICIO + 1)):
            with self.subTest(largo=len(malo)):
                self.assertTrue(self.error(self.crear(beneficio=malo), 'beneficio'))
        self.assertFalse(CodigoDescuento.objects.exists())

    def test_fechas_de_vigencia(self):
        casos = [
            ({'vigencia_inicio': '2026-11-22'}, 'vigencia_inicio'),   # ayer
            ({'vigencia_fin': '2026-11-22'}, 'vigencia_fin'),         # antes del inicio
            ({'vigencia_fin': '2027-11-24'}, 'vigencia_fin'),         # más de un año (366 días)
            ({'vigencia_inicio': 'mañana'}, 'vigencia_inicio'),
            ({'vigencia_fin': ''}, 'vigencia_fin'),
        ]
        for cambios, campo in casos:
            with self.subTest(cambios=cambios):
                self.assertTrue(self.error(self.crear(**cambios), campo))
        self.assertFalse(CodigoDescuento.objects.exists())
        # Un solo día (inicio = fin) sí se permite
        self.assertEqual(self.crear(vigencia_fin='2026-11-23').status_code, 302)

    def test_la_base_tambien_rechaza_una_vigencia_al_reves(self):
        from django.db import IntegrityError, transaction
        with self.assertRaises(IntegrityError), transaction.atomic():
            crear_codigo(self.luis.usuario, desde=5, hasta=1)


class ListaDeCodigosTests(PromocionesBase):

    def test_solo_ve_sus_codigos_con_estado_y_usos_sin_datos_de_pacientes(self):
        mio = crear_codigo(self.luis.usuario, 'MIO-ACEPTADO', creado_por=self.monica)
        crear_codigo(self.marta.usuario, 'MIO-PROPUESTO', estado=PROPUESTO, creado_por=self.monica)
        crear_codigo(self.marta.usuario, 'MIO-RECHAZADO', estado=RECHAZADO, creado_por=self.monica)
        crear_codigo(self.luis.usuario, 'DE-MARIO', creado_por=self.mario)
        for i, paciente in enumerate((self.ana, self.beto)):
            Cita.objects.create(paciente=paciente, especialista=self.luis.usuario,
                                fecha_hora=datetime(2026, 11, 30, 9 + i, tzinfo=MEXICO),
                                codigo=mio)
        html = self.todas_las_pestanas(self.monica, self.url_panel)
        self.assertIn('MIO-ACEPTADO', html)
        self.assertIn('MIO-PROPUESTO', html)
        self.assertIn('MIO-RECHAZADO', html)
        self.assertNotIn('DE-MARIO', html)
        self.assertIn('Usado en 2 citas', html)
        self.assertEqual(html.count('Usado en 0 citas'), 2)
        for estado in ('propuesto', 'aceptado', 'rechazado'):
            self.assertIn(f'class="estado-codigo estado-codigo-{estado}"', html)
        # Nunca quién lo usó ni cuándo
        for dato in ('Ana', 'López', 'Beto', 'Sánchez', '@correo-privado', '9:00'):
            self.assertNotIn(dato, html)

    def test_el_beneficio_se_muestra_como_texto(self):
        crear_codigo(self.luis.usuario, beneficio='<script>alert(1)</script>',
                     creado_por=self.monica)
        respuesta = self.ver(self.monica, self.url_panel, 'aceptados')
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        self.assertContains(respuesta, '&lt;script&gt;alert(1)&lt;/script&gt;')

    def test_vencido_se_marca_con_texto(self):
        crear_codigo(self.luis.usuario, desde=-30, hasta=-1, creado_por=self.monica)
        self.assertContains(self.ver(self.monica, self.url_panel, 'vencidos'),
                            '<span class="vigencia-codigo">Vencido</span>')


class MarketingNoVeDatosTests(PromocionesBase):
    """Marketing no ve chats, citas ni documentos (ni el panel de Soporte ni el admin)."""

    def test_no_entra_a_chats_citas_documentos_ni_paneles(self):
        conversacion = Conversacion.objects.create(paciente=self.ana,
                                                   especialista=self.luis.usuario)
        cita = Cita.objects.create(paciente=self.ana, especialista=self.luis.usuario,
                                   fecha_hora=datetime(2026, 11, 30, 9, tzinfo=MEXICO))
        solicitud = SolicitudVerificacion.objects.create(
            especialista=self.luis.usuario, numero_cedula='1234567',
            ruta_titulo='documentos/x.jpg', ruta_cedula='documentos/y.jpg')
        self.client.force_login(self.monica)
        casos = [
            (reverse('chat'), (403,)),
            (reverse('chat_conversacion', args=[conversacion.pk]), (403, 404)),
            (reverse('chat_nuevos', args=[conversacion.pk]), (403, 404)),
            (reverse('mis_citas'), (403,)),
            (reverse('citas_especialista'), (403,)),
            (reverse('calificar_cita', args=[cita.pk]), (403, 404)),
            (reverse('ver_documento', args=[solicitud.pk, 'titulo']), (404,)),
            (reverse('panel_soporte'), (403,)),
            (self.url_promos, (403,)),
            (reverse('mi_perfil'), (403,)),
        ]
        for url, codigos in casos:
            with self.subTest(url=url):
                self.assertIn(self.client.get(url).status_code, codigos)
        # El panel de administración no lo deja pasar (no es is_staff)
        self.assertEqual(self.client.get(reverse('admin:index')).status_code, 302)

    def test_no_puede_solicitar_citas(self):
        respuesta = self.confirmar(usuario=self.monica)
        self.assertRedirects(respuesta, reverse('agendar_cita', args=[self.luis.pk]),
                             fetch_redirect_response=False)
        self.assertFalse(Cita.objects.exists())


# ===== "Mis promociones" del especialista =====

class MisPromocionesTests(PromocionesBase):

    def setUp(self):
        super().setUp()
        self.propuesto = crear_codigo(self.luis.usuario, 'LUIS-PROPUESTO', estado=PROPUESTO)
        self.aceptado = crear_codigo(self.luis.usuario, 'LUIS-ACEPTADO')
        self.rechazado = crear_codigo(self.luis.usuario, 'LUIS-RECHAZADO', estado=RECHAZADO)
        self.vencido = crear_codigo(self.luis.usuario, 'LUIS-VENCIDO', estado=PROPUESTO,
                                    desde=-20, hasta=-1)
        self.de_marta = crear_codigo(self.marta.usuario, 'MARTA-PROPUESTO', estado=PROPUESTO)

    def url(self, codigo, accion):
        return reverse('responder_codigo', args=[codigo.pk, accion])

    def test_acceso(self):
        esperado = f"{reverse('entrar')}?next={self.url_promos}"
        self.assertRedirects(self.client.get(self.url_promos), esperado,
                             fetch_redirect_response=False)
        for usuario in (self.ana, self.monica, self.soporte, self.admin):
            with self.subTest(rol=usuario.rol):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.url_promos).status_code, codigo_negado(usuario, 403))

    def test_ya_no_es_proximamente(self):
        self.client.force_login(self.luis.usuario)
        respuesta = self.client.get(self.url_promos)
        self.assertNotContains(respuesta, 'Próximamente')
        self.assertContains(respuesta, '<h1>Mis promociones</h1>', html=True)
        # La opción del menú queda marcada
        self.assertContains(respuesta, f'href="{self.url_promos}" aria-current="page"')

    def test_ve_sus_propuestos_con_botones_y_sus_aceptados(self):
        Cita.objects.create(paciente=self.ana, especialista=self.luis.usuario,
                            fecha_hora=datetime(2026, 11, 30, 9, tzinfo=MEXICO),
                            codigo=self.aceptado)
        # La pestaña inicial es Propuestos: con Aceptar, Rechazar y Proponer cambios
        html = self.ver(self.luis.usuario, self.url_promos).content.decode()
        self.assertIn(f'action="{self.url(self.propuesto, "aceptar")}"', html)
        self.assertIn(f'action="{self.url(self.propuesto, "rechazar")}"', html)
        self.assertIn(f'href="{reverse("contraproponer_codigo", args=[self.propuesto.pk])}"',
                      html)
        self.assertNotIn('LUIS-ACEPTADO', html)
        # Los formularios llevan token CSRF
        self.assertEqual(html.count('name="csrfmiddlewaretoken"'), html.count('method="post"'))
        aceptados = self.ver(self.luis.usuario, self.url_promos, 'aceptados').content.decode()
        self.assertIn('LUIS-ACEPTADO', aceptados)
        self.assertIn('Usado en 1 cita<', aceptados)
        self.assertIn('Vigente', aceptados)
        self.assertNotIn(self.url(self.aceptado, 'aceptar'), aceptados)
        # El rechazado y el vencido tienen su pestaña; el de Marta no sale en ninguna
        todas = self.todas_las_pestanas(self.luis.usuario, self.url_promos)
        self.assertIn('LUIS-RECHAZADO', todas)
        self.assertIn('LUIS-VENCIDO', todas)
        self.assertNotIn('MARTA-PROPUESTO', todas)
        self.assertNotIn(self.url(self.vencido, 'aceptar'), todas)

    def test_aceptado_que_todavia_no_empieza_o_ya_vencio(self):
        crear_codigo(self.luis.usuario, 'LUIS-FUTURO', desde=10, hasta=40)
        crear_codigo(self.luis.usuario, 'LUIS-VIEJO', desde=-40, hasta=-10)
        self.assertContains(self.ver(self.luis.usuario, self.url_promos, 'aceptados'),
                            'Empieza el 3 de diciembre')
        vencidos = self.ver(self.luis.usuario, self.url_promos, 'vencidos')
        self.assertContains(vencidos, 'LUIS-VIEJO')
        self.assertContains(vencidos, '<span class="vigencia-codigo">Vencido</span>')

    def test_aceptar(self):
        self.client.force_login(self.luis.usuario)
        respuesta = self.client.post(self.url(self.propuesto, 'aceptar'))
        self.assertRedirects(respuesta, f'{self.url_promos}?pestana=aceptados',
                             fetch_redirect_response=False)
        self.propuesto.refresh_from_db()
        self.assertEqual(self.propuesto.estado, ACEPTADO)
        self.assertIsNotNone(self.propuesto.fecha_respuesta)
        self.assertContains(self.client.get(self.url_promos), 'Aceptaste el código LUIS-PROPUESTO')

    def test_rechazar(self):
        self.client.force_login(self.luis.usuario)
        self.client.post(self.url(self.propuesto, 'rechazar'))
        self.propuesto.refresh_from_db()
        self.assertEqual(self.propuesto.estado, RECHAZADO)
        # Ya no aparece en la lista (el mensaje de arriba sí lo nombra)
        self.assertNotContains(self.client.get(self.url_promos), f'id="codigo-{self.propuesto.pk}"')

    def test_solo_se_responde_una_vez(self):
        self.client.force_login(self.luis.usuario)
        self.client.post(self.url(self.propuesto, 'aceptar'))
        respuesta = self.client.post(self.url(self.propuesto, 'rechazar'), follow=True)
        self.assertContains(respuesta, 'Este código ya no se puede responder')
        self.propuesto.refresh_from_db()
        self.assertEqual(self.propuesto.estado, ACEPTADO)
        for codigo in (self.aceptado, self.rechazado):
            self.client.post(self.url(codigo, 'rechazar' if codigo == self.aceptado else 'aceptar'))
            estado_antes = codigo.estado
            codigo.refresh_from_db()
            self.assertEqual(codigo.estado, estado_antes)

    def test_vencido_no_se_puede_aceptar(self):
        self.client.force_login(self.luis.usuario)
        self.client.post(self.url(self.vencido, 'aceptar'))
        self.vencido.refresh_from_db()
        self.assertEqual(self.vencido.estado, PROPUESTO)

    def test_el_codigo_de_otro_especialista_da_404(self):
        self.client.force_login(self.luis.usuario)
        for accion in ('aceptar', 'rechazar'):
            with self.subTest(accion=accion):
                self.assertEqual(self.client.post(self.url(self.de_marta, accion)).status_code, 404)
        self.de_marta.refresh_from_db()
        self.assertEqual(self.de_marta.estado, PROPUESTO)

    def test_accion_desconocida_404_y_solo_post(self):
        self.client.force_login(self.luis.usuario)
        self.assertEqual(self.client.post(self.url(self.propuesto, 'borrar')).status_code, 404)
        self.assertEqual(self.client.get(self.url(self.propuesto, 'aceptar')).status_code, 405)
        self.propuesto.refresh_from_db()
        self.assertEqual(self.propuesto.estado, PROPUESTO)

    def test_otros_roles_y_visitantes_no_responden(self):
        url = self.url(self.propuesto, 'aceptar')
        self.assertRedirects(self.client.post(url), f"{reverse('entrar')}?next={self.url_promos}",
                             fetch_redirect_response=False)
        for usuario in (self.ana, self.monica, self.soporte, self.admin):
            with self.subTest(rol=usuario.rol):
                self.client.force_login(usuario)
                self.assertEqual(self.client.post(url).status_code, codigo_negado(usuario, 403))
        self.propuesto.refresh_from_db()
        self.assertEqual(self.propuesto.estado, PROPUESTO)


# ===== Código en "Confirmar cita" =====

class CodigoEnConfirmarCitaTests(PromocionesBase):

    def setUp(self):
        super().setUp()
        self.codigo = crear_codigo(self.luis.usuario, 'VERANO-2026')

    def test_la_pantalla_tiene_el_campo_opcional(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url_cita, {'perfil': self.luis.pk,
                                                    'fecha': '2026-11-30', 'hora': '09:00'})
        self.assertContains(respuesta, 'Código de descuento (opcional)')
        html = respuesta.content.decode()
        formulario = re.search(r'<form method="post" action="/citas/solicitar/">.*?</form>',
                               html, re.S).group(0)
        self.assertIn('name="codigo"', formulario)
        self.assertNotIn('required', re.search(r'<input[^>]*name="codigo"[^>]*>', html).group(0))
        self.assertIn('La app no cobra', html)

    def test_codigo_valido_se_guarda_en_la_cita(self):
        respuesta = self.confirmar(' verano-2026 ')
        self.assertRedirects(respuesta, reverse('mis_citas'), fetch_redirect_response=False)
        cita = Cita.objects.get()
        self.assertEqual(cita.codigo, self.codigo)
        mis_citas = self.client.get(reverse('mis_citas'))
        self.assertContains(mis_citas, 'Solicitud enviada con el código VERANO-2026 (15% de '
                                       'descuento en la primera consulta).')
        self.assertContains(mis_citas, '<strong>Código de descuento VERANO-2026:</strong> '
                                       '15% de descuento en la primera consulta')

    def test_el_especialista_ve_el_beneficio_en_la_cita(self):
        self.confirmar('VERANO-2026')
        self.client.force_login(self.luis.usuario)
        respuesta = self.client.get(reverse('citas_especialista'))
        self.assertContains(respuesta, 'Código de descuento VERANO-2026:')
        self.assertContains(respuesta, '15% de descuento en la primera consulta')

    def test_sin_codigo_la_cita_queda_sin_codigo(self):
        self.confirmar('   ')
        self.assertIsNone(Cita.objects.get().codigo)
        self.assertEqual(cache.get(promociones.clave_intentos(self.ana)), None)

    def test_codigos_que_no_valen(self):
        crear_codigo(self.marta.usuario, 'DE-MARTA')
        crear_codigo(self.luis.usuario, 'PROPUESTO-1', estado=PROPUESTO)
        crear_codigo(self.luis.usuario, 'RECHAZADO-1', estado=RECHAZADO)
        crear_codigo(self.luis.usuario, 'NO-EMPIEZA', desde=1, hasta=30)
        crear_codigo(self.luis.usuario, 'VENCIDO-1', desde=-30, hasta=-1)
        # Vigente hoy, pero termina antes de la cita (lunes 30)
        crear_codigo(self.luis.usuario, 'ACABA-ANTES', desde=0, hasta=6)
        casos = ['DE-MARTA', 'PROPUESTO-1', 'RECHAZADO-1', 'NO-EMPIEZA', 'VENCIDO-1',
                 'ACABA-ANTES', 'NO-EXISTE', 'ABC', 'X' * 50]
        for texto in casos:
            with self.subTest(codigo=texto):
                cache.clear()
                respuesta = self.confirmar(texto)
                # Se queda en Confirmar cita con el aviso (el mismo para todos los casos)
                self.assertEqual(respuesta.status_code, 200)
                self.assertTemplateUsed(respuesta, 'usuarios/confirmar_cita.html')
                self.assertEqual(respuesta.context['form'].errors['codigo'],
                                 [promociones.AVISO_NO_VALIDO])
                self.assertContains(respuesta, 'Ese código no es válido para esta cita.')
                # Conserva el horario elegido
                self.assertContains(respuesta, 'name="fecha" value="2026-11-30"')
        self.assertFalse(Cita.objects.exists())

    def test_vale_el_ultimo_dia_de_la_vigencia(self):
        crear_codigo(self.luis.usuario, 'HASTA-EL-30', desde=0, hasta=7)  # termina el 30
        self.confirmar('HASTA-EL-30')
        self.assertEqual(Cita.objects.get().codigo.codigo, 'HASTA-EL-30')

    def test_limite_de_intentos_por_cuenta(self):
        for _ in range(promociones.MAX_INTENTOS_FALLIDOS):
            self.assertEqual(self.confirmar('ADIVINA-1').status_code, 200)
        # Agotó los intentos: ni siquiera el código bueno se revisa
        respuesta = self.confirmar('VERANO-2026')
        self.assertEqual(respuesta.status_code, 429)
        self.assertEqual(respuesta.context['form'].errors['codigo'],
                         [promociones.AVISO_DEMASIADOS_INTENTOS])
        self.assertFalse(Cita.objects.exists())
        # Sin código sí puede confirmar
        self.assertEqual(self.confirmar('').status_code, 302)
        self.assertIsNone(Cita.objects.get().codigo)

    def test_el_limite_es_de_cada_cuenta_y_dura_una_hora(self):
        for _ in range(promociones.MAX_INTENTOS_FALLIDOS):
            self.confirmar('ADIVINA-1')
        self.assertTrue(promociones.intentos_agotados(self.ana))
        self.assertFalse(promociones.intentos_agotados(self.beto))
        self.assertEqual(self.confirmar('VERANO-2026', usuario=self.beto).status_code, 302)
        # El contador se crea con vencimiento de una hora
        with mock.patch('usuarios.promociones.cache.add', wraps=cache.add) as agregar:
            promociones.sumar_intento_fallido(self.beto)
        self.assertEqual(agregar.call_args.kwargs['timeout'], 3600)

    def test_un_codigo_valido_no_cuenta_como_intento(self):
        self.confirmar('VERANO-2026')
        self.assertIsNone(cache.get(promociones.clave_intentos(self.ana)))

    def test_se_revisa_otra_vez_dentro_de_la_transaccion(self):
        # agendar() no confía en la vista: con un código que no vale no guarda la cita
        with self.assertRaises(promociones.CodigoNoValido):
            citas.agendar(self.ana, self.luis, DIA_CITA, time(9), codigo='DE-NADIE')
        self.assertFalse(Cita.objects.exists())
        # Si el código cambia justo entre la revisión de la vista y la de agendar()
        with mock.patch('usuarios.views.revisar_codigo'):
            CodigoDescuento.objects.filter(pk=self.codigo.pk).update(estado=RECHAZADO)
            respuesta = self.confirmar('VERANO-2026')
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Cita.objects.exists())

    def test_sin_sesion_va_a_entrar(self):
        respuesta = self.client.post(self.url_cita, {
            'perfil': self.luis.pk, 'fecha': '2026-11-30', 'hora': '09:00',
            'codigo': 'VERANO-2026'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(respuesta['Location'].startswith(reverse('entrar')))
        self.assertFalse(Cita.objects.exists())

    def test_los_limites_de_citas_siguen_aplicando(self):
        self.confirmar('VERANO-2026')
        respuesta = self.confirmar('VERANO-2026', hora='10:00')
        self.assertRedirects(respuesta, reverse('agendar_cita', args=[self.luis.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(Cita.objects.count(), 1)


class UsosCuentanSoloCitasActivasTests(PromocionesBase):
    """"Usado en N citas" cuenta solo solicitadas, confirmadas y completadas."""

    def setUp(self):
        super().setUp()
        self.codigo = crear_codigo(self.luis.usuario, creado_por=self.monica)
        # Una cita en cada estado, cada una a una hora distinta
        for i, estado in enumerate(Cita.Estado.values):
            Cita.objects.create(paciente=self.ana, especialista=self.luis.usuario,
                                fecha_hora=datetime(2026, 11, 30, 9, tzinfo=MEXICO)
                                + timedelta(days=7 * i),
                                estado=estado, codigo=self.codigo)

    def test_contar_usos(self):
        self.assertEqual(promociones.ESTADOS_QUE_CUENTAN_USO,
                         (Cita.Estado.SOLICITADA, Cita.Estado.CONFIRMADA, Cita.Estado.COMPLETADA))
        anotado = CodigoDescuento.objects.annotate(usos=promociones.contar_usos()).get()
        self.assertEqual(anotado.usos, 3)  # sin la cancelada ni la rechazada

    def test_panel_de_marketing(self):
        self.assertContains(self.ver(self.monica, self.url_panel, 'aceptados'), 'Usado en 3 citas')

    def test_mis_promociones(self):
        self.assertContains(self.ver(self.luis.usuario, self.url_promos, 'aceptados'),
                            'Usado en 3 citas')

    def test_admin(self):
        self.client.force_login(self.admin)
        lista = self.client.get(reverse('admin:usuarios_codigodescuento_changelist'))
        self.assertContains(lista, '<td class="field-usos">3</td>', html=True)

    def test_al_cancelar_deja_de_contar(self):
        Cita.objects.filter(estado=Cita.Estado.SOLICITADA).update(estado=Cita.Estado.CANCELADA)
        self.assertContains(self.ver(self.monica, self.url_panel, 'aceptados'), 'Usado en 2 citas')


class ReprogramarConCodigoTests(PromocionesBase):
    """Cita de Ana el lunes 30 a las 9:00 con un código vigente hasta el domingo 6 de dic.
    Reprogramar dentro de la vigencia lo conserva; fuera, avisa antes y lo quita."""

    def setUp(self):
        super().setUp()
        self.codigo = crear_codigo(self.luis.usuario, desde=-1, hasta=13)  # hasta el 6 de dic
        self.cita = Cita.objects.create(
            paciente=self.ana, especialista=self.luis.usuario,
            fecha_hora=datetime(2026, 11, 30, 9, tzinfo=MEXICO), codigo=self.codigo)

    def url(self, lado):
        ruta = ('reprogramar_cita_confirmar' if lado == 'paciente'
                else 'reprogramar_cita_especialista_confirmar')
        return reverse(ruta, args=[self.cita.pk])

    def entrar(self, lado):
        self.client.force_login(self.ana if lado == 'paciente' else self.luis.usuario)

    def ver(self, lado, fecha, hora='09:00'):
        self.entrar(lado)
        return self.client.get(self.url(lado), {'fecha': fecha, 'hora': hora})

    def confirmar(self, lado, fecha, hora='09:00'):
        self.entrar(lado)
        return self.client.post(self.url(lado), {'fecha': fecha, 'hora': hora}, follow=True)

    def test_fuera_de_la_vigencia_avisa_antes_de_confirmar(self):
        for lado in ('paciente', 'especialista'):
            with self.subTest(lado=lado):
                respuesta = self.ver(lado, '2026-12-07')
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, 'id="aviso-codigo"')
                self.assertContains(respuesta, 'Se quitará el código de descuento VERANO-2026.')
                self.assertContains(respuesta, 'del 22 de noviembre de 2026 al 6 de diciembre '
                                               'de 2026')
                self.assertContains(respuesta, '15% de descuento en la primera consulta')
                # Solo es un aviso: todavía no cambia nada
                self.cita.refresh_from_db()
                self.assertEqual(self.cita.codigo, self.codigo)

    def test_dentro_de_la_vigencia_no_avisa(self):
        for lado, fecha, hora in (('paciente', '2026-11-30', '10:00'),
                                  ('especialista', '2026-11-30', '11:00')):
            with self.subTest(lado=lado):
                self.assertNotContains(self.ver(lado, fecha, hora), 'aviso-codigo')

    def test_paciente_confirma_fuera_de_la_vigencia_y_se_quita(self):
        respuesta = self.confirmar('paciente', '2026-12-07')
        self.assertContains(respuesta, 'Se quitó el código de descuento VERANO-2026 de la cita: '
                                       'la nueva fecha queda fuera de su vigencia.')
        self.cita.refresh_from_db()
        self.assertIsNone(self.cita.codigo)
        self.assertEqual(timezone.localtime(self.cita.fecha_hora).date(), date(2026, 12, 7))
        # Mis citas ya no muestra el beneficio, y el código deja de contar ese uso
        self.assertNotContains(respuesta, 'Código de descuento VERANO-2026:')
        self.assertEqual(CodigoDescuento.objects.annotate(
            usos=promociones.contar_usos()).get().usos, 0)

    def test_especialista_confirma_fuera_de_la_vigencia_y_se_quita(self):
        respuesta = self.confirmar('especialista', '2026-12-07')
        self.assertContains(respuesta, 'Se quitó el código de descuento VERANO-2026')
        self.cita.refresh_from_db()
        self.assertIsNone(self.cita.codigo)
        self.assertEqual(self.cita.estado, Cita.Estado.CONFIRMADA)

    def test_dentro_de_la_vigencia_se_conserva(self):
        respuesta = self.confirmar('paciente', '2026-11-30', '10:00')
        self.assertNotContains(respuesta, 'Se quitó el código')
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.codigo, self.codigo)
        self.assertContains(respuesta, 'Código de descuento VERANO-2026:')

    def test_el_ultimo_dia_de_la_vigencia_cuenta(self):
        CodigoDescuento.objects.filter(pk=self.codigo.pk).update(vigencia_fin=date(2026, 12, 7))
        self.assertNotContains(self.ver('paciente', '2026-12-07'), 'aviso-codigo')
        self.confirmar('paciente', '2026-12-07')
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.codigo, self.codigo)

    def test_sin_codigo_no_avisa_nada(self):
        Cita.objects.filter(pk=self.cita.pk).update(codigo=None)
        self.assertNotContains(self.ver('paciente', '2026-12-07'), 'aviso-codigo')
        self.assertNotContains(self.confirmar('paciente', '2026-12-07'), 'Se quitó el código')

    def test_la_regla_vive_en_reprogramar(self):
        cita = citas.reprogramar(self.cita, date(2026, 12, 7), time(9),
                                 Cita.ReprogramadaPor.PACIENTE)
        self.assertEqual(cita.codigo_quitado, self.codigo)
        self.assertIsNone(Cita.objects.get(pk=self.cita.pk).codigo)
        # Una segunda reprogramación ya no tiene código que quitar
        otra = citas.reprogramar(cita, date(2026, 12, 14), time(9),
                                 Cita.ReprogramadaPor.PACIENTE)
        self.assertIsNone(otra.codigo_quitado)

    def test_el_texto_legal_lo_explica(self):
        texto = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_TERMINOS)
        self.assertIn('el código se quita de la cita y su beneficio ya no aplica', texto)


# ===== Pestañas con conteo =====

class PestanasTests(PromocionesBase):
    """Cada código cae en una sola pestaña; las dos pantallas muestran el conteo."""

    def setUp(self):
        super().setUp()
        hecho = {'creado_por': self.monica}
        crear_codigo(self.luis.usuario, 'P-UNO-01', estado=PROPUESTO, **hecho)
        crear_codigo(self.luis.usuario, 'P-DOS-02', estado=PROPUESTO, **hecho)
        crear_codigo(self.luis.usuario, 'C-UNO-01', estado=CONTRAPROPUESTA, **hecho)
        crear_codigo(self.luis.usuario, 'A-UNO-01', **hecho)
        crear_codigo(self.luis.usuario, 'R-UNO-01', estado=RECHAZADO, **hecho)
        # Rechazado y vencido: va a Rechazados (no se cuenta dos veces)
        crear_codigo(self.luis.usuario, 'R-VIEJO-1', estado=RECHAZADO, desde=-9, hasta=-2, **hecho)
        crear_codigo(self.luis.usuario, 'V-ACEP-01', desde=-9, hasta=-2, **hecho)
        crear_codigo(self.luis.usuario, 'V-PROP-01', estado=PROPUESTO, desde=-9, hasta=-2, **hecho)
        self.esperado = {'propuestos': ['P-UNO-01', 'P-DOS-02'], 'contrapropuestas': ['C-UNO-01'],
                         'aceptados': ['A-UNO-01'], 'rechazados': ['R-UNO-01', 'R-VIEJO-1'],
                         'vencidos': ['V-ACEP-01', 'V-PROP-01']}

    def test_conteo_y_contenido_de_cada_pestana(self):
        for usuario, url in ((self.monica, self.url_panel), (self.luis.usuario, self.url_promos)):
            for pestana, codigos in self.esperado.items():
                with self.subTest(url=url, pestana=pestana):
                    html = self.ver(usuario, url, pestana).content.decode()
                    nav = re.search(r'<nav class="pestanas-codigos".*?</nav>', html, re.S).group(0)
                    for nombre, texto in promociones.PESTANAS:
                        cuenta = len(self.esperado[nombre])
                        self.assertIn(f'?pestana={nombre}#codigos"', nav)
                        self.assertIn(f'>{texto} ({cuenta})</a>', nav)
                    self.assertEqual(nav.count('aria-current="page"'), 1)
                    self.assertIn(f'?pestana={pestana}#codigos" aria-current="page"', nav)
                    for todos in self.esperado.values():
                        for codigo in todos:
                            self.assertEqual(codigo in html, codigo in codigos, codigo)

    def test_las_pestanas_llevan_al_ancla_y_no_suben_hasta_arriba(self):
        for usuario, url in ((self.monica, self.url_panel), (self.luis.usuario, self.url_promos)):
            with self.subTest(url=url):
                html = self.ver(usuario, url, 'vencidos').content.decode()
                # El ancla está en las propias pestañas, una sola vez
                self.assertEqual(html.count('id="codigos"'), 1)
                self.assertIn('<nav class="pestanas-codigos" id="codigos"', html)
                # Todos los enlaces de pestaña terminan en #codigos
                enlaces = re.findall(r'class="pestana-codigo" href="([^"]*)"', html)
                self.assertEqual(len(enlaces), len(promociones.PESTANAS))
                self.assertTrue(all(e.endswith('#codigos') for e in enlaces))

    def test_anterior_y_siguiente_tambien_llevan_el_ancla(self):
        for i in range(25):  # más de una página (20 por página)
            crear_codigo(self.luis.usuario, f'MUCHOS-{i:03d}', creado_por=self.monica)
        for usuario, url in ((self.monica, self.url_panel), (self.luis.usuario, self.url_promos)):
            with self.subTest(url=url):
                respuesta = self.ver(usuario, url, 'aceptados')
                self.assertContains(respuesta, 'pestana=aceptados&amp;pagina=2#codigos"')
                respuesta = self.client.get(url, {'pestana': 'aceptados', 'pagina': 2})
                self.assertContains(respuesta, 'pestana=aceptados&amp;pagina=1#codigos"')

    def test_el_buscador_no_cambia_su_paginacion(self):
        # El ancla es opcional en el include compartido: sin ancla, igual que antes
        from django.template.loader import render_to_string
        from django.core.paginator import Paginator
        html = render_to_string('includes/paginacion_resultados.html',
                                {'pagina': Paginator(list(range(30)), 10).get_page(2)})
        self.assertIn('pagina=1">Anterior', html)
        self.assertNotIn('#', html)

    def test_pestana_desconocida_muestra_la_inicial(self):
        for valor in ('', 'borrados', '<script>', 'propuestos"x'):
            with self.subTest(valor=valor):
                respuesta = self.ver(self.monica, self.url_panel, valor or None)
                self.assertEqual(respuesta.context['pestana'], 'propuestos')
                self.assertNotContains(respuesta, '<script>')

    def test_los_conteos_son_solo_de_lo_propio(self):
        crear_codigo(self.marta.usuario, 'DE-MARTA-1', estado=PROPUESTO, creado_por=self.mario)
        self.assertContains(self.ver(self.marta.usuario, self.url_promos), 'Propuestos (1)')
        self.assertContains(self.ver(self.mario, self.url_panel), 'Propuestos (1)')
        self.assertContains(self.ver(self.monica, self.url_panel), 'Propuestos (2)')


# ===== "Dirigido a" =====

class DirigidoATests(PromocionesBase):

    def test_marketing_lo_escribe_al_crear_y_es_opcional(self):
        self.client.force_login(self.monica)
        datos = datos_codigo(self.luis.usuario, dirigido_a='  Primera consulta ')
        self.assertEqual(self.client.post(self.url_panel, datos).status_code, 302)
        self.assertEqual(CodigoDescuento.objects.get().dirigido_a, 'Primera consulta')
        self.client.post(self.url_panel, datos_codigo(self.luis.usuario, codigo='SIN-DIRIGIDO'))
        self.assertEqual(CodigoDescuento.objects.get(codigo='SIN-DIRIGIDO').dirigido_a, '')
        # El historial guarda también "dirigido a" en la propuesta inicial
        self.assertEqual(PropuestaCodigo.objects.get(codigo__codigo='VERANO-2026').dirigido_a,
                         'Primera consulta')

    def test_maximo_80_caracteres(self):
        self.client.force_login(self.monica)
        respuesta = self.client.post(self.url_panel, datos_codigo(
            self.luis.usuario, dirigido_a='x' * (CodigoDescuento.MAX_DIRIGIDO + 1)))
        self.assertTrue(respuesta.context['form'].errors.get('dirigido_a'))
        self.assertFalse(CodigoDescuento.objects.exists())

    def test_se_muestra_en_el_codigo_escapado(self):
        CodigoDescuento.objects.create(
            especialista=self.luis.usuario, codigo='VERANO-2026', beneficio='10%',
            dirigido_a='<b>Adultos</b> mayores', vigencia_inicio=HOY, vigencia_fin=HOY + timedelta(30),
            estado=ACEPTADO, creado_por=self.monica)
        for usuario, url in ((self.monica, self.url_panel), (self.luis.usuario, self.url_promos)):
            with self.subTest(url=url):
                respuesta = self.ver(usuario, url, 'aceptados')
                self.assertContains(respuesta, '<strong>Dirigido a:</strong> &lt;b&gt;Adultos'
                                               '&lt;/b&gt; mayores')
                self.assertNotContains(respuesta, '<b>Adultos</b>')

    def test_se_muestra_en_la_cita(self):
        codigo = crear_codigo(self.luis.usuario)
        CodigoDescuento.objects.filter(pk=codigo.pk).update(dirigido_a='Primera consulta')
        self.confirmar('VERANO-2026')
        self.assertContains(self.client.get(reverse('mis_citas')), '(dirigido a: Primera consulta)')
        self.client.force_login(self.luis.usuario)
        self.assertContains(self.client.get(reverse('citas_especialista')),
                            '(dirigido a: Primera consulta)')


class AplicarCodigoTests(PromocionesBase):
    """Botón "Aplicar código" de Confirmar cita: muestra el beneficio y a quién va
    dirigido ANTES de confirmar, sin guardar la cita."""

    def setUp(self):
        super().setUp()
        self.codigo = crear_codigo(self.luis.usuario)
        CodigoDescuento.objects.filter(pk=self.codigo.pk).update(dirigido_a='Primera consulta')

    def aplicar(self, codigo):
        self.client.force_login(self.ana)
        return self.client.post(self.url_cita, {'perfil': self.luis.pk, 'fecha': '2026-11-30',
                                                'hora': '09:00', 'codigo': codigo,
                                                'accion': 'aplicar'})

    def test_el_boton_esta_antes_de_confirmar(self):
        self.client.force_login(self.ana)
        html = self.client.get(self.url_cita, {'perfil': self.luis.pk, 'fecha': '2026-11-30',
                                               'hora': '09:00'}).content.decode()
        aplicar = html.index('name="accion" value="aplicar"')
        self.assertLess(html.index('name="codigo"'), aplicar)
        self.assertLess(aplicar, html.index('>Confirmar cita</button>'))

    def test_codigo_valido_muestra_beneficio_y_dirigido_a_sin_guardar(self):
        respuesta = self.aplicar(' verano-2026 ')
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'id="codigo-aplicado"')
        self.assertContains(respuesta, '<strong>Código VERANO-2026:</strong> 15% de descuento')
        self.assertContains(respuesta, '<strong>Dirigido a:</strong> Primera consulta')
        self.assertContains(respuesta, 'value="VERANO-2026"')  # el campo conserva el código
        self.assertFalse(Cita.objects.exists())
        # Después, "Confirmar cita" lo guarda
        self.confirmar('VERANO-2026')
        self.assertEqual(Cita.objects.get().codigo, self.codigo)

    def test_codigo_no_valido_avisa_y_cuenta_el_intento(self):
        respuesta = self.aplicar('NO-EXISTE')
        self.assertEqual(respuesta.context['form'].errors['codigo'], [promociones.AVISO_NO_VALIDO])
        self.assertNotContains(respuesta, 'id="codigo-aplicado"')
        self.assertEqual(cache.get(promociones.clave_intentos(self.ana)), 1)
        for _ in range(promociones.MAX_INTENTOS_FALLIDOS - 1):
            self.aplicar('NO-EXISTE')
        self.assertEqual(self.aplicar('VERANO-2026').status_code, 429)
        self.assertFalse(Cita.objects.exists())

    def test_sin_codigo_pide_escribirlo(self):
        respuesta = self.aplicar('   ')
        self.assertEqual(respuesta.context['form'].errors['codigo'],
                         ['Escribe un código para aplicarlo.'])
        self.assertFalse(Cita.objects.exists())
        self.assertIsNone(cache.get(promociones.clave_intentos(self.ana)))


# ===== Negociación (contrapropuestas) =====

def datos_propuesta(**cambios):
    datos = {'beneficio': '20% de descuento en la primera consulta',
             'dirigido_a': 'Primera consulta', 'vigencia_inicio': '2026-11-25',
             'vigencia_fin': '2026-12-20', 'nota': 'Mejor solo para la primera consulta.'}
    datos.update(cambios)
    return datos


class NegociacionBase(PromocionesBase):
    """Mónica le propone VERANO-2026 a Luis (vigente del 23 de nov. al 23 de dic.)."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.monica)
        self.client.post(self.url_panel, datos_codigo(self.luis.usuario, vigencia_fin='2026-12-23'))
        self.codigo = CodigoDescuento.objects.get()
        self.url_contra = reverse('contraproponer_codigo', args=[self.codigo.pk])
        self.url_nueva = reverse('nueva_propuesta_codigo', args=[self.codigo.pk])

    def contraproponer(self, usuario=None, **cambios):
        self.client.force_login(usuario or self.luis.usuario)
        return self.client.post(self.url_contra, datos_propuesta(**cambios))

    def marketing(self, accion, usuario=None):
        self.client.force_login(usuario or self.monica)
        return self.client.post(reverse('responder_contrapropuesta', args=[self.codigo.pk, accion]))

    def refrescar(self):
        self.codigo.refresh_from_db()
        return self.codigo

    def pasos(self):
        return list(self.codigo.propuestas.values_list('tipo', flat=True))


class ContrapropuestaTests(NegociacionBase):

    def test_la_creacion_queda_en_el_historial(self):
        paso = self.codigo.propuestas.get()
        self.assertEqual((paso.tipo, paso.autor, paso.beneficio), (
            Tipo.CREADO, self.monica, '15% de descuento en la primera consulta'))

    def test_el_formulario_empieza_con_la_propuesta_actual(self):
        self.client.force_login(self.luis.usuario)
        respuesta = self.client.get(self.url_contra)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '<h1>Proponer cambios</h1>', html=True)
        self.assertContains(respuesta, 'value="15% de descuento en la primera consulta"')
        self.assertContains(respuesta, 'value="2026-12-23"')
        self.assertContains(respuesta, 'name="nota"')
        self.assertContains(respuesta, f'href="{self.url_promos}?pestana=propuestos#codigos"')

    def test_proponer_cambios(self):
        respuesta = self.contraproponer()
        self.assertRedirects(respuesta, f'{self.url_promos}?pestana=contrapropuestas',
                             fetch_redirect_response=False)
        codigo = self.refrescar()
        self.assertEqual(codigo.estado, CONTRAPROPUESTA)
        self.assertEqual(codigo.beneficio, '20% de descuento en la primera consulta')
        self.assertEqual(codigo.dirigido_a, 'Primera consulta')
        self.assertEqual((codigo.vigencia_inicio, codigo.vigencia_fin),
                         (date(2026, 11, 25), date(2026, 12, 20)))
        self.assertEqual(codigo.codigo, 'VERANO-2026')  # el código en sí no se negocia
        paso = codigo.propuestas.last()
        self.assertEqual((paso.tipo, paso.autor, paso.nota),
                         (Tipo.CONTRAPROPUESTA, self.luis.usuario,
                          'Mejor solo para la primera consulta.'))
        self.assertIn('Beneficio: antes "15% de descuento en la primera consulta", ahora '
                      '"20% de descuento en la primera consulta"', paso.cambios)
        self.assertIn('Dirigido a: antes "(sin especificar)", ahora "Primera consulta"',
                      paso.cambios)
        self.assertIn('Vigente desde: antes "23 de noviembre de 2026", ahora '
                      '"25 de noviembre de 2026"', paso.cambios)
        self.assertEqual(len(paso.cambios.splitlines()), 4)

    def test_los_dos_ven_la_contrapropuesta_con_su_nota(self):
        self.contraproponer()
        for usuario, url in ((self.monica, self.url_panel), (self.luis.usuario, self.url_promos)):
            with self.subTest(url=url):
                respuesta = self.ver(usuario, url, 'contrapropuestas')
                self.assertContains(respuesta, 'Cambios que propuso el especialista')
                self.assertContains(respuesta, 'Nota: Mejor solo para la primera consulta.')
                self.assertContains(respuesta, 'estado-codigo-contrapropuesta')
                self.assertContains(respuesta, 'Historial de la negociación (2)')
                self.assertContains(respuesta, 'Contrapropuesta del especialista')
        self.assertContains(self.ver(self.luis.usuario, self.url_promos, 'contrapropuestas'),
                            'Esperando la respuesta de Marketing.')

    def test_sin_cambios_da_error(self):
        respuesta = self.contraproponer(
            beneficio='15% de descuento en la primera consulta', dirigido_a='',
            vigencia_inicio='2026-11-23', vigencia_fin='2026-12-23', nota='Solo una nota')
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'No cambiaste nada.')
        self.assertEqual(self.refrescar().estado, PROPUESTO)

    def test_reglas_de_fechas(self):
        malos = [
            ({'vigencia_inicio': '2026-11-22'}, 'vigencia_inicio'),            # ayer
            ({'vigencia_fin': '2026-11-24'}, 'vigencia_fin'),                  # antes del inicio
            ({'vigencia_inicio': '2026-11-23', 'vigencia_fin': '2027-11-24'}, 'vigencia_fin'),
            ({'vigencia_inicio': 'no-es-fecha'}, 'vigencia_inicio'),
            ({'vigencia_fin': ''}, 'vigencia_fin'),
        ]
        for cambios, campo in malos:
            with self.subTest(cambios=cambios):
                respuesta = self.contraproponer(**cambios)
                self.assertTrue(respuesta.context['form'].errors.get(campo))
        self.assertEqual(self.refrescar().estado, PROPUESTO)
        self.assertEqual(self.pasos(), [Tipo.CREADO])

    def test_puede_empezar_tan_lejos_como_quiera(self):
        # Sin límite de qué tan lejos empieza; solo dura máximo un año
        self.contraproponer(vigencia_inicio='2029-06-01', vigencia_fin='2030-05-31')
        self.assertEqual(self.refrescar().vigencia_inicio, date(2029, 6, 1))
        self.assertEqual(self.codigo.estado, CONTRAPROPUESTA)

    def test_un_solo_dia_y_un_anio_justo_se_permiten(self):
        self.contraproponer(vigencia_inicio='2026-11-23', vigencia_fin='2027-11-23')
        self.assertEqual(self.refrescar().estado, CONTRAPROPUESTA)

    def test_nota_maximo_300_y_texto_escapado(self):
        respuesta = self.contraproponer(nota='x' * (PropuestaCodigo.MAX_NOTA + 1))
        self.assertTrue(respuesta.context['form'].errors.get('nota'))
        self.assertEqual(self.refrescar().estado, PROPUESTO)
        self.contraproponer(nota='<script>alert(1)</script>', beneficio='<i>20%</i>')
        for usuario, url in ((self.monica, self.url_panel), (self.luis.usuario, self.url_promos)):
            with self.subTest(url=url):
                respuesta = self.ver(usuario, url, 'contrapropuestas')
                self.assertNotContains(respuesta, '<script>alert(1)</script>')
                self.assertNotContains(respuesta, '<i>20%</i>')
                self.assertContains(respuesta, 'Nota: &lt;script&gt;alert(1)&lt;/script&gt;')
                self.assertContains(respuesta, '&lt;i&gt;20%&lt;/i&gt;')

    def test_solo_el_especialista_dueno(self):
        self.client.force_login(self.marta.usuario)
        self.assertEqual(self.client.get(self.url_contra).status_code, 404)
        self.assertEqual(self.client.post(self.url_contra, datos_propuesta()).status_code, 404)
        for usuario in (self.ana, self.monica, self.soporte, self.admin):
            with self.subTest(rol=usuario.rol):
                self.assertEqual(self.contraproponer(usuario).status_code, codigo_negado(usuario, 403))
        self.client.logout()
        respuesta = self.client.post(self.url_contra, datos_propuesta())
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next={self.url_contra}",
                             fetch_redirect_response=False)
        self.assertEqual(self.refrescar().estado, PROPUESTO)

    def test_no_se_contrapropone_dos_veces_seguidas(self):
        self.contraproponer()
        respuesta = self.contraproponer(beneficio='Otra cosa distinta')
        self.assertRedirects(respuesta, self.url_promos, fetch_redirect_response=False)
        self.assertEqual(self.refrescar().beneficio, '20% de descuento en la primera consulta')
        self.assertEqual(self.pasos(), [Tipo.CREADO, Tipo.CONTRAPROPUESTA])

    def test_vencido_no_se_negocia(self):
        CodigoDescuento.objects.filter(pk=self.codigo.pk).update(
            vigencia_inicio=HOY - timedelta(10), vigencia_fin=HOY - timedelta(1))
        self.contraproponer()
        self.assertEqual(self.refrescar().estado, PROPUESTO)
        self.assertNotContains(self.ver(self.luis.usuario, self.url_promos, 'vencidos'),
                               self.url_contra)


class RespuestaDeMarketingTests(NegociacionBase):

    def setUp(self):
        super().setUp()
        self.contraproponer()

    def test_aceptar_cambios_deja_el_codigo_aceptado_con_esos_terminos(self):
        respuesta = self.marketing('aceptar')
        self.assertRedirects(respuesta, f'{self.url_panel}?pestana=aceptados',
                             fetch_redirect_response=False)
        codigo = self.refrescar()
        self.assertEqual(codigo.estado, ACEPTADO)
        self.assertEqual(codigo.beneficio, '20% de descuento en la primera consulta')
        self.assertEqual(codigo.dirigido_a, 'Primera consulta')
        self.assertEqual(codigo.vigencia_fin, date(2026, 12, 20))
        self.assertIsNotNone(codigo.fecha_respuesta)
        self.assertEqual(self.pasos(), [Tipo.CREADO, Tipo.CONTRAPROPUESTA, Tipo.ACEPTADO])
        self.assertEqual(codigo.propuestas.last().autor, self.monica)
        # Su vigencia nueva empieza el 25: hoy (23) todavía no vale (regla 3)...
        with self.assertRaises(promociones.CodigoNoValido):
            promociones.codigo_valido('VERANO-2026', self.luis.usuario, DIA_CITA)
        # ...y desde el 25 sí, para la cita del 30
        with mock.patch('django.utils.timezone.localdate', return_value=date(2026, 11, 25)):
            self.assertEqual(
                promociones.codigo_valido('VERANO-2026', self.luis.usuario, DIA_CITA), codigo)

    def test_rechazar(self):
        self.marketing('rechazar')
        self.assertEqual(self.refrescar().estado, RECHAZADO)
        self.assertEqual(self.pasos()[-1], Tipo.RECHAZADO)

    def test_enviar_otra_propuesta_vuelve_a_propuesto(self):
        self.client.force_login(self.monica)
        formulario = self.client.get(self.url_nueva)
        self.assertContains(formulario, '<h1>Enviar otra propuesta</h1>', html=True)
        # Empieza con los términos de la contrapropuesta
        self.assertContains(formulario, 'value="20% de descuento en la primera consulta"')
        respuesta = self.client.post(self.url_nueva, datos_propuesta(
            beneficio='18% de descuento en la primera consulta', nota='Podemos dar 18%.'))
        self.assertRedirects(respuesta, f'{self.url_panel}?pestana=propuestos',
                             fetch_redirect_response=False)
        codigo = self.refrescar()
        self.assertEqual(codigo.estado, PROPUESTO)
        self.assertEqual(codigo.beneficio, '18% de descuento en la primera consulta')
        paso = codigo.propuestas.last()
        self.assertEqual((paso.tipo, paso.autor, paso.nota),
                         (Tipo.NUEVA_PROPUESTA, self.monica, 'Podemos dar 18%.'))
        self.assertEqual(paso.cambios.splitlines(), [
            'Beneficio: antes "20% de descuento en la primera consulta", ahora '
            '"18% de descuento en la primera consulta"'])
        # El especialista la ve y puede volver a responder (aceptar, rechazar o proponer)
        html = self.ver(self.luis.usuario, self.url_promos).content.decode()
        self.assertIn('Cambios de la nueva propuesta de Marketing', html)
        self.assertIn('Nota: Podemos dar 18%.', html)
        self.assertIn(self.url_contra, html)
        self.client.force_login(self.luis.usuario)
        self.client.post(reverse('responder_codigo', args=[self.codigo.pk, 'aceptar']))
        self.assertEqual(self.refrescar().estado, ACEPTADO)
        self.assertEqual(self.pasos(), [Tipo.CREADO, Tipo.CONTRAPROPUESTA, Tipo.NUEVA_PROPUESTA,
                                        Tipo.ACEPTADO])

    def test_la_nueva_propuesta_sigue_las_reglas_de_fechas(self):
        self.client.force_login(self.monica)
        for cambios in ({'vigencia_inicio': '2026-11-01'}, {'vigencia_fin': '2026-11-24'},
                        {'vigencia_inicio': '2026-11-23', 'vigencia_fin': '2027-12-01'}):
            with self.subTest(cambios=cambios):
                respuesta = self.client.post(self.url_nueva, datos_propuesta(
                    beneficio='Otro beneficio', **cambios))
                self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(self.refrescar().estado, CONTRAPROPUESTA)

    def test_botones_de_marketing_solo_en_contrapropuestas(self):
        html = self.ver(self.monica, self.url_panel, 'contrapropuestas').content.decode()
        for accion in ('aceptar', 'rechazar'):
            self.assertIn(f'action="{reverse("responder_contrapropuesta", args=[self.codigo.pk, accion])}"',
                          html)
        self.assertIn(f'href="{self.url_nueva}"', html)
        self.assertIn('Aceptar cambios', html)

    def test_solo_la_cuenta_de_marketing_que_lo_creo(self):
        for accion in ('aceptar', 'rechazar'):
            self.assertEqual(self.marketing(accion, self.mario).status_code, 404)
        self.client.force_login(self.mario)
        self.assertEqual(self.client.get(self.url_nueva).status_code, 404)
        self.assertEqual(self.client.post(self.url_nueva, datos_propuesta(beneficio='x y z'))
                         .status_code, 404)
        for usuario in (self.luis.usuario, self.ana, self.soporte, self.admin):
            with self.subTest(rol=usuario.rol):
                self.assertEqual(self.marketing('aceptar', usuario).status_code, codigo_negado(usuario, 403))
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.url_nueva).status_code, codigo_negado(usuario, 403))
        self.assertEqual(self.refrescar().estado, CONTRAPROPUESTA)

    def test_accion_desconocida_y_solo_post(self):
        self.assertEqual(self.marketing('borrar').status_code, 404)
        self.client.force_login(self.monica)
        url = reverse('responder_contrapropuesta', args=[self.codigo.pk, 'aceptar'])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.refrescar().estado, CONTRAPROPUESTA)

    def test_marketing_no_responde_un_codigo_propuesto(self):
        CodigoDescuento.objects.filter(pk=self.codigo.pk).update(estado=PROPUESTO)
        respuesta = self.marketing('aceptar')
        self.assertRedirects(respuesta, self.url_panel, fetch_redirect_response=False)
        self.assertEqual(self.refrescar().estado, PROPUESTO)
        self.client.force_login(self.monica)
        self.assertRedirects(self.client.get(self.url_nueva), self.url_panel,
                             fetch_redirect_response=False)


class CodigoCerradoNoSeNegociaTests(NegociacionBase):
    """Un código aceptado o rechazado ya no se negocia, por ningún lado."""

    def test_aceptado_o_rechazado(self):
        for estado in (ACEPTADO, RECHAZADO):
            with self.subTest(estado=estado):
                CodigoDescuento.objects.filter(pk=self.codigo.pk).update(estado=estado)
                antes = self.pasos()
                self.client.force_login(self.luis.usuario)
                self.assertRedirects(self.client.get(self.url_contra), self.url_promos,
                                     fetch_redirect_response=False)
                self.contraproponer()
                self.client.post(reverse('responder_codigo', args=[self.codigo.pk, 'rechazar']))
                self.marketing('aceptar')
                self.marketing('rechazar')
                self.client.force_login(self.monica)
                self.client.post(self.url_nueva, datos_propuesta(beneficio='Algo nuevo'))
                codigo = self.refrescar()
                self.assertEqual(codigo.estado, estado)
                self.assertEqual(codigo.beneficio, '15% de descuento en la primera consulta')
                self.assertEqual(self.pasos(), antes)
                html = self.todas_las_pestanas(self.luis.usuario, self.url_promos)
                self.assertNotIn(self.url_contra, html)
                html = self.todas_las_pestanas(self.monica, self.url_panel)
                self.assertNotIn(self.url_nueva, html)

    def test_funciones_de_promociones_tambien_lo_impiden(self):
        CodigoDescuento.objects.filter(pk=self.codigo.pk).update(estado=ACEPTADO)
        terminos = dict(self.codigo.terminos(), beneficio='Otro')
        with self.assertRaises(promociones.NoSePuedeNegociar):
            promociones.contraproponer(self.codigo, self.luis.usuario, terminos, '', HOY)
        with self.assertRaises(promociones.NoSePuedeNegociar):
            promociones.nueva_propuesta(self.codigo, self.monica, terminos, '', HOY)
        with self.assertRaises(promociones.NoSePuedeNegociar):
            promociones.responder_contrapropuesta(self.codigo, self.monica, True, HOY)


class QuienVeLaNegociacionTests(NegociacionBase):
    """Solo el especialista dueño y la cuenta de Marketing que creó el código."""

    def setUp(self):
        super().setUp()
        self.contraproponer(nota='Nota privada de la negociación')

    def test_otros_no_ven_el_historial_ni_la_nota(self):
        for usuario, url in ((self.marta.usuario, self.url_promos), (self.mario, self.url_panel)):
            with self.subTest(usuario=usuario.username):
                # Navegador nuevo: sin los avisos de otras sesiones de esta prueba
                self.client = self.client_class()
                html = self.todas_las_pestanas(usuario, url)
                self.assertNotIn('VERANO-2026', html)
                self.assertNotIn('Nota privada', html)
        # Otros roles ni siquiera entran a esas pantallas
        for usuario in (self.ana, self.soporte, self.admin):
            for url in (self.url_promos, self.url_panel):
                with self.subTest(rol=usuario.rol, url=url):
                    self.assertEqual(self.ver(usuario, url).status_code, codigo_negado(usuario, 403))

    def test_el_administrador_ve_el_historial_en_solo_lectura(self):
        from django.contrib import admin as admin_django
        from .admin import PropuestaCodigoInline
        self.client.force_login(self.admin)
        url = reverse('admin:usuarios_codigodescuento_change', args=[self.codigo.pk])
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Propuesta inicial de Marketing')
        self.assertContains(respuesta, 'Contrapropuesta del especialista')
        self.assertContains(respuesta, 'Nota privada de la negociación')
        # Sin campos para escribir ni casillas para borrar pasos
        self.assertNotContains(respuesta, 'name="propuestas-0-nota"')
        self.assertNotContains(respuesta, 'propuestas-0-DELETE')
        inline = PropuestaCodigoInline(CodigoDescuento, admin_django.site)
        self.assertFalse(inline.has_add_permission(None))
        self.assertFalse(inline.has_change_permission(None))
        self.assertFalse(inline.has_delete_permission(None))
        self.assertEqual(set(inline.readonly_fields), set(inline.fields))
        # Un POST al panel no cambia el historial
        antes = list(PropuestaCodigo.objects.values_list('pk', 'nota'))
        self.client.post(url, {'propuestas-TOTAL_FORMS': '1', 'propuestas-INITIAL_FORMS': '1',
                               'propuestas-0-nota': 'Cambiada'})
        self.assertEqual(list(PropuestaCodigo.objects.values_list('pk', 'nota')), antes)
        # No hay una lista suelta del historial en el panel
        self.assertFalse(admin_django.site.is_registered(PropuestaCodigo))

    def test_el_historial_del_panel_va_escapado(self):
        self.client.force_login(self.luis.usuario)
        PropuestaCodigo.objects.filter(codigo=self.codigo).update(nota='<script>x()</script>')
        self.client.force_login(self.admin)
        respuesta = self.client.get(
            reverse('admin:usuarios_codigodescuento_change', args=[self.codigo.pk]))
        self.assertNotContains(respuesta, '<script>x()</script>')
        self.assertContains(respuesta, '&lt;script&gt;x()&lt;/script&gt;')

    def test_staff_sin_superusuario_ni_permiso_no_lo_ve(self):
        empleado = crear_usuario('empleado', 'Emi', 'Staff', Usuario.Rol.SOPORTE, is_staff=True)
        self.client.force_login(empleado)
        respuesta = self.client.get(
            reverse('admin:usuarios_codigodescuento_change', args=[self.codigo.pk]))
        self.assertIn(respuesta.status_code, (302, 403))

    def test_no_es_un_chat_ni_devuelve_json(self):
        for usuario, url in ((self.luis.usuario, self.url_promos), (self.monica, self.url_panel)):
            respuesta = self.ver(usuario, url, 'contrapropuestas')
            self.assertTrue(respuesta['Content-Type'].startswith('text/html'))
        self.assertFalse(Conversacion.objects.exists())

    def test_si_se_borra_la_cuenta_del_especialista_se_borra_el_historial(self):
        self.luis.usuario.delete()
        self.assertFalse(PropuestaCodigo.objects.exists())

    def test_si_se_borra_la_cuenta_de_marketing_el_paso_queda_sin_autor(self):
        self.monica.delete()
        paso = PropuestaCodigo.objects.get(tipo=Tipo.CREADO)
        self.assertIsNone(paso.autor)
        html = self.ver(self.luis.usuario, self.url_promos, 'contrapropuestas').content.decode()
        self.assertIn('Cuenta eliminada', html)


class TextosLegalesNegociacionTests(TestCase):

    def test_terminos_y_privacidad(self):
        terminos = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_TERMINOS)
        self.assertIn('proponer cambios al beneficio, a la vigencia o a quién va dirigido', terminos)
        self.assertIn('Un código aceptado o rechazado ya no se negocia', terminos)
        self.assertIn('solo ven el especialista y la cuenta de Marketing que creó el código',
                      terminos)
        self.assertIn('el Administrador de Physio puede consultarlo, sin cambiarlo, para moderar',
                      terminos)
        privacidad = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_PRIVACIDAD)
        self.assertIn('De su negociación: cada paso', privacidad)
        self.assertIn('El historial de la negociación de un código, con sus notas, solo lo ven',
                      privacidad)
        self.assertIn('el Administrador puede consultarlo en modo de solo lectura', privacidad)


class ModeloCodigoTests(PromocionesBase):

    def test_normalizar(self):
        self.assertEqual(promociones.normalizar_codigo(' verano 2026 '), 'VERANO2026')
        self.assertEqual(promociones.normalizar_codigo(None), '')

    def test_responder_cambia_una_sola_vez(self):
        codigo = crear_codigo(self.luis.usuario, estado=PROPUESTO)
        self.assertTrue(codigo.responder(True, HOY))
        self.assertFalse(codigo.responder(False, HOY))
        codigo.refresh_from_db()
        self.assertEqual(codigo.estado, ACEPTADO)

    def test_si_se_borra_la_cuenta_del_especialista_se_borran_sus_codigos(self):
        crear_codigo(self.luis.usuario, creado_por=self.monica)
        self.luis.usuario.delete()
        self.assertFalse(CodigoDescuento.objects.exists())

    def test_si_se_borra_la_cuenta_de_marketing_el_codigo_se_queda(self):
        codigo = crear_codigo(self.luis.usuario, creado_por=self.monica)
        self.monica.delete()
        codigo.refresh_from_db()
        self.assertIsNone(codigo.creado_por)


class AdminCodigosTests(PromocionesBase):

    def test_el_administrador_solo_los_consulta(self):
        crear_codigo(self.luis.usuario, creado_por=self.monica)
        self.client.force_login(self.admin)
        lista = self.client.get(reverse('admin:usuarios_codigodescuento_changelist'))
        self.assertContains(lista, 'VERANO-2026')
        admin_codigos = CodigoDescuentoAdmin(CodigoDescuento, None)
        self.assertFalse(admin_codigos.has_add_permission(None))
        self.assertFalse(admin_codigos.has_change_permission(None))
        self.assertFalse(admin_codigos.has_delete_permission(None))

    def test_el_administrador_puede_eliminar_la_cuenta_de_un_especialista_con_codigos(self):
        crear_codigo(self.luis.usuario)
        self.client.force_login(self.admin)
        url = reverse('admin:usuarios_usuario_delete', args=[self.luis.usuario.pk])
        respuesta = self.client.post(url, {'post': 'yes'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(Usuario.objects.filter(pk=self.luis.usuario.pk).exists())
        self.assertFalse(CodigoDescuento.objects.exists())


# ===== Textos legales y datos de ejemplo =====

class TextosLegalesPromocionesTests(TestCase):

    def texto(self, clausulas):
        return ' '.join(' '.join((c.titulo,) + c.parrafos) for c in clausulas)

    def test_terminos_describen_las_reglas_reales(self):
        texto = self.texto(legal.CLAUSULAS_TERMINOS)
        self.assertIn('Códigos de descuento:', texto)
        self.assertIn('si él lo aceptó', texto)
        self.assertIn('la fecha de la cita está dentro de su vigencia', texto)
        self.assertIn(f'después de {promociones.MAX_INTENTOS_FALLIDOS} códigos no válidos', texto)
        self.assertIn('Physio no cobra ni procesa pagos', texto)

    def test_privacidad_dice_que_ve_marketing(self):
        texto = self.texto(legal.CLAUSULAS_PRIVACIDAD)
        self.assertIn('De los códigos de descuento:', texto)
        self.assertIn('no ve pacientes, citas, chats ni documentos de verificación', texto)
        self.assertIn('nunca quién lo usó', texto)
        self.assertIn('códigos de descuento no válidos por hora', texto)


class DatosEjemploPromocionesTests(TestCase):

    @override_settings(DEBUG=True)
    def test_crea_marketing_y_codigos_sin_duplicar(self):
        for _ in range(2):  # correrlo dos veces no duplica
            call_command('datos_ejemplo', stdout=StringIO())
        marketing = Usuario.objects.get(username='ejemplo_marketing')
        self.assertEqual(marketing.rol, Usuario.Rol.MARKETING)
        self.assertFalse(marketing.is_staff)
        codigos = CodigoDescuento.objects.all()
        self.assertEqual(codigos.count(), 5)
        self.assertTrue(all(c.creado_por == marketing for c in codigos))
        self.assertEqual({c.estado for c in codigos},
                         {PROPUESTO, CONTRAPROPUESTA, ACEPTADO, RECHAZADO})
        # Cada código tiene su historial, sin duplicarse al correrlo otra vez
        for codigo in codigos:
            with self.subTest(codigo=codigo.codigo):
                pasos = list(codigo.propuestas.values_list('tipo', flat=True))
                self.assertEqual(pasos[0], PropuestaCodigo.Tipo.CREADO)
                self.assertEqual(pasos.count(PropuestaCodigo.Tipo.CREADO), 1)
        carlos = codigos.get(codigo='CARLOS-VALORACION')
        self.assertEqual(carlos.dirigido_a, 'Primera consulta')
        self.assertTrue(carlos.cambio_pendiente.nota)
        self.assertTrue(codigos.exclude(dirigido_a='').exists())
        hoy = timezone.localdate()
        self.assertTrue(codigos.filter(estado=ACEPTADO, vigencia_fin__lt=hoy).exists())
        # Todos son de especialistas verificados
        self.assertFalse(codigos.exclude(
            especialista__perfil_especialista__estado_verificacion=VERIFICADO).exists())
        cita = Cita.objects.get(paciente__username='ejemplo_ana',
                                especialista__username='ejemplo_laura',
                                estado=Cita.Estado.SOLICITADA)
        self.assertEqual(cita.codigo.codigo, 'LAURA-INVIERNO')
        self.assertTrue(cita.codigo.vigente(hoy))
        self.assertLessEqual(timezone.localtime(cita.fecha_hora).date(), cita.codigo.vigencia_fin)

    @override_settings(DEBUG=True)
    def test_borrar_quita_tambien_los_codigos(self):
        call_command('datos_ejemplo', stdout=StringIO())
        call_command('datos_ejemplo', '--borrar', stdout=StringIO())
        self.assertFalse(CodigoDescuento.objects.exists())
        self.assertFalse(Usuario.objects.filter(username='ejemplo_marketing').exists())
