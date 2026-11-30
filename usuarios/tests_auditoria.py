"""Pruebas del registro de auditoría del Administrador (RNF-11), de las consultas del chat
cada 1.5 segundos y del cambio de nombre de un especialista verificado.

Correr solo estas: python manage.py test usuarios.tests_auditoria --noinput
"""
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import auditoria, moderacion
from .models import (
    AccionModeracion, Cita, Conversacion, Incidencia, Mensaje, MotivoOcultar,
    PerfilEspecialista, RegistroAuditoria, Resena, SolicitudVerificacion, Usuario,
)
from .tests_admin import AdminBase, crear_especialista, crear_usuario
from .tests_admin_acciones import AccionesBase, MOTIVO, datos_del_formulario

Accion = RegistroAuditoria.Accion
TEXTO_SECRETO = 'Me duele la rodilla izquierda desde la cirugia'


def registros(**filtros):
    return RegistroAuditoria.objects.filter(**filtros)


# ===== 1. La tabla es de solo inserción =====

class SoloInsercionTests(AdminBase):

    def test_registrar_guarda_quien_que_sobre_que_y_cuando(self):
        registro = auditoria.registrar(self.admin, Accion.APROBAR, self.doctor)
        registro.refresh_from_db()
        self.assertEqual(registro.admin, self.admin)
        self.assertEqual(registro.admin_usuario, 'jefa')
        self.assertEqual(registro.accion, 'aprobar')
        self.assertEqual(registro.tipo_objeto, 'usuario')
        self.assertEqual(registro.objeto_id, self.doctor.pk)
        self.assertIsNotNone(registro.fecha_hora)

    def test_sin_cuenta_o_con_accion_rara_da_error(self):
        with self.assertRaises(ValueError):
            auditoria.registrar(None, Accion.APROBAR, self.doctor)
        with self.assertRaises(ValueError):
            auditoria.registrar(self.admin, 'inventada', self.doctor)

    def test_no_se_puede_modificar_ni_borrar_desde_la_aplicacion(self):
        registro = auditoria.registrar(self.admin, Accion.APROBAR, self.doctor)
        registro.accion = Accion.RECHAZAR
        with self.assertRaises(NotImplementedError):
            registro.save()
        with self.assertRaises(NotImplementedError):
            registro.delete()
        with self.assertRaises(NotImplementedError):
            RegistroAuditoria.objects.all().update(accion=Accion.RECHAZAR)
        with self.assertRaises(NotImplementedError):
            RegistroAuditoria.objects.all().delete()
        with self.assertRaises(NotImplementedError), transaction.atomic():
            RegistroAuditoria.objects.bulk_update([registro], ['accion'])
        self.assertEqual(RegistroAuditoria.objects.get().accion, 'aprobar')

    def test_si_se_borra_la_cuenta_del_administrador_el_registro_se_queda(self):
        otra = crear_usuario('otra', Usuario.Rol.ADMIN, is_staff=True)
        auditoria.registrar(otra, Accion.CONSULTAR_CHAT, self.doctor)
        otra.delete()
        registro = RegistroAuditoria.objects.get()
        self.assertIsNone(registro.admin)
        self.assertEqual(registro.admin_usuario, 'otra')

    def test_si_se_borra_el_objeto_el_registro_se_queda_solo_con_su_numero(self):
        numero = self.doctor.pk
        auditoria.registrar(self.admin, Accion.APROBAR, self.doctor)
        self.doctor.delete()
        registro = RegistroAuditoria.objects.get()
        self.assertEqual((registro.tipo_objeto, registro.objeto_id), ('usuario', numero))

    def test_el_modelo_no_tiene_campos_de_texto_libre(self):
        permitidos = {'id', 'admin', 'admin_usuario', 'accion', 'tipo_objeto', 'objeto_id',
                      'fecha_hora'}
        self.assertEqual({c.name for c in RegistroAuditoria._meta.get_fields()}, permitidos)


# ===== 2. Consultar un chat =====

class ConsultarChatTests(AdminBase):

    def setUp(self):
        super().setUp()
        self.conversacion = Conversacion.objects.create(
            paciente=self.paciente, especialista=self.doctor)
        Mensaje.objects.create(conversacion=self.conversacion, remitente=self.paciente,
                               texto=TEXTO_SECRETO)
        self.url = reverse('admin:usuarios_conversacion_change', args=[self.conversacion.pk])
        self.client.force_login(self.admin)

    def test_abrir_la_conversacion_queda_anotado(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)
        registro = RegistroAuditoria.objects.get()
        self.assertEqual(registro.accion, Accion.CONSULTAR_CHAT)
        self.assertEqual(registro.admin, self.admin)
        self.assertEqual((registro.tipo_objeto, registro.objeto_id),
                         ('conversacion', self.conversacion.pk))

    def test_cada_consulta_es_un_registro(self):
        self.client.get(self.url)
        self.client.get(self.url)
        self.assertEqual(registros(accion=Accion.CONSULTAR_CHAT).count(), 2)

    def test_el_registro_no_guarda_el_texto_del_mensaje(self):
        self.client.get(self.url)
        registro = RegistroAuditoria.objects.get()
        valores = ' '.join(str(getattr(registro, c.name)) for c in registro._meta.fields)
        self.assertNotIn(TEXTO_SECRETO, valores)
        self.assertNotIn('rodilla', valores)

    def test_la_lista_no_se_anota_porque_no_muestra_mensajes(self):
        respuesta = self.client.get(reverse('admin:usuarios_conversacion_changelist'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, TEXTO_SECRETO)
        self.assertEqual(RegistroAuditoria.objects.count(), 0)

    def test_conversacion_que_no_existe_no_deja_registro(self):
        url = reverse('admin:usuarios_conversacion_change', args=[99999])
        self.client.get(url)
        self.assertEqual(RegistroAuditoria.objects.count(), 0)

    def test_sin_sesion_o_sin_permiso_no_se_anota(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.paciente)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.assertEqual(RegistroAuditoria.objects.count(), 0)

    def test_leer_no_marca_los_mensajes_como_leidos(self):
        self.client.get(self.url)
        self.assertFalse(Mensaje.objects.get().leido)


# ===== 3. Ocultar y mostrar reseñas y comentarios =====

class ModeracionDeResenasTests(AdminBase):

    def setUp(self):
        super().setUp()
        cita = Cita.objects.create(
            paciente=self.paciente, especialista=self.doctor,
            fecha_hora=timezone.now() - timedelta(days=3), estado=Cita.Estado.COMPLETADA)
        self.resena = Resena.objects.create(cita=cita, calificacion=2, comentario='Mala')
        self.lista = reverse('admin:usuarios_resena_changelist')
        self.detalle = reverse('admin:usuarios_resena_change', args=[self.resena.pk])
        self.client.force_login(self.admin)

    def accion(self, nombre):
        return self.client.post(self.lista, {'action': nombre,
                                             ACTION_CHECKBOX_NAME: [self.resena.pk]})

    def test_ocultar_desde_la_lista(self):
        self.accion('ocultar_spam_falsa')
        registro = RegistroAuditoria.objects.get()
        self.assertEqual(registro.accion, Accion.OCULTAR)
        self.assertEqual((registro.tipo_objeto, registro.objeto_id),
                         ('resena', self.resena.pk))
        self.assertEqual(registro.admin, self.admin)

    def test_mostrar_otra_vez_desde_la_lista(self):
        self.resena.ocultar(MotivoOcultar.SPAM_FALSA, self.admin)
        self.accion('mostrar')
        self.assertEqual(registros(accion=Accion.MOSTRAR).count(), 1)

    def test_ocultar_y_mostrar_desde_el_detalle(self):
        self.client.post(self.detalle, {'motivo_oculta': MotivoOcultar.SPAM_FALSA})
        self.assertEqual(registros(accion=Accion.OCULTAR).count(), 1)
        self.client.post(self.detalle, {'visible': 'on', 'motivo_oculta': ''})
        self.assertEqual(registros(accion=Accion.MOSTRAR).count(), 1)

    def test_guardar_sin_cambios_no_anota(self):
        self.client.post(self.detalle, {'visible': 'on', 'motivo_oculta': ''})
        self.assertEqual(RegistroAuditoria.objects.count(), 0)

    def test_ocultar_sin_motivo_no_cambia_nada_ni_anota(self):
        self.client.post(self.detalle, {'motivo_oculta': ''})
        self.resena.refresh_from_db()
        self.assertTrue(self.resena.visible)
        self.assertEqual(RegistroAuditoria.objects.count(), 0)

    def test_el_registro_no_guarda_el_comentario(self):
        self.accion('ocultar_spam_falsa')
        registro = RegistroAuditoria.objects.get()
        self.assertNotIn('Mala', ' '.join(str(getattr(registro, c.name))
                                          for c in registro._meta.fields))


# ===== 4. Verificaciones =====

class VerificacionesTests(AdminBase):

    def setUp(self):
        super().setUp()
        self.pendiente = crear_especialista('pend', estado=PerfilEspecialista.Verificacion.PENDIENTE)
        self.solicitud = SolicitudVerificacion.objects.create(
            especialista=self.pendiente, numero_cedula='1234567',
            ruta_titulo='titulo.jpg', ruta_cedula='cedula.jpg')
        self.lista = reverse('admin:usuarios_solicitudverificacion_changelist')

    def ultimo(self):
        return RegistroAuditoria.objects.latest('pk')

    def test_aprobar(self):
        self.assertTrue(self.solicitud.aprobar(self.admin))
        registro = RegistroAuditoria.objects.get()
        self.assertEqual(registro.accion, Accion.APROBAR)
        self.assertEqual((registro.tipo_objeto, registro.objeto_id),
                         ('solicitudverificacion', self.solicitud.pk))
        self.assertEqual(registro.admin, self.admin)

    def test_rechazar_no_guarda_el_motivo_escrito(self):
        motivo = 'La cedula no coincide con el nombre del perfil.'
        self.assertTrue(self.solicitud.rechazar(self.admin, motivo))
        registro = RegistroAuditoria.objects.get()
        self.assertEqual(registro.accion, Accion.RECHAZAR)
        self.assertNotIn(motivo, ' '.join(str(getattr(registro, c.name))
                                          for c in registro._meta.fields))

    def test_volver_a_pendiente(self):
        self.solicitud.aprobar(self.admin)
        self.assertTrue(self.solicitud.volver_a_pendiente(self.admin))
        self.assertEqual(self.ultimo().accion, Accion.VOLVER_A_PENDIENTE)
        self.assertEqual(RegistroAuditoria.objects.count(), 2)

    def test_lo_que_no_cambia_no_se_anota(self):
        self.solicitud.aprobar(self.admin)
        self.assertFalse(self.solicitud.aprobar(self.admin))  # ya estaba aprobada
        self.assertFalse(self.solicitud.rechazar(self.admin, 'x'))
        self.assertEqual(RegistroAuditoria.objects.count(), 1)

    def test_desde_el_panel_aprobar_y_volver_a_pendiente(self):
        self.client.force_login(self.admin)
        self.client.post(self.lista, {'action': 'aprobar',
                                      ACTION_CHECKBOX_NAME: [self.solicitud.pk]})
        self.assertEqual(registros(accion=Accion.APROBAR).count(), 1)
        self.client.post(
            reverse('admin:usuarios_solicitudverificacion_volver_a_pendiente',
                    args=[self.solicitud.pk]),
            {'motivo': 'Fue un error al revisar.'})
        self.assertEqual(registros(accion=Accion.VOLVER_A_PENDIENTE).count(), 1)
        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.PENDIENTE)

    def test_desde_el_panel_rechazar(self):
        self.client.force_login(self.admin)
        self.client.post(self.lista, {'action': 'rechazar', 'confirmar': '1',
                                      'motivo': 'Falta la foto de la cedula.',
                                      ACTION_CHECKBOX_NAME: [self.solicitud.pk]})
        self.assertEqual(registros(accion=Accion.RECHAZAR).count(), 1)

    def test_si_el_registro_falla_la_verificacion_no_cambia(self):
        with mock.patch('usuarios.auditoria.registrar', side_effect=RuntimeError('falla')):
            with self.assertRaises(RuntimeError):
                self.solicitud.aprobar(self.admin)
        self.solicitud.refresh_from_db()
        self.pendiente.perfil_especialista.refresh_from_db()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.PENDIENTE)
        self.assertEqual(self.pendiente.perfil_especialista.estado_verificacion,
                         PerfilEspecialista.Verificacion.PENDIENTE)


# ===== 5. Acciones de moderación y reversiones =====

class AccionesDeModeracionTests(AccionesBase):

    def test_cada_accion_se_anota_sobre_la_cuenta_afectada(self):
        casos = [
            (AccionModeracion.Accion.OCULTAR_PERFIL, Accion.OCULTAR_PERFIL),
            (AccionModeracion.Accion.QUITAR_FOTO, Accion.QUITAR_FOTO),
            (AccionModeracion.Accion.NADA, Accion.NO_HACER_NADA),
            (AccionModeracion.Accion.SUSPENDER, Accion.SUSPENDER),
        ]
        for accion, esperada in casos:
            with self.subTest(accion=accion):
                reporte = self.crear_reporte()
                moderacion.aplicar(reporte.pk, accion, self.admin, MOTIVO)
                registro = RegistroAuditoria.objects.latest('pk')
                self.assertEqual(registro.accion, esperada)
                self.assertEqual((registro.tipo_objeto, registro.objeto_id),
                                 ('usuario', self.luis.pk))
                self.assertEqual(registro.admin, self.admin)
                self.luis.refresh_from_db()
                self.luis.is_active = True
                self.luis.save()

    def test_el_registro_no_guarda_el_motivo_ni_quien_reporto(self):
        moderacion.aplicar(self.reporte.pk, AccionModeracion.Accion.SUSPENDER, self.admin, MOTIVO)
        registro = RegistroAuditoria.objects.get()
        valores = ' '.join(str(getattr(registro, c.name)) for c in registro._meta.fields)
        self.assertNotIn(MOTIVO, valores)
        self.assertNotIn('ana', valores)  # quien reportó
        self.assertNotIn(str(self.ana.pk) + ' ', valores + ' ')

    def test_revertir_ocultar_perfil(self):
        moderacion.aplicar(self.reporte.pk, AccionModeracion.Accion.OCULTAR_PERFIL,
                           self.admin, MOTIVO)
        moderacion.revertir(AccionModeracion.objects.get().pk, self.admin)
        self.assertEqual(RegistroAuditoria.objects.latest('pk').accion,
                         Accion.REVERTIR_OCULTAR_PERFIL)
        self.assertEqual(RegistroAuditoria.objects.count(), 2)

    def test_revertir_suspension_desde_el_boton(self):
        moderacion.aplicar(self.reporte.pk, AccionModeracion.Accion.SUSPENDER, self.admin, MOTIVO)
        registro = AccionModeracion.objects.get()
        self.client.force_login(self.admin)
        url = reverse('admin:usuarios_accionmoderacion_revertir', args=[registro.pk])
        self.client.post(url)
        self.assertEqual(RegistroAuditoria.objects.latest('pk').accion,
                         Accion.REVERTIR_SUSPENSION)

    def test_revertir_dos_veces_no_anota_dos_veces(self):
        moderacion.aplicar(self.reporte.pk, AccionModeracion.Accion.SUSPENDER, self.admin, MOTIVO)
        registro = AccionModeracion.objects.get()
        moderacion.revertir(registro.pk, self.admin)
        with self.assertRaises(moderacion.NoSePuede):
            moderacion.revertir(registro.pk, self.admin)
        self.assertEqual(RegistroAuditoria.objects.count(), 2)

    def test_suspender_y_reactivar_desde_usuarios(self):
        self.client.force_login(self.admin)
        url = reverse('admin:usuarios_usuario_change', args=[self.luis.pk])
        datos = datos_del_formulario(self.client.get(url).context['adminform'].form)
        datos.pop('is_active', None)
        self.client.post(url, datos)
        self.assertEqual(registros(accion=Accion.SUSPENDER).count(), 1)
        datos['is_active'] = 'on'
        self.client.post(url, datos)
        self.assertEqual(registros(accion=Accion.REVERTIR_SUSPENSION).count(), 1)

    def test_guardar_usuario_sin_cambiar_activa_no_anota(self):
        self.client.force_login(self.admin)
        url = reverse('admin:usuarios_usuario_change', args=[self.luis.pk])
        datos = datos_del_formulario(self.client.get(url).context['adminform'].form)
        self.client.post(url, datos)
        self.assertEqual(RegistroAuditoria.objects.count(), 0)

    def test_si_el_registro_falla_la_accion_se_deshace(self):
        with mock.patch('usuarios.auditoria.registrar', side_effect=RuntimeError('falla')):
            with self.assertRaises(RuntimeError):
                moderacion.aplicar(self.reporte.pk, AccionModeracion.Accion.SUSPENDER,
                                   self.admin, MOTIVO)
        self.luis.refresh_from_db()
        self.assertTrue(self.luis.is_active)
        self.assertEqual(AccionModeracion.objects.count(), 0)


# ===== 6. Borrar desde el panel =====

class BorrarTests(AdminBase):

    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def test_borrar_una_cuenta_desde_el_panel(self):
        numero = self.paciente.pk
        url = reverse('admin:usuarios_usuario_delete', args=[numero])
        self.assertEqual(self.client.post(url, {'post': 'yes'}).status_code, 302)
        self.assertFalse(Usuario.objects.filter(pk=numero).exists())
        registro = RegistroAuditoria.objects.get()
        self.assertEqual(registro.accion, Accion.BORRAR)
        self.assertEqual((registro.tipo_objeto, registro.objeto_id), ('usuario', numero))
        self.assertEqual(registro.admin, self.admin)

    def test_ver_la_pantalla_de_confirmacion_no_anota(self):
        url = reverse('admin:usuarios_usuario_delete', args=[self.paciente.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(RegistroAuditoria.objects.count(), 0)

    def test_borrar_varias_cuentas_con_la_accion_de_la_lista(self):
        otra = crear_usuario('otra')
        self.client.post(reverse('admin:usuarios_usuario_changelist'), {
            'action': 'delete_selected', 'post': 'yes',
            ACTION_CHECKBOX_NAME: [self.paciente.pk, otra.pk]})
        self.assertEqual(registros(accion=Accion.BORRAR, tipo_objeto='usuario').count(), 2)
        self.assertEqual({r.objeto_id for r in RegistroAuditoria.objects.all()},
                         {self.paciente.pk, otra.pk})

    def test_borrar_una_incidencia(self):
        incidencia = Incidencia.objects.create(
            tipo=Incidencia.Tipo.FALLO, descripcion='Algo pasó',
            correo_contacto='persona@correo-privado.example')
        url = reverse('admin:usuarios_incidencia_delete', args=[incidencia.pk])
        self.client.post(url, {'post': 'yes'})
        registro = RegistroAuditoria.objects.get()
        self.assertEqual((registro.accion, registro.tipo_objeto, registro.objeto_id),
                         (Accion.BORRAR, 'incidencia', incidencia.pk))

    def test_eliminar_la_cuenta_uno_mismo_no_es_accion_del_administrador(self):
        self.client.logout()
        self.client.force_login(self.paciente)
        self.client.post(reverse('eliminar_cuenta'), {'password': 'Fisio-2026-segura'})
        self.assertEqual(RegistroAuditoria.objects.count(), 0)


# ===== 7. El panel: solo lectura y solo para el Administrador =====

class PanelDeAuditoriaTests(AdminBase):

    def setUp(self):
        super().setUp()
        auditoria.registrar(self.admin, Accion.APROBAR, self.doctor)
        self.registro = RegistroAuditoria.objects.get()
        self.lista = reverse('admin:usuarios_registroauditoria_changelist')
        self.detalle = reverse('admin:usuarios_registroauditoria_change', args=[self.registro.pk])

    def test_el_administrador_lo_consulta(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(self.lista)
        self.assertContains(respuesta, 'jefa')
        self.assertContains(respuesta, 'Aprobar')
        self.assertEqual(self.client.get(self.detalle).status_code, 200)

    def test_no_hay_boton_de_agregar_ni_de_guardar_ni_de_borrar(self):
        self.client.force_login(self.admin)
        self.assertNotContains(self.client.get(self.lista), 'registroauditoria/add/')
        detalle = self.client.get(self.detalle)
        self.assertNotContains(detalle, 'name="_save"')
        self.assertNotContains(detalle, '/delete/')

    def test_no_se_puede_crear_editar_ni_borrar(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('admin:usuarios_registroauditoria_add'))
                         .status_code, 403)
        self.assertEqual(self.client.post(self.detalle, {'accion': 'rechazar'}).status_code, 403)
        self.assertEqual(self.client.post(
            reverse('admin:usuarios_registroauditoria_delete', args=[self.registro.pk]),
            {'post': 'yes'}).status_code, 403)
        self.assertEqual(self.client.post(self.lista, {
            'action': 'delete_selected', 'post': 'yes',
            ACTION_CHECKBOX_NAME: [self.registro.pk]}).status_code, 200)
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.accion, Accion.APROBAR)
        self.assertEqual(RegistroAuditoria.objects.count(), 1)

    def test_soporte_marketing_y_otras_cuentas_no_lo_ven(self):
        # Soporte con acceso al panel (staff) tampoco: es solo del Administrador
        self.soporte.is_staff = True
        self.soporte.save()
        for usuario in (self.soporte, self.marketing, self.paciente, self.doctor):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                for url in (self.lista, self.detalle):
                    respuesta = self.client.get(url)
                    self.assertIn(respuesta.status_code, (302, 403, 404))
                    self.assertNotContains(respuesta, 'jefa', status_code=respuesta.status_code)

    def test_sin_sesion_pide_entrar(self):
        self.assertEqual(self.client.get(self.lista).status_code, 302)

    def test_no_aparece_en_el_menu_de_quien_no_es_el_administrador(self):
        self.soporte.is_staff = True
        self.soporte.save()
        self.client.force_login(self.soporte)
        self.assertNotContains(self.client.get(reverse('admin:index'), follow=True),
                               'registroauditoria')


# ===== 8. El chat consulta cada 1.5 segundos =====

class ConsultaDelChatTests(TestCase):

    def setUp(self):
        self.paciente = crear_usuario('ana')
        self.doctor = crear_especialista('luis')
        self.conversacion = Conversacion.objects.create(
            paciente=self.paciente, especialista=self.doctor)
        self.url = reverse('chat_nuevos', args=[self.conversacion.pk])
        self.js = (Path(settings.BASE_DIR) / 'static' / 'js' / 'chat.js').read_text(
            encoding='utf-8')

    def test_el_intervalo_es_de_1500_milisegundos(self):
        self.assertIn('var INTERVALO_MS = 1500;', self.js)
        self.assertNotIn('5000', self.js)

    def test_no_consulta_con_la_pestana_oculta(self):
        # consultar() y programar() revisan la visibilidad, y al ocultarse se cancela el temporizador
        self.assertEqual(self.js.count("document.visibilityState !== 'visible'"), 1)
        self.assertEqual(self.js.count("document.visibilityState === 'visible'"), 2)
        self.assertIn("addEventListener('visibilitychange'", self.js)
        self.assertIn('clearTimeout(temporizador)', self.js)

    def test_no_empalma_consultas_ni_sigue_tras_un_error(self):
        self.assertIn('if (detenido || consultando', self.js)
        self.assertIn('detener();', self.js)

    def test_la_ruta_sigue_excluida_de_renovar_la_sesion(self):
        from .middleware import CLAVE_ULTIMA_ACTIVIDAD, RUTAS_SIN_RENOVAR
        self.assertIn('chat_nuevos', RUTAS_SIN_RENOVAR)
        self.client.force_login(self.paciente)
        with mock.patch('usuarios.middleware.time.time', return_value=1_000_000.0):
            self.client.get(reverse('chat'))
        self.assertEqual(self.client.session[CLAVE_ULTIMA_ACTIVIDAD], 1_000_000.0)
        with mock.patch('usuarios.middleware.time.time', return_value=1_000_100.0):
            self.assertEqual(self.client.get(self.url, {'despues': 0}).status_code, 200)
        self.assertEqual(self.client.session[CLAVE_ULTIMA_ACTIVIDAD], 1_000_000.0)
        with mock.patch('usuarios.middleware.time.time', return_value=1_000_200.0):
            self.client.get(reverse('chat'))
        self.assertEqual(self.client.session[CLAVE_ULTIMA_ACTIVIDAD], 1_000_200.0)

    def test_pasada_la_media_hora_la_consulta_no_mantiene_viva_la_sesion(self):
        from .middleware import CLAVE_ULTIMA_ACTIVIDAD
        self.client.force_login(self.paciente)
        with mock.patch('usuarios.middleware.time.time', return_value=1_000_000.0):
            self.client.get(reverse('chat'))
        # 40 consultas seguidas (1 minuto de chat abierto) no mueven la hora
        with mock.patch('usuarios.middleware.time.time', return_value=1_000_060.0):
            for _ in range(40):
                self.client.get(self.url, {'despues': 0})
        self.assertEqual(self.client.session[CLAVE_ULTIMA_ACTIVIDAD], 1_000_000.0)
        # A los 31 minutos la sesión vence aunque el chat siguiera consultando
        with mock.patch('usuarios.middleware.time.time', return_value=1_000_000.0 + 31 * 60):
            respuesta = self.client.get(self.url, {'despues': 0})
        # La sesión se cerró: chat.js ve la redirección y deja de consultar
        self.assertRedirects(respuesta, '/sesion-expirada/?next=' + self.url.replace('/', '%2F')
                             + '%3Fdespues%3D0', fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_a_ese_ritmo_ningun_limite_corta_las_consultas(self):
        # 1 consulta cada 1.5 s son 40 por minuto: más que el límite de 30 mensajes por
        # minuto, pero ese límite es de ENVIAR mensajes, no de consultar.
        self.client.force_login(self.paciente)
        for _ in range(80):
            self.assertEqual(self.client.get(self.url, {'despues': 0}).status_code, 200)

    def test_el_json_sigue_sin_datos_personales(self):
        Mensaje.objects.create(conversacion=self.conversacion, remitente=self.doctor,
                               texto='Hola')
        self.client.force_login(self.paciente)
        mensaje = self.client.get(self.url, {'despues': 0}).json()['mensajes'][0]
        self.assertEqual(set(mensaje), {'id', 'texto', 'mio', 'fecha'})

    def test_la_plantilla_y_las_notas_dicen_1_punto_5(self):
        raiz = Path(settings.BASE_DIR)
        for ruta in ('templates/chat/conversacion.html', 'usuarios/middleware.py',
                     'usuarios/views_chat.py', 'static/js/chat.js'):
            with self.subTest(ruta=ruta):
                texto = (raiz / ruta).read_text(encoding='utf-8')
                self.assertNotIn('cada 5 segundos', texto)


# ===== 9. Cambiar el nombre de un especialista verificado =====

class CambioDeNombreTests(TestCase):

    def setUp(self):
        self.doctor = crear_especialista('luis')
        self.perfil = self.doctor.perfil_especialista
        self.url = reverse('mi_cuenta')
        self.client.force_login(self.doctor)

    def datos(self, **extra):
        datos = {'email': self.doctor.email, 'first_name': self.doctor.first_name,
                 'last_name': self.doctor.last_name, 'telefono': '3312345678',
                 'mostrar_telefono': 'on'}
        datos.update(extra)
        return datos

    def estado(self):
        self.perfil.refresh_from_db()
        return self.perfil.estado_verificacion

    def test_cambiar_el_nombre_o_el_apellido_lo_regresa_a_pendiente(self):
        for campo in ('first_name', 'last_name'):
            with self.subTest(campo=campo):
                PerfilEspecialista.objects.update(
                    estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)
                self.client.post(self.url, self.datos(**{campo: 'Cambiado'}))
                self.assertEqual(self.estado(), PerfilEspecialista.Verificacion.PENDIENTE)

    def test_sale_del_buscador_y_se_avisa(self):
        respuesta = self.client.post(self.url, self.datos(first_name='Cambiado'), follow=True)
        self.assertContains(respuesta, 'debe coincidir con tu cédula')
        self.client.logout()
        self.assertEqual(self.client.get(
            reverse('perfil_especialista', args=[self.perfil.pk])).status_code, 404)

    def test_cambiar_otros_datos_no_lo_afecta(self):
        self.client.post(self.url, self.datos(telefono='3399999999'))
        self.assertEqual(self.estado(), PerfilEspecialista.Verificacion.VERIFICADO)

    def test_un_perfil_rechazado_sigue_rechazado(self):
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.RECHAZADO)
        self.client.post(self.url, self.datos(first_name='Cambiado'))
        self.assertEqual(self.estado(), PerfilEspecialista.Verificacion.RECHAZADO)

    def test_un_paciente_puede_cambiar_su_nombre(self):
        paciente = crear_usuario('ana')
        self.client.force_login(paciente)
        respuesta = self.client.post(self.url, {
            'email': paciente.email, 'first_name': 'Otra', 'last_name': 'Persona',
            'telefono': ''})
        self.assertEqual(respuesta.status_code, 302)
        paciente.refresh_from_db()
        self.assertEqual(paciente.first_name, 'Otra')
