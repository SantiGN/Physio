"""Pruebas de las acciones del administrador sobre un reporte de usuario escalado.

Ocultar perfil, suspender cuenta, quitar foto y no hacer nada (usuarios/moderacion.py),
con permisos, CSRF, motivo obligatorio, correo, avisos y reversión.

Correr solo estas: python manage.py test usuarios.tests_admin_acciones --noinput
"""
import os
from datetime import datetime
from io import StringIO
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.admin.models import LogEntry
from django.core import mail
from django.core.management import call_command
from django.forms import MultiWidget
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from . import legal, moderacion
from .models import (
    AccionModeracion, Cita, Incidencia, Notificacion, PerfilEspecialista, Usuario,
)
from .tests import CarpetaTemporalMixin, imagen_en_memoria
from .views import perfiles_publicos

CONTRASENA = 'Fisio-2026-segura'
MEXICO = ZoneInfo('America/Mexico_City')
AHORA = datetime(2026, 11, 23, 10, 30, tzinfo=MEXICO)  # lunes
Accion = AccionModeracion.Accion
Estado = Incidencia.Estado
Tipo = Notificacion.Tipo
MOTIVO = 'La foto de perfil muestra a otra persona y tiene texto de publicidad.'


def crear_usuario(usuario, nombre, apellido, rol=Usuario.Rol.PACIENTE, **extra):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=rol, **extra)


def crear_especialista(usuario, nombre, apellido):
    doctor = crear_usuario(usuario, nombre, apellido, Usuario.Rol.DOCTOR)
    perfil = PerfilEspecialista.objects.create(
        usuario=doctor, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
        municipio='Zapopan', estado='Jalisco', direccion='Calle 1',
        estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)
    return perfil


def datos_del_formulario(formulario):
    """Lo que el navegador mandaría al guardar el formulario de Usuarios tal como está."""
    datos = {}
    for nombre, campo in formulario.fields.items():
        valor = formulario[nombre].value()
        if isinstance(campo.widget, MultiWidget):
            for numero, parte in enumerate(campo.widget.decompress(valor)):
                datos[f'{nombre}_{numero}'] = '' if parte is None else parte
        elif valor not in (None, '', False, [], ()):
            datos[nombre] = 'on' if valor is True else valor
    return datos


class AccionesBase(CarpetaTemporalMixin, TestCase):
    """Ana (paciente que reportó), Luis (especialista reportado, con foto), Beto (otro
    paciente), Soporte, una administradora y un reporte ESCALADO por Soporte."""

    def setUp(self):
        parche = mock.patch('usuarios.agenda.ahora_local', return_value=AHORA)
        parche.start()
        self.addCleanup(parche.stop)
        self.admin = crear_usuario('jefa', 'Jefa', 'Admin', Usuario.Rol.ADMIN,
                                   is_staff=True, is_superuser=True)
        self.soporte = crear_usuario('soporte1', 'Sofía', 'Soporte', Usuario.Rol.SOPORTE)
        self.ana = crear_usuario('ana', 'Ana', 'López')
        self.beto = crear_usuario('beto', 'Beto', 'Ríos')
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')
        self.luis = self.perfil.usuario
        self.perfil.foto.save('foto.jpg', imagen_en_memoria(), save=True)
        self.reporte = self.crear_reporte()

    def crear_reporte(self, **extra):
        datos = dict(
            tipo=Incidencia.Tipo.REPORTE_USUARIO, reportante=self.ana,
            correo_contacto=self.ana.email, usuario_reportado=self.luis,
            motivo_reporte=Incidencia.MotivoReporte.PERFIL_FALSO,
            origen_reporte=Incidencia.OrigenReporte.PERFIL, estado=Estado.ESCALADA,
            escalada_por=self.soporte, descripcion='Su foto no es de la persona.')
        datos.update(extra)
        return Incidencia.objects.create(**datos)

    def url(self, clave, reporte=None):
        return reverse('admin:usuarios_incidencia_accion',
                       args=[(reporte or self.reporte).pk, clave])

    def url_reporte(self, reporte=None):
        return reverse('admin:usuarios_incidencia_change', args=[(reporte or self.reporte).pk])

    def actuar(self, clave, motivo=MOTIVO, reporte=None, usuario=None, **extra):
        self.client.force_login(usuario or self.admin)
        return self.client.post(self.url(clave, reporte), {'motivo': motivo, **extra})

    def mensajes(self, respuesta):
        return [str(m) for m in self.client.get(respuesta.url).context['messages']]

    def avisos(self, usuario, tipo=None):
        consulta = Notificacion.objects.filter(usuario=usuario)
        return consulta.filter(tipo=tipo) if tipo else consulta

    def recargar(self):
        for objeto in (self.reporte, self.perfil, self.luis):
            objeto.refresh_from_db()

    def sin_cambios(self):
        """El reporte sigue escalado y no hay registro ni correos."""
        self.recargar()
        self.assertEqual(self.reporte.estado, Estado.ESCALADA)
        self.assertFalse(AccionModeracion.objects.exists())
        self.assertFalse(mail.outbox)
        self.assertFalse(self.perfil.oculto)
        self.assertTrue(self.luis.is_active)
        self.assertTrue(self.perfil.foto)

    def cita(self, paciente, especialista, cuando, estado=Cita.Estado.CONFIRMADA):
        return Cita.objects.create(
            paciente=paciente, especialista=especialista, estado=estado,
            fecha_hora=datetime.fromisoformat(cuando).replace(tzinfo=MEXICO))


# ===== El detalle del reporte en el panel =====

class DetalleDelReporteTests(AccionesBase):

    def test_muestra_datos_foto_y_las_cuatro_acciones(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(self.url_reporte())
        self.assertContains(respuesta, 'Persona reportada')
        for dato in ('Luis Pérez', 'luis', self.luis.email, 'Especialista', 'Activa',
                     'Verificado'):
            self.assertContains(respuesta, dato)
        self.assertContains(respuesta, reverse('foto_perfil', args=[self.perfil.pk]))
        self.assertContains(respuesta, 'alt="Foto de perfil de Luis Pérez"')
        for clave in moderacion.ACCIONES:
            self.assertContains(respuesta, f'href="{self.url(clave)}"')
        for boton in ('Ocultar perfil', 'Suspender cuenta', 'Quitar foto', 'No hacer nada'):
            self.assertContains(respuesta, boton)

    def test_la_foto_la_puede_abrir_el_administrador_aunque_el_perfil_este_oculto(self):
        self.actuar('ocultar-perfil')
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse('foto_perfil', args=[self.perfil.pk]))
        self.assertEqual(respuesta.status_code, 200)

    def test_los_botones_no_cambian_nada_son_enlaces_a_la_confirmacion(self):
        self.client.force_login(self.admin)
        self.client.get(self.url_reporte())
        for clave in moderacion.ACCIONES:
            self.assertEqual(self.client.get(self.url(clave)).status_code, 200)
        self.sin_cambios()

    def test_sin_foto_dice_sin_foto_y_deshabilita_quitar_foto_con_texto(self):
        self.perfil.foto = ''
        self.perfil.save()
        self.client.force_login(self.admin)
        respuesta = self.client.get(self.url_reporte())
        self.assertContains(respuesta, 'Sin foto de perfil')
        self.assertContains(respuesta, 'No disponible: Esta persona no tiene foto de perfil.')
        self.assertNotContains(respuesta, f'href="{self.url("quitar-foto")}"')

    def test_un_paciente_reportado_no_tiene_ocultar_perfil_ni_foto(self):
        reporte = self.crear_reporte(usuario_reportado=self.beto)
        self.client.force_login(self.admin)
        respuesta = self.client.get(self.url_reporte(reporte))
        self.assertContains(respuesta, 'Paciente')
        self.assertContains(respuesta, 'No disponible: Solo se puede ocultar el perfil de un '
                                       'especialista.')
        self.assertContains(respuesta, f'href="{self.url("suspender", reporte)}"')

    def test_un_reporte_que_no_esta_escalado_no_ofrece_acciones(self):
        for estado in (Estado.ABIERTA, Estado.EN_ATENCION, Estado.RESUELTA):
            with self.subTest(estado=estado):
                reporte = self.crear_reporte(estado=estado)
                self.client.force_login(self.admin)
                respuesta = self.client.get(self.url_reporte(reporte))
                self.assertContains(respuesta, 'Solo se actúa sobre reportes escalados')
                self.assertNotContains(respuesta, 'accion/')

    def test_una_incidencia_que_no_es_reporte_de_usuario_no_tiene_el_panel(self):
        incidencia = Incidencia.objects.create(
            tipo=Incidencia.Tipo.FALLO, correo_contacto='x@example.com',
            descripcion='Falla', estado=Estado.ESCALADA)
        self.client.force_login(self.admin)
        self.assertNotContains(self.client.get(self.url_reporte(incidencia)),
                               'Persona reportada')

    def test_si_la_cuenta_reportada_es_un_administrador_dice_que_no_se_puede(self):
        otra = crear_usuario('otra', 'Otra', 'Admin', Usuario.Rol.ADMIN, is_staff=True)
        reporte = self.crear_reporte(usuario_reportado=otra)
        self.client.force_login(self.admin)
        respuesta = self.client.get(self.url_reporte(reporte))
        self.assertContains(respuesta, 'No se puede actuar sobre un administrador.')
        self.assertNotContains(respuesta, 'accion/')

    def test_si_la_cuenta_ya_no_existe_lo_dice(self):
        self.luis.delete()
        self.reporte.refresh_from_db()
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.url_reporte()),
                            'La cuenta reportada ya no existe.')

    def test_soporte_no_ve_las_acciones_en_su_panel(self):
        self.client.force_login(self.soporte)
        respuesta = self.client.get(reverse('detalle_incidencia', args=[self.reporte.pk]))
        self.assertEqual(respuesta.status_code, 200)
        for texto in ('Ocultar perfil', 'Suspender cuenta', 'accion/'):
            self.assertNotContains(respuesta, texto)


# ===== Permisos =====

class PermisosTests(AccionesBase):

    def test_sin_sesion_va_al_login_del_panel_y_no_cambia_nada(self):
        for clave in moderacion.ACCIONES:
            for metodo in (self.client.get, self.client.post):
                respuesta = metodo(self.url(clave), {'motivo': MOTIVO})
                self.assertEqual(respuesta.status_code, 302)
                self.assertIn(reverse('admin:login'), respuesta.url)
        self.sin_cambios()

    def test_paciente_especialista_y_soporte_sin_staff_no_entran(self):
        for usuario in (self.ana, self.luis, self.soporte):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                for clave in moderacion.ACCIONES:
                    respuesta = self.client.post(self.url(clave), {'motivo': MOTIVO})
                    self.assertIn(respuesta.status_code, (302, 403))
                    if respuesta.status_code == 302:
                        self.assertIn(reverse('admin:login'), respuesta.url)
        self.sin_cambios()

    def test_soporte_con_staff_recibe_403(self):
        staff = crear_usuario('soporte2', 'Saúl', 'Soporte', Usuario.Rol.SOPORTE, is_staff=True)
        self.client.force_login(staff)
        for clave in moderacion.ACCIONES:
            self.assertEqual(self.client.get(self.url(clave)).status_code, 403)
            self.assertEqual(self.client.post(self.url(clave), {'motivo': MOTIVO}).status_code,
                             403)
        self.sin_cambios()

    def test_un_staff_que_no_es_el_administrador_recibe_403(self):
        """Especialista o Marketing con is_staff tampoco: solo el Administrador actúa."""
        for rol in (Usuario.Rol.DOCTOR, Usuario.Rol.MARKETING):
            with self.subTest(rol=rol):
                staff = crear_usuario(f'staff_{rol}', 'Staff', rol, rol, is_staff=True,
                                      is_superuser=True)
                self.client.force_login(staff)
                self.assertEqual(self.client.post(self.url('suspender'),
                                                  {'motivo': MOTIVO}).status_code, 403)
        self.sin_cambios()

    def test_el_administrador_si_entra(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url('suspender')).status_code, 200)

    def test_una_accion_que_no_esta_en_la_lista_da_404(self):
        self.client.force_login(self.admin)
        for clave in ('borrar-cuenta', 'Suspender', 'suspender-x'):
            self.assertEqual(self.client.get(self.url(clave)).status_code, 404, clave)

    def test_un_reporte_que_no_existe_da_404(self):
        self.client.force_login(self.admin)
        url = reverse('admin:usuarios_incidencia_accion', args=[99999, 'suspender'])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, {'motivo': MOTIVO}).status_code, 404)

    def test_otros_metodos_dan_405(self):
        self.client.force_login(self.admin)
        for metodo in (self.client.put, self.client.delete, self.client.patch):
            self.assertEqual(metodo(self.url('suspender')).status_code, 405)

    def test_post_sin_token_csrf_se_rechaza(self):
        navegador = Client(enforce_csrf_checks=True)
        navegador.force_login(self.admin)
        for clave in moderacion.ACCIONES:
            respuesta = navegador.post(self.url(clave), {'motivo': MOTIVO})
            self.assertEqual(respuesta.status_code, 403)
        self.sin_cambios()

    def test_la_confirmacion_lleva_token_csrf(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(self.url('suspender')), 'csrfmiddlewaretoken')

    def test_ninguna_ruta_devuelve_json(self):
        self.client.force_login(self.admin)
        for clave in moderacion.ACCIONES:
            self.assertNotIn('json', self.client.get(self.url(clave))['Content-Type'])


# ===== Confirmación y motivo obligatorio =====

class ConfirmacionTests(AccionesBase):

    def test_get_muestra_la_pantalla_y_no_cambia_nada(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(self.url('suspender'))
        self.assertContains(respuesta, 'Reporte {}'.format(self.reporte.folio))
        self.assertContains(respuesta, 'Luis Pérez')
        self.assertContains(respuesta, 'Confirmar: suspender cuenta')
        self.assertContains(respuesta, 'El motivo se envía por correo')
        self.sin_cambios()

    def test_no_hacer_nada_dice_que_no_envia_correo(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(self.url('no-hacer-nada'))
        self.assertContains(respuesta, 'No se envía ningún correo')
        self.assertNotContains(respuesta, 'El motivo se envía por correo')

    def test_sin_motivo_o_muy_corto_o_muy_largo_no_hace_nada(self):
        for motivo in ('', '   ', 'corto', 'x' * 301):
            for clave in moderacion.ACCIONES:
                with self.subTest(motivo=motivo[:10], clave=clave):
                    respuesta = self.actuar(clave, motivo)
                    self.assertEqual(respuesta.status_code, 400)
        self.sin_cambios()

    def test_el_error_se_ve_en_la_pantalla(self):
        respuesta = self.actuar('suspender', '')
        self.assertContains(respuesta, 'Escribe el motivo.', status_code=400)

    def test_solo_se_acepta_el_motivo_del_formulario(self):
        """A quién y qué acción lo decide la dirección, nunca el formulario."""
        otra = crear_especialista('marta', 'Marta', 'Ruiz')
        self.actuar('no-hacer-nada', accion='suspender', afectado=otra.usuario.pk,
                    incidencia=999, realizada_por=self.ana.pk)
        registro = AccionModeracion.objects.get()
        self.assertEqual(registro.accion, Accion.NADA)
        self.assertEqual(registro.afectado, self.luis)
        self.assertEqual(registro.incidencia, self.reporte)
        self.assertEqual(registro.realizada_por, self.admin)
        otra.usuario.refresh_from_db()
        self.assertTrue(otra.usuario.is_active)

    def test_el_motivo_se_muestra_escapado(self):
        respuesta = self.actuar('suspender', '<script>alert(1)</script> motivo largo')
        self.assertEqual(respuesta.status_code, 302)
        self.client.force_login(self.admin)
        detalle = self.client.get(self.url_reporte())
        self.assertContains(detalle, '&lt;script&gt;alert(1)&lt;/script&gt;')
        self.assertNotContains(detalle, '<script>alert(1)</script>')


# ===== Las cuatro acciones =====

class OcultarPerfilTests(AccionesBase):

    def test_oculta_resuelve_y_registra(self):
        respuesta = self.actuar('ocultar-perfil')
        self.assertRedirects(respuesta, self.url_reporte(), fetch_redirect_response=False)
        self.recargar()
        self.assertTrue(self.perfil.oculto)
        self.assertTrue(self.luis.is_active)
        self.assertEqual(self.reporte.estado, Estado.RESUELTA)
        self.assertEqual(self.reporte.atendida_por, self.admin)
        self.assertIsNotNone(self.reporte.fecha_cierre)
        self.assertIn(MOTIVO, self.reporte.nota)
        registro = AccionModeracion.objects.get()
        self.assertEqual((registro.accion, registro.afectado, registro.incidencia),
                         (Accion.OCULTAR_PERFIL, self.luis, self.reporte))
        self.assertEqual((registro.motivo, registro.realizada_por), (MOTIVO, self.admin))
        self.assertIsNotNone(registro.fecha)
        self.assertIsNone(registro.revertida_en)

    def test_sale_de_la_busqueda_da_404_y_no_se_agenda(self):
        publico = reverse('perfil_especialista', args=[self.perfil.pk])
        agendar = reverse('agendar_cita', args=[self.perfil.pk])
        self.assertContains(self.client.get(reverse('buscar_especialistas')), 'Luis')
        self.assertEqual(self.client.get(publico).status_code, 200)
        self.assertEqual(self.client.get(agendar).status_code, 200)
        self.actuar('ocultar-perfil')
        navegador = Client()
        self.assertNotContains(navegador.get(reverse('buscar_especialistas')), 'Luis Pérez')
        self.assertEqual(navegador.get(publico).status_code, 404)
        self.assertEqual(navegador.get(agendar).status_code, 404)
        self.assertEqual(navegador.get(reverse('foto_perfil', args=[self.perfil.pk]))
                         .status_code, 404)
        self.assertFalse(perfiles_publicos().filter(pk=self.perfil.pk).exists())

    def test_no_se_puede_solicitar_cita_a_un_perfil_oculto(self):
        self.actuar('ocultar-perfil')
        self.client.force_login(self.beto)
        respuesta = self.client.post(reverse('solicitar_cita'), {
            'perfil': self.perfil.pk, 'fecha': '2026-11-30', 'hora': '09:00'})
        self.assertFalse(Cita.objects.exists())
        self.assertIn(respuesta.status_code, (302, 404))

    def test_el_especialista_si_puede_iniciar_sesion(self):
        self.actuar('ocultar-perfil')
        navegador = Client()
        respuesta = navegador.post(reverse('entrar'), {'username': 'luis',
                                                       'password': CONTRASENA})
        self.assertRedirects(respuesta, reverse('mi_perfil'), fetch_redirect_response=False)
        self.assertEqual(navegador.get(reverse('mi_perfil')).status_code, 200)

    def test_envia_correo_con_el_motivo_sin_decir_quien_reporto(self):
        self.actuar('ocultar-perfil')
        correo = mail.outbox[0]
        self.assertEqual(correo.to, [self.luis.email])
        self.assertEqual(correo.subject, 'Cambios en tu cuenta de Physio')
        self.assertIn(MOTIVO, correo.body)
        self.assertIn('Ocultamos tu perfil', correo.body)
        self.assertIn('Puedes seguir entrando a tu cuenta', correo.body)
        for privado in ('Ana', 'López', 'ana', self.ana.email, 'report', 'Soporte',
                        self.reporte.folio, 'soporte1'):
            self.assertNotIn(privado, correo.subject + correo.body)

    def test_solo_especialistas(self):
        reporte = self.crear_reporte(usuario_reportado=self.beto)
        respuesta = self.actuar('ocultar-perfil', reporte=reporte)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('Solo se puede ocultar el perfil de un especialista.',
                      self.mensajes(respuesta))
        reporte.refresh_from_db()
        self.assertEqual(reporte.estado, Estado.ESCALADA)
        self.assertFalse(AccionModeracion.objects.exists())

    def test_ya_oculto_no_se_repite(self):
        self.actuar('ocultar-perfil')
        otro = self.crear_reporte()
        respuesta = self.actuar('ocultar-perfil', reporte=otro)
        self.assertIn('Este perfil ya está oculto.', self.mensajes(respuesta))
        self.assertEqual(AccionModeracion.objects.count(), 1)


class SuspenderCuentaTests(AccionesBase):

    def test_suspende_cancela_citas_y_avisa_a_la_otra_persona(self):
        futura = self.cita(self.beto, self.luis, '2026-11-30 09:00')
        solicitada = self.cita(self.ana, self.luis, '2026-12-07 09:00', Cita.Estado.SOLICITADA)
        pasada = self.cita(self.beto, self.luis, '2026-11-16 09:00')
        self.actuar('suspender')
        self.recargar()
        self.assertFalse(self.luis.is_active)
        self.assertEqual(self.reporte.estado, Estado.RESUELTA)
        for cita, esperado in ((futura, Cita.Estado.CANCELADA),
                               (solicitada, Cita.Estado.CANCELADA),
                               (pasada, Cita.Estado.CONFIRMADA)):
            cita.refresh_from_db()
            self.assertEqual(cita.estado, esperado)
        aviso = self.avisos(self.beto, Tipo.CITA_CANCELADA).get()
        self.assertIn('La cuenta de Luis Pérez ya no está disponible', aviso.mensaje)
        self.assertEqual(self.avisos(self.ana, Tipo.CITA_CANCELADA).count(), 1)
        registro = AccionModeracion.objects.get()
        self.assertEqual((registro.accion, registro.citas_canceladas), (Accion.SUSPENDER, 2))

    def test_usa_cancelar_por_suspension(self):
        with mock.patch('usuarios.moderacion.citas.cancelar_por_suspension',
                        return_value=3) as cancelar:
            self.actuar('suspender')
        cancelar.assert_called_once_with(self.luis)
        self.assertEqual(AccionModeracion.objects.get().citas_canceladas, 3)

    def test_no_puede_iniciar_sesion_y_su_perfil_da_404(self):
        self.actuar('suspender')
        navegador = Client()
        respuesta = navegador.post(reverse('entrar'), {'username': 'luis',
                                                       'password': CONTRASENA})
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn('_auth_user_id', navegador.session)
        self.assertEqual(navegador.get(reverse('perfil_especialista', args=[self.perfil.pk]))
                         .status_code, 404)

    def test_una_sesion_abierta_deja_de_servir(self):
        navegador = Client()
        navegador.force_login(self.luis)
        self.assertEqual(navegador.get(reverse('mi_perfil')).status_code, 200)
        self.actuar('suspender')
        self.assertEqual(navegador.get(reverse('mi_perfil')).status_code, 302)

    def test_envia_correo_con_el_motivo(self):
        self.actuar('suspender')
        correo = mail.outbox[0]
        self.assertEqual(correo.to, [self.luis.email])
        self.assertIn(MOTIVO, correo.body)
        self.assertIn('Suspendimos tu cuenta', correo.body)
        self.assertIn('se cancelaron tus citas futuras', correo.body)
        self.assertNotIn('report', correo.body)

    def test_un_paciente_tambien_se_puede_suspender(self):
        reporte = self.crear_reporte(usuario_reportado=self.beto)
        self.actuar('suspender', reporte=reporte)
        self.beto.refresh_from_db()
        self.assertFalse(self.beto.is_active)
        self.assertEqual(mail.outbox[0].to, [self.beto.email])

    def test_cuenta_ya_suspendida_no_se_repite(self):
        Usuario.objects.filter(pk=self.luis.pk).update(is_active=False)
        respuesta = self.actuar('suspender')
        self.assertIn('Esta cuenta ya está suspendida.', self.mensajes(respuesta))
        self.assertFalse(AccionModeracion.objects.exists())

    def test_el_mensaje_al_administrador_dice_cuantas_citas(self):
        self.cita(self.beto, self.luis, '2026-11-30 09:00')
        respuesta = self.actuar('suspender')
        self.assertTrue(any('Se cancelaron 1 citas futuras' in m
                            for m in self.mensajes(respuesta)))


class QuitarFotoTests(AccionesBase):

    def test_quita_la_foto_la_borra_del_disco_y_registra(self):
        self.assertEqual(len(self.archivos_guardados()), 1)
        with self.captureOnCommitCallbacks(execute=True):
            self.actuar('quitar-foto')
        self.recargar()
        self.assertFalse(self.perfil.foto)
        self.assertEqual(self.archivos_guardados(), [])
        self.assertTrue(self.luis.is_active)
        self.assertFalse(self.perfil.oculto)
        self.assertEqual(self.reporte.estado, Estado.RESUELTA)
        self.assertEqual(AccionModeracion.objects.get().accion, Accion.QUITAR_FOTO)

    def test_el_perfil_sigue_publico_con_iniciales(self):
        self.actuar('quitar-foto')
        navegador = Client()
        respuesta = navegador.get(reverse('perfil_especialista', args=[self.perfil.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(navegador.get(reverse('foto_perfil', args=[self.perfil.pk]))
                         .status_code, 404)

    def test_envia_correo_con_el_motivo(self):
        self.actuar('quitar-foto')
        correo = mail.outbox[0]
        self.assertEqual(correo.to, [self.luis.email])
        self.assertIn(MOTIVO, correo.body)
        self.assertIn('Quitamos tu foto de perfil', correo.body)
        self.assertNotIn('report', correo.body)

    def test_sin_foto_no_se_puede(self):
        self.perfil.foto = ''
        self.perfil.save()
        respuesta = self.actuar('quitar-foto')
        self.assertIn('Esta persona no tiene foto de perfil.', self.mensajes(respuesta))
        self.assertFalse(AccionModeracion.objects.exists())

    def test_no_se_revierte(self):
        self.actuar('quitar-foto')
        self.assertFalse(AccionModeracion.objects.get().se_puede_revertir)


class NoHacerNadaTests(AccionesBase):

    def test_cierra_el_reporte_sin_cambios_y_sin_correo(self):
        self.actuar('no-hacer-nada')
        self.recargar()
        self.assertEqual(self.reporte.estado, Estado.RESUELTA)
        self.assertFalse(self.perfil.oculto)
        self.assertTrue(self.luis.is_active)
        self.assertTrue(self.perfil.foto)
        self.assertFalse(mail.outbox)
        registro = AccionModeracion.objects.get()
        self.assertEqual((registro.accion, registro.motivo, registro.realizada_por),
                         (Accion.NADA, MOTIVO, self.admin))

    def test_no_avisa_a_la_persona_reportada(self):
        self.actuar('no-hacer-nada')
        self.assertFalse(self.avisos(self.luis).exists())

    def test_tambien_pide_motivo(self):
        self.assertEqual(self.actuar('no-hacer-nada', '').status_code, 400)
        self.sin_cambios()


# ===== Reglas comunes =====

class ReglasComunesTests(AccionesBase):

    def test_dispara_los_avisos_de_resuelta_que_ya_existian(self):
        self.actuar('ocultar-perfil')
        self.assertEqual(self.avisos(self.ana, Tipo.INCIDENCIA_RESUELTA).count(), 1)
        self.assertEqual(self.avisos(self.soporte, Tipo.ESCALADA_RESUELTA).count(), 1)
        # La persona reportada solo recibe el correo, ningún aviso de reporte
        self.assertFalse(self.avisos(self.luis).exists())

    def test_nunca_sobre_un_administrador(self):
        otra = crear_usuario('otra', 'Otra', 'Admin', Usuario.Rol.ADMIN, is_staff=True)
        super_ = crear_usuario('raiz', 'Raiz', 'Super', is_superuser=True)
        for objetivo in (otra, super_, self.admin):
            reporte = self.crear_reporte(usuario_reportado=objetivo)
            for clave in moderacion.ACCIONES:
                with self.subTest(objetivo=objetivo.username, clave=clave):
                    respuesta = self.actuar(clave, reporte=reporte)
                    self.assertIn('No se puede actuar sobre un administrador.',
                                  self.mensajes(respuesta))
            objetivo.refresh_from_db()
            self.assertTrue(objetivo.is_active)
            reporte.refresh_from_db()
            self.assertEqual(reporte.estado, Estado.ESCALADA)
        self.assertFalse(AccionModeracion.objects.exists())
        self.assertFalse(mail.outbox)

    def test_solo_reportes_escalados(self):
        for estado in (Estado.ABIERTA, Estado.EN_ATENCION, Estado.RESUELTA):
            reporte = self.crear_reporte(estado=estado)
            for clave in moderacion.ACCIONES:
                with self.subTest(estado=estado, clave=clave):
                    respuesta = self.actuar(clave, reporte=reporte)
                    self.assertIn('Solo se actúa sobre reportes escalados que siguen sin '
                                  'resolver.', self.mensajes(respuesta))
        self.assertFalse(AccionModeracion.objects.exists())
        self.assertFalse(mail.outbox)
        self.recargar()
        self.assertTrue(self.luis.is_active)

    def test_solo_reportes_de_usuario(self):
        incidencia = Incidencia.objects.create(
            tipo=Incidencia.Tipo.FALLO, correo_contacto='x@example.com', descripcion='Falla',
            estado=Estado.ESCALADA, usuario_reportado=self.luis)
        respuesta = self.actuar('suspender', reporte=incidencia)
        self.assertIn('Solo se actúa sobre reportes de usuario.', self.mensajes(respuesta))
        self.recargar()
        self.assertTrue(self.luis.is_active)

    def test_cuenta_reportada_borrada(self):
        self.luis.delete()
        respuesta = self.actuar('no-hacer-nada')
        self.assertIn('La cuenta reportada ya no existe.', self.mensajes(respuesta))

    def test_un_segundo_envio_no_duplica(self):
        self.actuar('suspender')
        respuesta = self.actuar('suspender')
        self.assertIn('Solo se actúa sobre reportes escalados que siguen sin resolver.',
                      self.mensajes(respuesta))
        self.assertEqual(AccionModeracion.objects.count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.avisos(self.ana, Tipo.INCIDENCIA_RESUELTA).count(), 1)

    def test_si_falla_el_correo_la_accion_se_queda_y_se_avisa(self):
        with mock.patch('usuarios.moderacion.send_mail', side_effect=OSError('sin red')),                 self.assertLogs('usuarios.moderacion', level='ERROR'):
            respuesta = self.actuar('suspender')
        self.recargar()
        self.assertFalse(self.luis.is_active)
        self.assertEqual(self.reporte.estado, Estado.RESUELTA)
        self.assertTrue(any('No se pudo enviar el correo' in m
                            for m in self.mensajes(respuesta)))

    def test_si_algo_falla_dentro_no_queda_nada_a_medias(self):
        with mock.patch('usuarios.moderacion.citas.cancelar_por_suspension',
                        side_effect=RuntimeError('falla')):
            self.client.force_login(self.admin)
            self.client.raise_request_exception = False
            self.client.post(self.url('suspender'), {'motivo': MOTIVO})
        self.sin_cambios()

    def test_el_correo_dice_que_se_envio(self):
        respuesta = self.actuar('suspender')
        self.assertTrue(any('Se envió un correo con el motivo' in m
                            for m in self.mensajes(respuesta)))

    def test_cuenta_sin_correo_no_manda_nada(self):
        Usuario.objects.filter(pk=self.luis.pk).update(email='')
        self.actuar('ocultar-perfil')
        self.assertFalse(mail.outbox)
        self.assertTrue(AccionModeracion.objects.exists())

    def test_queda_en_el_historial_del_panel(self):
        self.actuar('ocultar-perfil')
        entrada = LogEntry.objects.filter(object_id=str(self.reporte.pk)).first()
        self.assertEqual(entrada.user, self.admin)
        self.assertIn('Ocultar perfil', entrada.change_message)
        self.assertIn(MOTIVO, entrada.change_message)


# ===== Revertir =====

class RevertirTests(AccionesBase):

    def revertir(self, registro, usuario=None):
        self.client.force_login(usuario or self.admin)
        return self.client.post(reverse('admin:usuarios_accionmoderacion_revertir',
                                        args=[registro.pk]))

    def test_revertir_ocultar_vuelve_a_mostrar_el_perfil(self):
        self.actuar('ocultar-perfil')
        registro = AccionModeracion.objects.get()
        self.assertTrue(registro.se_puede_revertir)
        self.revertir(registro)
        self.recargar()
        registro.refresh_from_db()
        self.assertFalse(self.perfil.oculto)
        self.assertEqual((registro.revertida_por, bool(registro.revertida_en)),
                         (self.admin, True))
        self.assertFalse(registro.se_puede_revertir)
        publico = reverse('perfil_especialista', args=[self.perfil.pk])
        self.assertEqual(Client().get(publico).status_code, 200)

    def test_revertir_suspender_reactiva_pero_no_restaura_citas(self):
        cita = self.cita(self.beto, self.luis, '2026-11-30 09:00')
        self.actuar('suspender')
        registro = AccionModeracion.objects.get()
        self.revertir(registro)
        self.luis.refresh_from_db()
        cita.refresh_from_db()
        self.assertTrue(self.luis.is_active)
        self.assertEqual(cita.estado, Cita.Estado.CANCELADA)
        registro.refresh_from_db()
        self.assertEqual(registro.revertida_por, self.admin)

    def test_la_pantalla_de_confirmacion_no_cambia_nada_y_lleva_csrf(self):
        self.actuar('suspender')
        registro = AccionModeracion.objects.get()
        self.client.force_login(self.admin)
        url = reverse('admin:usuarios_accionmoderacion_revertir', args=[registro.pk])
        respuesta = self.client.get(url)
        self.assertContains(respuesta, 'csrfmiddlewaretoken')
        self.assertContains(respuesta, 'Confirmar: revertir')
        self.luis.refresh_from_db()
        self.assertFalse(self.luis.is_active)

    def test_el_detalle_del_registro_tiene_el_boton_revertir(self):
        self.actuar('ocultar-perfil')
        registro = AccionModeracion.objects.get()
        self.client.force_login(self.admin)
        detalle = self.client.get(reverse('admin:usuarios_accionmoderacion_change',
                                          args=[registro.pk]))
        self.assertContains(detalle, reverse('admin:usuarios_accionmoderacion_revertir',
                                             args=[registro.pk]))
        self.assertContains(detalle, MOTIVO)

    def test_no_se_revierte_dos_veces(self):
        self.actuar('ocultar-perfil')
        registro = AccionModeracion.objects.get()
        self.revertir(registro)
        respuesta = self.revertir(registro)
        self.assertIn('Esta acción ya se revirtió o no se puede revertir.',
                      [str(m) for m in self.client.get(respuesta.url).context['messages']])

    def test_quitar_foto_y_no_hacer_nada_no_se_revierten(self):
        self.actuar('no-hacer-nada')
        registro = AccionModeracion.objects.get()
        self.assertFalse(registro.se_puede_revertir)
        self.revertir(registro)
        registro.refresh_from_db()
        self.assertIsNone(registro.revertida_en)

    def test_solo_el_administrador_revierte(self):
        self.actuar('suspender')
        registro = AccionModeracion.objects.get()
        url = reverse('admin:usuarios_accionmoderacion_revertir', args=[registro.pk])
        staff = crear_usuario('soporte2', 'Saúl', 'Soporte', Usuario.Rol.SOPORTE, is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.assertEqual(self.client.get(url).status_code, 403)
        for usuario in (self.ana, self.luis, self.soporte):
            self.client.force_login(usuario)
            respuesta = self.client.post(url)
            self.assertIn(respuesta.status_code, (302, 403))
        self.client.logout()
        self.assertEqual(self.client.post(url).status_code, 302)
        self.luis.refresh_from_db()
        self.assertFalse(self.luis.is_active)

    def test_revertir_pide_csrf(self):
        self.actuar('suspender')
        registro = AccionModeracion.objects.get()
        navegador = Client(enforce_csrf_checks=True)
        navegador.force_login(self.admin)
        respuesta = navegador.post(reverse('admin:usuarios_accionmoderacion_revertir',
                                           args=[registro.pk]))
        self.assertEqual(respuesta.status_code, 403)
        self.luis.refresh_from_db()
        self.assertFalse(self.luis.is_active)

    def test_registro_que_no_existe_da_404(self):
        self.client.force_login(self.admin)
        url = reverse('admin:usuarios_accionmoderacion_revertir', args=[99999])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_reactivar_desde_usuarios_anota_la_reversion(self):
        self.actuar('suspender')
        registro = AccionModeracion.objects.get()
        self.client.force_login(self.admin)
        url = reverse('admin:usuarios_usuario_change', args=[self.luis.pk])
        formulario = self.client.get(url).context['adminform'].form
        datos = datos_del_formulario(formulario)
        datos['is_active'] = 'on'
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        registro.refresh_from_db()
        self.luis.refresh_from_db()
        self.assertTrue(self.luis.is_active)
        self.assertEqual(registro.revertida_por, self.admin)
        self.assertIsNotNone(registro.revertida_en)

    def test_el_registro_es_de_solo_lectura(self):
        self.actuar('ocultar-perfil')
        registro = AccionModeracion.objects.get()
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('admin:usuarios_accionmoderacion_add'))
                         .status_code, 403)
        cambio = reverse('admin:usuarios_accionmoderacion_change', args=[registro.pk])
        self.assertEqual(self.client.post(cambio, {'motivo': 'otro'}).status_code, 403)
        self.assertEqual(self.client.post(
            reverse('admin:usuarios_accionmoderacion_delete', args=[registro.pk]),
            {'post': 'yes'}).status_code, 403)
        registro.refresh_from_db()
        self.assertEqual(registro.motivo, MOTIVO)

    def test_la_lista_se_ve(self):
        self.actuar('ocultar-perfil')
        self.client.force_login(self.admin)
        lista = self.client.get(reverse('admin:usuarios_accionmoderacion_changelist'))
        self.assertContains(lista, 'Vigente (se puede revertir)')


# ===== Modelo, cuentas de ejemplo y textos legales =====

class OtrosTests(AccionesBase):

    def test_oculto_no_es_editable_en_formularios(self):
        self.assertFalse(PerfilEspecialista._meta.get_field('oculto').editable)

    def test_el_especialista_no_puede_cambiar_su_oculto(self):
        self.client.force_login(self.luis)
        self.client.post(reverse('mi_perfil'), {'oculto': 'on'})
        self.perfil.refresh_from_db()
        self.assertFalse(self.perfil.oculto)

    def test_borrar_la_cuenta_deja_el_registro_sin_ligar(self):
        self.actuar('no-hacer-nada')
        self.luis.delete()
        registro = AccionModeracion.objects.get()
        self.assertIsNone(registro.afectado)
        self.assertEqual(registro.motivo, MOTIVO)

    def test_el_registro_no_guarda_quien_reporto(self):
        campos = {campo.name for campo in AccionModeracion._meta.get_fields()}
        self.assertNotIn('reportante', campos)
        self.actuar('ocultar-perfil')
        registro = AccionModeracion.objects.get()
        self.assertNotIn(self.ana.username, f'{registro.motivo} {registro}')

    def test_los_textos_legales_lo_mencionan(self):
        terminos = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_TERMINOS)
        self.assertIn('ocultar el perfil de un especialista', terminos)
        self.assertIn('sin decir quién reportó', terminos)
        privacidad = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_PRIVACIDAD)
        self.assertIn('El registro no guarda quién reportó', privacidad)

    @override_settings(DEBUG=True)
    def test_datos_ejemplo_crea_ejemplo_soporte_y_ningun_administrador(self):
        call_command('datos_ejemplo', stdout=StringIO())
        soporte = Usuario.objects.get(username='ejemplo_soporte')
        self.assertEqual(soporte.rol, Usuario.Rol.SOPORTE)
        self.assertTrue(soporte.is_active)
        self.assertFalse(soporte.is_staff)
        self.assertTrue(soporte.has_usable_password())
        ejemplos = Usuario.objects.filter(username__startswith='ejemplo_')
        self.assertFalse(ejemplos.filter(is_staff=True).exists())
        self.assertFalse(ejemplos.filter(is_superuser=True).exists())
        self.assertFalse(ejemplos.filter(rol=Usuario.Rol.ADMIN).exists())
        # Correrlo otra vez no la duplica
        call_command('datos_ejemplo', stdout=StringIO())
        self.assertEqual(Usuario.objects.filter(username='ejemplo_soporte').count(), 1)

    @override_settings(DEBUG=True)
    def test_ejemplo_soporte_entra_a_su_panel(self):
        call_command('datos_ejemplo', stdout=StringIO())
        navegador = Client()
        navegador.force_login(Usuario.objects.get(username='ejemplo_soporte'))
        self.assertEqual(navegador.get(reverse('panel_soporte')).status_code, 200)
