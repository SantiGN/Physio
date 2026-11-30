"""Pruebas de las notificaciones (RF-12): avisos en la campana y recordatorio por correo.

Correr solo estas: python manage.py test usuarios.tests_notificaciones --noinput
"""
from datetime import date, datetime
from io import StringIO
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib import admin as admin_django
from django.core import mail
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from . import legal, notificaciones
from .middleware import RUTAS_SIN_RENOVAR
from .models import (
    Cita, CodigoDescuento, Conversacion, HorarioAtencion, Incidencia, Mensaje, Notificacion,
    PerfilEspecialista, PropuestaCodigo, SolicitudVerificacion, Usuario,
)
from .promociones import contraproponer
from .tests import CarpetaTemporalMixin, imagen_en_memoria

CONTRASENA = 'Fisio-2026-segura'
MEXICO = ZoneInfo('America/Mexico_City')
# "Ahora" fijo: lunes 23 de noviembre de 2026, 10:30 en México (como en tests.py)
AHORA = datetime(2026, 11, 23, 10, 30, tzinfo=MEXICO)
Tipo = Notificacion.Tipo


def en_mexico(texto):
    """'2026-11-30 09:00' -> fecha y hora con zona horaria de México."""
    return datetime.fromisoformat(texto).replace(tzinfo=MEXICO)


def crear_usuario(usuario, nombre, apellido, rol=Usuario.Rol.PACIENTE, **extra):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=rol, **extra)


def crear_especialista(usuario, nombre, apellido):
    """Especialista verificado que atiende los lunes de 9:00 a 13:00."""
    doctor = crear_usuario(usuario, nombre, apellido, Usuario.Rol.DOCTOR)
    perfil = PerfilEspecialista.objects.create(
        usuario=doctor, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
        municipio='Zapopan', estado='Jalisco', direccion='Calle 1',
        estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)
    HorarioAtencion.objects.create(especialista=doctor, dia_semana=0,
                                   hora_inicio='09:00', hora_fin='13:00')
    return perfil


def crear_cita(paciente, doctor, cuando, estado=Cita.Estado.SOLICITADA):
    return Cita.objects.create(paciente=paciente, especialista=doctor,
                               fecha_hora=en_mexico(cuando), estado=estado)


class NotificacionesBase(TestCase):
    """Ana (paciente) y Luis (especialista verificado). Beto es otro paciente.
    "Ahora" es el lunes 23 de noviembre a las 10:30."""

    def setUp(self):
        parche = mock.patch('usuarios.agenda.ahora_local', return_value=AHORA)
        parche.start()
        self.addCleanup(parche.stop)
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')
        self.luis = self.perfil.usuario
        self.ana = crear_usuario('ana', 'Ana', 'López')
        self.beto = crear_usuario('beto', 'Beto', 'Ríos')

    def avisos(self, usuario, tipo=None):
        consulta = Notificacion.objects.filter(usuario=usuario)
        return consulta.filter(tipo=tipo) if tipo else consulta


# ===== 1. Modelo y admin de solo lectura =====

class ModeloTests(NotificacionesBase):

    def test_campos_de_la_fase_3(self):
        nombres = {campo.name for campo in Notificacion._meta.get_fields()}
        for campo in ('id', 'usuario', 'tipo', 'mensaje', 'leida', 'fecha_creacion'):
            self.assertIn(campo, nombres)
        aviso = notificaciones.crear(self.ana, Tipo.MENSAJE, 'Hola')
        self.assertFalse(aviso.leida)
        self.assertIsNotNone(aviso.fecha_creacion)

    def test_se_borra_con_la_cuenta(self):
        notificaciones.crear(self.ana, Tipo.MENSAJE, 'Hola')
        self.ana.delete()
        self.assertFalse(Notificacion.objects.exists())

    def test_se_borra_con_la_cita_de_la_que_habla(self):
        """Si el paciente borra su cuenta, al especialista no le queda su nombre en un aviso."""
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        notificaciones.cita_solicitada(cita)
        self.assertEqual(self.avisos(self.luis).count(), 1)
        self.ana.delete()
        self.assertFalse(self.avisos(self.luis).exists())


class AdminTests(NotificacionesBase):

    def setUp(self):
        super().setUp()
        self.jefa = crear_usuario('jefa', 'Jefa', 'Admin', Usuario.Rol.ADMIN,
                                  is_staff=True, is_superuser=True)
        self.aviso = notificaciones.crear(self.ana, Tipo.MENSAJE, 'Luis te envió un mensaje.')
        self.client.force_login(self.jefa)

    def test_registrado_y_solo_lectura(self):
        modelo_admin = admin_django.site._registry[Notificacion]
        peticion = mock.Mock(user=self.jefa)
        self.assertFalse(modelo_admin.has_add_permission(peticion))
        self.assertFalse(modelo_admin.has_change_permission(peticion, self.aviso))
        self.assertFalse(modelo_admin.has_delete_permission(peticion, self.aviso))
        self.assertIsNone(modelo_admin.date_hierarchy)

    def test_la_lista_y_el_detalle_abren_sin_marcar_leida(self):
        lista = self.client.get(reverse('admin:usuarios_notificacion_changelist'))
        self.assertEqual(lista.status_code, 200)
        detalle = self.client.get(
            reverse('admin:usuarios_notificacion_change', args=[self.aviso.pk]))
        self.assertContains(detalle, 'Luis te envió un mensaje.')
        self.assertNotContains(detalle, 'name="_save"')
        self.aviso.refresh_from_db()
        self.assertFalse(self.aviso.leida)
        agregar = self.client.get(reverse('admin:usuarios_notificacion_add'))
        self.assertEqual(agregar.status_code, 403)

    def test_eliminar_una_cuenta_con_avisos_desde_el_panel(self):
        url = reverse('admin:usuarios_usuario_delete', args=[self.ana.pk])
        respuesta = self.client.post(url, {'post': 'yes'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(Usuario.objects.filter(pk=self.ana.pk).exists())
        self.assertFalse(Notificacion.objects.exists())


# ===== 2. Cuándo se crean =====

class AvisosDeCitasTests(NotificacionesBase):

    def test_solicitar_avisa_al_especialista(self):
        self.client.force_login(self.ana)
        self.client.post(reverse('solicitar_cita'),
                         {'perfil': self.perfil.pk, 'fecha': '2026-11-30', 'hora': '09:00'})
        cita = Cita.objects.get()
        aviso = self.avisos(self.luis, Tipo.CITA_SOLICITADA).get()
        self.assertEqual(aviso.cita, cita)
        self.assertEqual(aviso.mensaje, 'Ana López solicitó una cita para el lunes 30 de '
                                         'noviembre a las 9:00. Confírmala o recházala.')
        self.assertFalse(self.avisos(self.ana).exists())

    def test_si_la_cita_no_se_guarda_no_hay_aviso(self):
        crear_cita(self.beto, self.luis, '2026-11-30 09:00')  # hora ya ocupada
        self.client.force_login(self.ana)
        self.client.post(reverse('solicitar_cita'),
                         {'perfil': self.perfil.pk, 'fecha': '2026-11-30', 'hora': '09:00'})
        self.assertFalse(Notificacion.objects.exists())

    def responder(self, cita, accion):
        self.client.force_login(self.luis)
        return self.client.post(reverse('responder_cita', args=[cita.pk, accion]))

    def test_confirmar_rechazar_y_cancelar_avisan_al_paciente(self):
        casos = [
            ('confirmar', Cita.Estado.SOLICITADA, Tipo.CITA_CONFIRMADA,
             'Luis Pérez confirmó tu cita del lunes 30 de noviembre a las 9:00.'),
            ('rechazar', Cita.Estado.SOLICITADA, Tipo.CITA_RECHAZADA,
             'Luis Pérez rechazó tu solicitud de cita del lunes 30 de noviembre a las 9:00.'),
            ('cancelar', Cita.Estado.CONFIRMADA, Tipo.CITA_CANCELADA,
             'Luis Pérez canceló tu cita del lunes 30 de noviembre a las 9:00.'),
        ]
        for accion, estado, tipo, texto in casos:
            with self.subTest(accion=accion):
                Cita.objects.all().delete()
                cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', estado)
                self.responder(cita, accion)
                aviso = self.avisos(self.ana, tipo).get()
                self.assertTrue(aviso.mensaje.startswith(texto))
                self.assertEqual(aviso.cita, cita)
                self.assertFalse(self.avisos(self.luis).exists())

    def test_completar_invita_a_calificar(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-23 09:00', Cita.Estado.CONFIRMADA)
        self.responder(cita, 'completar')
        aviso = self.avisos(self.ana, Tipo.CITA_COMPLETADA).get()
        self.assertIn('Califícala', aviso.mensaje)
        self.assertEqual(notificaciones.enlace_de(aviso),
                         reverse('calificar_cita', args=[cita.pk]))

    def test_accion_que_no_se_puede_no_avisa(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)
        self.responder(cita, 'confirmar')  # ya estaba confirmada
        self.assertFalse(Notificacion.objects.exists())

    def test_el_paciente_cancela_y_avisa_al_especialista(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.client.force_login(self.ana)
        self.client.post(reverse('cancelar_cita', args=[cita.pk]))
        aviso = self.avisos(self.luis, Tipo.CITA_CANCELADA).get()
        self.assertIn('Ana López canceló la cita del lunes 30 de noviembre a las 9:00', aviso.mensaje)
        self.assertFalse(self.avisos(self.ana).exists())

    def test_reprogramar_avisa_a_la_otra_parte(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.client.force_login(self.ana)
        self.client.post(reverse('reprogramar_cita_confirmar', args=[cita.pk]),
                         {'fecha': '2026-11-30', 'hora': '10:00'})
        aviso = self.avisos(self.luis, Tipo.CITA_REPROGRAMADA).get()
        self.assertIn('Ana López cambió su cita al lunes 30 de noviembre a las 10:00', aviso.mensaje)

        self.client.force_login(self.luis)
        self.client.post(reverse('reprogramar_cita_especialista_confirmar', args=[cita.pk]),
                         {'fecha': '2026-11-30', 'hora': '11:00'})
        aviso = self.avisos(self.ana, Tipo.CITA_REPROGRAMADA).get()
        self.assertIn('Luis Pérez cambió tu cita al lunes 30 de noviembre a las 11:00', aviso.mensaje)

    def test_el_texto_no_lleva_datos_de_salud(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        notificaciones.cita_solicitada(cita)
        aviso = Notificacion.objects.get()
        self.assertNotIn('Fisioterapia', aviso.mensaje)
        self.assertNotIn('@', aviso.mensaje)


class AvisosDelChatTests(NotificacionesBase):

    def setUp(self):
        super().setUp()
        self.conversacion = Conversacion.objects.create(paciente=self.ana, especialista=self.luis)
        self.url = reverse('chat_conversacion', args=[self.conversacion.pk])

    def escribir(self, quien, texto):
        self.client.force_login(quien)
        return self.client.post(self.url, {'texto': texto})

    def test_mensaje_nuevo_avisa_sin_el_texto(self):
        self.escribir(self.ana, 'Me duele la rodilla izquierda desde ayer')
        aviso = self.avisos(self.luis, Tipo.MENSAJE).get()
        self.assertEqual(aviso.mensaje, 'Ana López te envió un mensaje.')
        self.assertNotIn('rodilla', aviso.mensaje)
        self.assertEqual(aviso.conversacion, self.conversacion)
        self.assertFalse(self.avisos(self.ana).exists())

    def test_no_se_repite_si_hay_uno_sin_leer(self):
        for texto in ('Hola', 'Sigo aquí', '¿Me lees?'):
            self.escribir(self.ana, texto)
        self.assertEqual(self.avisos(self.luis, Tipo.MENSAJE).count(), 1)

    def test_al_abrir_la_conversacion_se_lee_y_el_siguiente_vuelve_a_avisar(self):
        self.escribir(self.ana, 'Hola')
        self.client.force_login(self.luis)
        self.client.get(self.url)
        self.assertFalse(self.avisos(self.luis).filter(leida=False).exists())
        self.escribir(self.ana, 'Otra pregunta')
        self.assertEqual(self.avisos(self.luis, Tipo.MENSAJE).filter(leida=False).count(), 1)

    def test_primer_mensaje_desde_el_perfil_tambien_avisa(self):
        self.client.force_login(self.beto)
        self.client.post(reverse('chat_especialista', args=[self.perfil.pk]), {'texto': 'Hola'})
        aviso = self.avisos(self.luis, Tipo.MENSAJE).get()
        self.assertEqual(aviso.mensaje, 'Beto Ríos te envió un mensaje.')

    def test_avisos_de_otras_conversaciones_no_se_juntan(self):
        otra = Conversacion.objects.create(paciente=self.beto, especialista=self.luis)
        self.escribir(self.ana, 'Hola')
        self.client.force_login(self.beto)
        self.client.post(reverse('chat_conversacion', args=[otra.pk]), {'texto': 'Hola'})
        self.assertEqual(self.avisos(self.luis, Tipo.MENSAJE).count(), 2)


class AvisosDeVerificacionTests(NotificacionesBase):

    def setUp(self):
        super().setUp()
        self.marta = crear_usuario('marta', 'Marta', 'Ruiz', Usuario.Rol.DOCTOR)
        PerfilEspecialista.objects.create(
            usuario=self.marta, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
            municipio='Zapopan', estado='Jalisco', direccion='Calle 2')
        self.jefa = crear_usuario('jefa', 'Jefa', 'Admin', Usuario.Rol.ADMIN,
                                  is_staff=True, is_superuser=True)

    def solicitud(self):
        return SolicitudVerificacion.objects.create(
            especialista=self.marta, numero_cedula='12345678',
            ruta_titulo='documentos/titulo.jpg', ruta_cedula='documentos/cedula.jpg')

    def test_aprobar_avisa_al_especialista(self):
        self.assertTrue(self.solicitud().aprobar(self.jefa))
        aviso = self.avisos(self.marta, Tipo.VERIFICACION_APROBADA).get()
        self.assertEqual(notificaciones.enlace_de(aviso), reverse('mi_perfil'))

    def test_rechazar_avisa_sin_el_motivo(self):
        self.solicitud().rechazar(self.jefa, 'La foto de la cédula está borrosa')
        aviso = self.avisos(self.marta, Tipo.VERIFICACION_RECHAZADA).get()
        self.assertNotIn('borrosa', aviso.mensaje)
        self.assertIn('Mi perfil y verificación', aviso.mensaje)

    def test_revisar_dos_veces_avisa_una(self):
        solicitud = self.solicitud()
        solicitud.aprobar(self.jefa)
        self.assertFalse(solicitud.aprobar(self.jefa))
        self.assertEqual(self.avisos(self.marta).count(), 1)

    def test_desde_el_boton_del_panel(self):
        solicitud = self.solicitud()
        self.client.force_login(self.jefa)
        self.client.post(reverse('admin:usuarios_solicitudverificacion_aprobar',
                                 args=[solicitud.pk]))
        self.assertTrue(self.avisos(self.marta, Tipo.VERIFICACION_APROBADA).exists())


class AvisosDeCodigosTests(NotificacionesBase):

    def setUp(self):
        super().setUp()
        self.mkt = crear_usuario('mkt', 'Mónica', 'Mercado', Usuario.Rol.MARKETING)
        self.codigo = CodigoDescuento.objects.create(
            codigo='VERANO-2026', beneficio='10% de descuento', especialista=self.luis,
            creado_por=self.mkt, vigencia_inicio=date(2026, 11, 23),
            vigencia_fin=date(2026, 12, 31))

    def test_crear_avisa_al_especialista(self):
        PropuestaCodigo.anotar(self.codigo, PropuestaCodigo.Tipo.CREADO, self.mkt)
        aviso = self.avisos(self.luis, Tipo.CODIGO).get()
        self.assertEqual(aviso.mensaje, 'Marketing te propuso el código VERANO-2026.')
        self.assertTrue(notificaciones.enlace_de(aviso).startswith(reverse('mis_promociones')))
        self.assertFalse(self.avisos(self.mkt).exists())

    @mock.patch('usuarios.views_promociones.timezone.localdate', return_value=date(2026, 11, 23))
    def test_el_especialista_acepta_y_avisa_a_marketing(self, _hoy):
        self.client.force_login(self.luis)
        self.client.post(reverse('responder_codigo', args=[self.codigo.pk, 'aceptar']))
        aviso = self.avisos(self.mkt, Tipo.CODIGO).get()
        self.assertEqual(aviso.mensaje, 'Luis Pérez aceptó el código VERANO-2026.')
        self.assertEqual(notificaciones.enlace_de(aviso).split('#')[0],
                         f"{reverse('panel_marketing')}?pestana=aceptados")

    def test_contrapropuesta_y_respuesta_de_marketing(self):
        hoy = date(2026, 11, 23)
        terminos = self.codigo.terminos() | {'beneficio': '15% de descuento'}
        contraproponer(self.codigo, self.luis, terminos, 'Mejor 15%', hoy)
        self.assertEqual(self.avisos(self.mkt, Tipo.CODIGO).get().mensaje,
                         'Luis Pérez propuso cambios al código VERANO-2026.')
        self.client.force_login(self.mkt)
        with mock.patch('usuarios.views_promociones.timezone.localdate', return_value=hoy):
            self.client.post(reverse('responder_contrapropuesta',
                                     args=[self.codigo.pk, 'rechazar']))
        self.assertEqual(self.avisos(self.luis, Tipo.CODIGO).get().mensaje,
                         'Marketing rechazó tu contrapropuesta del código VERANO-2026.')

    def test_sin_cuenta_de_marketing_no_avisa_a_nadie(self):
        self.mkt.delete()
        self.codigo.refresh_from_db()
        self.codigo.responder(True, date(2026, 11, 23), autor=self.luis)
        self.assertFalse(Notificacion.objects.exists())


# ===== 3. Campana y página "Notificaciones" =====

class CampanaTests(NotificacionesBase):

    def test_la_campana_muestra_las_no_leidas(self):
        for i in range(3):
            notificaciones.crear(self.ana, Tipo.MENSAJE, f'Aviso {i}')
        leida = notificaciones.crear(self.ana, Tipo.MENSAJE, 'Leída')
        Notificacion.objects.filter(pk=leida.pk).update(leida=True)  # no cuenta
        notificaciones.crear(self.beto, Tipo.MENSAJE, 'De Beto')  # no cuenta para Ana
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse('mi_cuenta'))
        self.assertContains(respuesta, 'class="barra-campana"')
        self.assertContains(respuesta, 'Notificaciones: 3 sin leer')
        self.assertContains(respuesta, '<span class="barra-campana-numero" aria-hidden="true">3</span>',
                            html=False)

    def test_mas_de_99(self):
        Notificacion.objects.bulk_create(
            [Notificacion(usuario=self.ana, tipo=Tipo.MENSAJE, mensaje='x') for _ in range(120)])
        self.client.force_login(self.ana)
        self.assertContains(self.client.get(reverse('mi_cuenta')), '>99+</span>')

    def test_sin_avisos_no_hay_numero(self):
        self.client.force_login(self.luis)
        respuesta = self.client.get(reverse('mi_perfil'))
        self.assertContains(respuesta, 'class="barra-campana"')
        self.assertNotContains(respuesta, 'barra-campana-numero')

    def test_quien_ve_la_campana(self):
        mkt = crear_usuario('mkt', 'Mónica', 'Mercado', Usuario.Rol.MARKETING)
        soporte = crear_usuario('soporte1', 'Sofía', 'Soporte', Usuario.Rol.SOPORTE)
        self.client.force_login(mkt)
        self.assertContains(self.client.get(reverse('panel_marketing')), 'barra-campana')
        self.client.force_login(soporte)
        self.assertNotContains(self.client.get(reverse('panel_soporte')), 'barra-campana')
        self.client.logout()
        self.assertNotContains(self.client.get(reverse('inicio')), 'barra-campana')

    def test_la_campana_es_svg_y_no_usa_emojis(self):
        self.client.force_login(self.ana)
        html = self.client.get(reverse('mi_cuenta')).content.decode()
        inicio = html.index('class="barra-campana"')
        campana = html[inicio:html.index('</a>', inicio)]
        self.assertIn('<svg', campana)
        self.assertTrue(all(ord(letra) < 0x2190 for letra in campana))

    def test_la_pagina_no_renueva_sola_la_sesion(self):
        # La campana no consulta al servidor sola: no hace falta excluir rutas nuevas
        self.assertNotIn('notificaciones', RUTAS_SIN_RENOVAR)


class PaginaNotificacionesTests(NotificacionesBase):

    def setUp(self):
        super().setUp()
        self.cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)
        self.de_ana = notificaciones.cita_respondida(self.cita, 'confirmar')
        self.de_beto = notificaciones.crear(self.beto, Tipo.MENSAJE, 'Aviso privado de Beto')
        self.url = reverse('notificaciones')

    def test_rutas(self):
        self.assertEqual(self.url, '/notificaciones/')
        self.assertEqual(reverse('abrir_notificacion', args=[5]), '/notificaciones/5/')
        self.assertEqual(reverse('marcar_notificaciones'), '/notificaciones/marcar-leidas/')

    def test_sin_sesion_va_a_entrar_y_regresa(self):
        respuesta = self.client.get(self.url)
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next={self.url}",
                             fetch_redirect_response=False)

    def test_solo_ve_las_suyas(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url)
        self.assertTemplateUsed(respuesta, 'base.html')  # aviso de sesión por inactividad
        self.assertContains(respuesta, 'Luis Pérez confirmó tu cita')
        self.assertContains(respuesta, '>Nueva</span>')
        self.assertNotContains(respuesta, 'Aviso privado de Beto')
        self.assertContains(respuesta, 'Marcar todas como leídas')

    def test_el_texto_se_escapa(self):
        notificaciones.crear(self.ana, Tipo.MENSAJE, '<script>alert(1)</script> te escribió')
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url)
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        self.assertContains(respuesta, '&lt;script&gt;')

    def test_abrir_marca_leida_y_lleva_a_la_cita(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse('abrir_notificacion', args=[self.de_ana.pk]))
        self.assertRedirects(respuesta, f"{reverse('mis_citas')}#cita-{self.cita.pk}",
                             fetch_redirect_response=False)
        self.de_ana.refresh_from_db()
        self.assertTrue(self.de_ana.leida)

    def test_abrir_la_de_otro_da_404_y_no_la_cambia(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse('abrir_notificacion', args=[self.de_beto.pk]))
        self.assertEqual(respuesta.status_code, 404)
        self.de_beto.refresh_from_db()
        self.assertFalse(self.de_beto.leida)

    def test_el_especialista_va_a_su_pestana_citas(self):
        aviso = notificaciones.cita_solicitada(self.cita)
        self.client.force_login(self.luis)
        respuesta = self.client.get(reverse('abrir_notificacion', args=[aviso.pk]))
        self.assertRedirects(respuesta, f"{reverse('citas_especialista')}#cita-{self.cita.pk}",
                             fetch_redirect_response=False)

    def test_el_mensaje_lleva_a_la_conversacion(self):
        conversacion = Conversacion.objects.create(paciente=self.ana, especialista=self.luis)
        mensaje = Mensaje.objects.create(conversacion=conversacion, remitente=self.luis,
                                         texto='Hola')
        aviso = notificaciones.mensaje_nuevo(mensaje)
        self.assertEqual(notificaciones.enlace_de(aviso),
                         reverse('chat_conversacion', args=[conversacion.pk]))

    def test_marcar_todas_solo_las_suyas(self):
        notificaciones.crear(self.ana, Tipo.MENSAJE, 'Otro')
        self.client.force_login(self.ana)
        respuesta = self.client.post(reverse('marcar_notificaciones'))
        self.assertRedirects(respuesta, self.url, fetch_redirect_response=False)
        self.assertFalse(self.avisos(self.ana).filter(leida=False).exists())
        self.de_beto.refresh_from_db()
        self.assertFalse(self.de_beto.leida)

    def test_marcar_todas_solo_por_post_y_con_csrf(self):
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(reverse('marcar_notificaciones')).status_code, 405)
        con_csrf = Client(enforce_csrf_checks=True)
        con_csrf.force_login(self.ana)
        self.assertEqual(con_csrf.post(reverse('marcar_notificaciones')).status_code, 403)
        self.assertTrue(self.avisos(self.ana).filter(leida=False).exists())

    def test_marcar_todas_sin_sesion_va_a_entrar(self):
        respuesta = self.client.post(reverse('marcar_notificaciones'))
        self.assertTrue(respuesta.url.startswith(reverse('entrar')))
        self.assertTrue(self.avisos(self.ana).filter(leida=False).exists())

    def test_lista_vacia(self):
        self.client.force_login(self.luis)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'No tienes notificaciones.')
        self.assertNotContains(respuesta, 'Marcar todas como leídas')

    def test_ninguna_ruta_devuelve_json(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url)
        self.assertTrue(respuesta['Content-Type'].startswith('text/html'))


# ===== 4. Recordatorio por correo un día antes =====

HOY = date(2026, 11, 29)  # domingo: las citas de "mañana" son del lunes 30


class RecordatoriosTests(NotificacionesBase):

    def setUp(self):
        super().setUp()
        self.cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_avisa_al_paciente_y_al_especialista(self):
        self.assertEqual(notificaciones.enviar_recordatorios(HOY), 2)  # dos correos
        self.assertEqual(sorted(m.to[0] for m in mail.outbox),
                         ['ana@correo-privado.example', 'luis@correo-privado.example'])
        para_ana = next(m for m in mail.outbox if m.to == ['ana@correo-privado.example'])
        self.assertIn('Luis Pérez', para_ana.body)
        self.assertIn('lunes 30 de noviembre a las 9:00', para_ana.body)
        self.assertIn('Mis citas', para_ana.body)
        for correo in mail.outbox:
            self.assertNotIn('Fisioterapia', correo.subject + correo.body)
            self.assertNotIn('fisioterapia', correo.subject + correo.body)

    def test_no_se_envia_dos_veces(self):
        notificaciones.enviar_recordatorios(HOY)
        self.assertEqual(notificaciones.enviar_recordatorios(HOY), 0)
        self.assertEqual(len(mail.outbox), 2)

    def test_si_se_reprograma_se_avisa_otra_vez(self):
        notificaciones.enviar_recordatorios(HOY)
        Cita.objects.filter(pk=self.cita.pk).update(fecha_hora=en_mexico('2026-11-30 11:00'))
        self.assertEqual(notificaciones.enviar_recordatorios(HOY), 2)
        self.assertEqual(len(mail.outbox), 4)

    def test_solo_confirmadas_y_de_manana(self):
        Cita.objects.all().delete()
        crear_cita(self.ana, self.luis, '2026-11-30 10:00', Cita.Estado.SOLICITADA)
        crear_cita(self.beto, self.luis, '2026-11-30 11:00', Cita.Estado.CANCELADA)
        crear_cita(self.beto, self.luis, '2026-12-01 09:00', Cita.Estado.CONFIRMADA)
        crear_cita(self.beto, self.luis, '2026-11-29 12:00', Cita.Estado.CONFIRMADA)
        self.assertEqual(notificaciones.enviar_recordatorios(HOY), 0)
        self.assertEqual(mail.outbox, [])

    def test_los_bordes_del_dia_en_hora_de_mexico(self):
        Cita.objects.all().delete()
        crear_cita(self.ana, self.luis, '2026-11-30 00:00', Cita.Estado.CONFIRMADA)
        crear_cita(self.beto, self.luis, '2026-11-30 23:00', Cita.Estado.CONFIRMADA)
        self.assertEqual(notificaciones.enviar_recordatorios(HOY), 4)  # 2 citas x 2 personas

    def test_cuenta_desactivada_no_recibe(self):
        Usuario.objects.filter(pk=self.ana.pk).update(is_active=False)
        self.assertEqual(notificaciones.enviar_recordatorios(HOY), 1)
        self.assertEqual([m.to for m in mail.outbox], [['luis@correo-privado.example']])
        self.cita.refresh_from_db()
        self.assertIsNone(self.cita.recordatorio_paciente_para)  # a ella no se le mandó

    def test_si_falla_todo_se_intenta_en_la_siguiente_corrida(self):
        with mock.patch('usuarios.notificaciones.send_mail', side_effect=OSError('sin red')):
            with self.assertLogs('usuarios.notificaciones', 'ERROR'):
                self.assertEqual(notificaciones.enviar_recordatorios(HOY), 0)
        self.cita.refresh_from_db()
        self.assertIsNone(self.cita.recordatorio_paciente_para)
        self.assertIsNone(self.cita.recordatorio_especialista_para)
        self.assertEqual(notificaciones.enviar_recordatorios(HOY), 2)

    def test_si_falla_solo_uno_se_reintenta_solo_a_el(self):
        """Al paciente le llega; al especialista le falla. En la siguiente corrida
        solo se le manda al especialista: el paciente no recibe el correo dos veces."""
        enviar_de_verdad = mail.send_mail

        def falla_para_luis(**datos):
            if datos['recipient_list'] == ['luis@correo-privado.example']:
                raise OSError('buzón lleno')
            return enviar_de_verdad(**datos)

        with mock.patch('usuarios.notificaciones.send_mail', side_effect=falla_para_luis):
            with self.assertLogs('usuarios.notificaciones', 'ERROR'):
                self.assertEqual(notificaciones.enviar_recordatorios(HOY), 1)
        self.assertEqual([m.to for m in mail.outbox], [['ana@correo-privado.example']])
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.recordatorio_paciente_para, self.cita.fecha_hora)
        self.assertIsNone(self.cita.recordatorio_especialista_para)

        self.assertEqual(notificaciones.enviar_recordatorios(HOY), 1)
        self.assertEqual([m.to for m in mail.outbox],
                         [['ana@correo-privado.example'], ['luis@correo-privado.example']])
        # Ya están los dos: una tercera corrida no manda nada
        self.assertEqual(notificaciones.enviar_recordatorios(HOY), 0)
        self.assertEqual(len(mail.outbox), 2)

    @mock.patch('usuarios.notificaciones.timezone.localdate', return_value=HOY)
    def test_el_comando(self, _hoy):
        salida = StringIO()
        call_command('enviar_recordatorios', stdout=salida)
        self.assertIn('Recordatorios enviados: 2', salida.getvalue())
        self.assertEqual(len(mail.outbox), 2)
        call_command('enviar_recordatorios', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 2)


# ===== 5. Avisos del Administrador en el panel interno ("Novedades") =====

class NovedadesDelPanelTests(CarpetaTemporalMixin, TestCase):
    """Dos administradores (jefa y otra), Soporte, un especialista pendiente y
    cuentas con is_staff que NO son "el Administrador" (no reciben avisos)."""

    def setUp(self):
        self.jefa = crear_usuario('jefa', 'Jefa', 'Admin', Usuario.Rol.ADMIN,
                                  is_staff=True, is_superuser=True)
        self.otra = crear_usuario('otra', 'Otra', 'Admin', is_staff=True, is_superuser=True)
        self.inactiva = crear_usuario('vieja', 'Vieja', 'Admin', Usuario.Rol.ADMIN,
                                      is_staff=True, is_active=False)
        self.soporte = crear_usuario('soporte1', 'Sofía', 'Soporte', Usuario.Rol.SOPORTE,
                                     is_staff=True)
        self.marta = crear_usuario('marta', 'Marta', 'Ruiz', Usuario.Rol.DOCTOR, is_staff=True)
        PerfilEspecialista.objects.create(
            usuario=self.marta, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
            municipio='Zapopan', estado='Jalisco', direccion='Calle 2')
        self.portada = reverse('admin:index')

    def novedades(self, usuario):
        return Notificacion.objects.filter(usuario=usuario,
                                           tipo__in=Notificacion.TIPOS_DEL_PANEL)

    def incidencia(self, tipo=Incidencia.Tipo.FALLO, **extra):
        return Incidencia.objects.create(
            tipo=tipo, correo_contacto='ana@correo-privado.example',
            descripcion='Me duele la espalda y la app no me deja pedir cita', **extra)

    def escalar(self, incidencia):
        self.client.force_login(self.soporte)
        return self.client.post(reverse('escalar_incidencia', args=[incidencia.pk]),
                                {'escalar-nota': 'Necesita al administrador'})

    # --- Cuándo se crean ---

    def test_solicitud_nueva_avisa_a_cada_administrador(self):
        self.client.force_login(self.marta)
        self.client.post(reverse('enviar_documentos'), {
            'numero_cedula': '12345678',
            'ruta_titulo': imagen_en_memoria(nombre='titulo.jpg'),
            'ruta_cedula': imagen_en_memoria('PNG', 'cedula.png')})
        solicitud = SolicitudVerificacion.objects.get()
        for admin in (self.jefa, self.otra):
            with self.subTest(admin=admin.username):
                aviso = self.novedades(admin).get()
                self.assertEqual(aviso.tipo, Tipo.SOLICITUD_VERIFICACION)
                self.assertEqual(aviso.mensaje,
                                 'Marta Ruiz envió documentos para verificar su perfil.')
                self.assertNotIn('12345678', aviso.mensaje)  # ni la cédula
                self.assertEqual(notificaciones.enlace_de(aviso), reverse(
                    'admin:usuarios_solicitudverificacion_change', args=[solicitud.pk]))
        # Ni Soporte, ni el especialista con is_staff, ni una cuenta desactivada
        for nadie in (self.soporte, self.marta, self.inactiva):
            self.assertFalse(Notificacion.objects.filter(usuario=nadie).exists())

    def test_escalar_una_incidencia_avisa_sin_la_descripcion(self):
        incidencia = self.incidencia()
        self.escalar(incidencia)
        incidencia.refresh_from_db()
        aviso = self.novedades(self.jefa).get()
        self.assertEqual(aviso.tipo, Tipo.INCIDENCIA_ESCALADA)
        self.assertEqual(aviso.mensaje, f'Soporte escaló la incidencia {incidencia.folio} '
                                        '(fallo de la aplicación).')
        self.assertNotIn('espalda', aviso.mensaje)
        self.assertNotIn('Necesita', aviso.mensaje)  # tampoco la nota de Soporte
        self.assertEqual(notificaciones.enlace_de(aviso),
                         reverse('admin:usuarios_incidencia_change', args=[incidencia.pk]))
        self.assertEqual(self.novedades(self.otra).count(), 1)

    def test_escalar_un_reporte_de_usuario_sin_nada_del_chat(self):
        ana = crear_usuario('ana', 'Ana', 'López')
        conversacion = Conversacion.objects.create(paciente=ana, especialista=self.marta)
        Mensaje.objects.create(conversacion=conversacion, remitente=self.marta,
                               texto='Texto privado del chat')
        reporte = self.incidencia(
            Incidencia.Tipo.REPORTE_USUARIO, usuario_reportado=self.marta, reportante=ana,
            motivo_reporte=Incidencia.MotivoReporte.ACOSO,
            origen_reporte=Incidencia.OrigenReporte.CHAT, conversacion=conversacion)
        self.escalar(reporte)
        reporte.refresh_from_db()
        aviso = self.novedades(self.jefa).get()
        self.assertEqual(aviso.tipo, Tipo.REPORTE_ESCALADO)
        self.assertEqual(aviso.mensaje, f'Soporte escaló el reporte de usuario {reporte.folio} '
                                        '(motivo: acoso u ofensas).')
        for privado in ('Texto privado', 'espalda', 'Marta', 'Ana'):
            self.assertNotIn(privado, aviso.mensaje)

    def test_otros_cambios_de_soporte_no_avisan(self):
        incidencia = self.incidencia()
        self.client.force_login(self.soporte)
        self.client.post(reverse('cambiar_estado_incidencia', args=[incidencia.pk]),
                         {'estado': Incidencia.Estado.EN_ATENCION, 'nota': ''})
        self.assertFalse(Notificacion.objects.exists())

    def test_escalar_dos_veces_avisa_una(self):
        incidencia = self.incidencia()
        self.escalar(incidencia)
        self.escalar(incidencia)  # ya estaba escalada: Soporte ya no la cambia
        self.assertEqual(self.novedades(self.jefa).count(), 1)

    def test_no_salen_en_la_campana_de_la_app(self):
        """Son del panel: el administrador no usa la app (el middleware lo manda al panel)."""
        self.escalar(self.incidencia())
        self.client.force_login(self.jefa)
        respuesta = self.client.get(reverse('notificaciones'))
        self.assertRedirects(respuesta, self.portada, fetch_redirect_response=False)

    # --- La portada del panel ---

    def test_la_portada_muestra_novedades_debajo_de_pendientes(self):
        incidencia = self.incidencia()
        self.escalar(incidencia)
        notificaciones.crear(self.jefa, Tipo.MENSAJE, 'Aviso de la app')  # no es del panel
        self.client.force_login(self.jefa)
        html = self.client.get(self.portada).content.decode()
        self.assertIn('<caption>Novedades</caption>', html)
        self.assertLess(html.index('<caption>Pendientes</caption>'),
                        html.index('<caption>Novedades</caption>'))
        self.assertIn(f'Soporte escaló la incidencia {incidencia.folio}', html)
        self.assertIn('<strong>Nueva</strong>', html)
        self.assertIn('Marcar todas como leídas', html)
        self.assertNotIn('Aviso de la app', html)

    def test_solo_las_ultimas_10_y_solo_las_suyas(self):
        Notificacion.objects.bulk_create(
            [Notificacion(usuario=self.jefa, tipo=Tipo.INCIDENCIA_ESCALADA, mensaje=f'Aviso {i}')
             for i in range(12)])
        notificaciones.crear(self.otra, Tipo.INCIDENCIA_ESCALADA, 'Aviso solo de la otra')
        self.client.force_login(self.jefa)
        respuesta = self.client.get(self.portada)
        self.assertEqual(respuesta.content.decode().count('<strong>Nueva</strong>'), 10)
        self.assertNotContains(respuesta, 'Aviso solo de la otra')

    def test_sin_novedades(self):
        self.client.force_login(self.jefa)
        respuesta = self.client.get(self.portada)
        self.assertContains(respuesta, 'Sin novedades.')
        self.assertNotContains(respuesta, 'Marcar todas como leídas')

    def test_el_texto_se_escapa(self):
        notificaciones.crear(self.jefa, Tipo.SOLICITUD_VERIFICACION,
                             '<script>alert(1)</script> envió documentos')
        self.client.force_login(self.jefa)
        respuesta = self.client.get(self.portada)
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        self.assertContains(respuesta, '&lt;script&gt;')

    def test_abrir_marca_leida_y_lleva_al_elemento(self):
        incidencia = self.incidencia()
        self.escalar(incidencia)
        aviso = self.novedades(self.jefa).get()
        self.client.force_login(self.jefa)
        respuesta = self.client.get(reverse('admin:usuarios_notificacion_abrir', args=[aviso.pk]))
        self.assertRedirects(
            respuesta, reverse('admin:usuarios_incidencia_change', args=[incidencia.pk]),
            fetch_redirect_response=False)
        aviso.refresh_from_db()
        self.assertTrue(aviso.leida)
        self.assertFalse(self.novedades(self.otra).get().leida)  # la de la otra sigue nueva
        self.assertContains(self.client.get(self.portada), 'Leída')

    def test_abrir_la_de_otro_da_404(self):
        ajena = notificaciones.crear(self.otra, Tipo.INCIDENCIA_ESCALADA, 'De la otra')
        de_la_app = notificaciones.crear(self.jefa, Tipo.MENSAJE, 'Aviso de la app')
        self.client.force_login(self.jefa)
        for aviso in (ajena, de_la_app):
            with self.subTest(aviso=aviso.mensaje):
                url = reverse('admin:usuarios_notificacion_abrir', args=[aviso.pk])
                self.assertEqual(self.client.get(url).status_code, 404)
                aviso.refresh_from_db()
                self.assertFalse(aviso.leida)

    def test_sin_sesion_de_panel_no_se_abre(self):
        aviso = notificaciones.crear(self.jefa, Tipo.INCIDENCIA_ESCALADA, 'Aviso')
        url = reverse('admin:usuarios_notificacion_abrir', args=[aviso.pk])
        self.assertEqual(self.client.get(url).status_code, 302)  # al login del panel
        self.client.force_login(crear_usuario('ana', 'Ana', 'López'))  # sin is_staff
        self.client.get(url)
        aviso.refresh_from_db()
        self.assertFalse(aviso.leida)

    def test_marcar_todas_solo_las_suyas_y_del_panel(self):
        notificaciones.crear(self.jefa, Tipo.INCIDENCIA_ESCALADA, 'Uno')
        notificaciones.crear(self.jefa, Tipo.SOLICITUD_VERIFICACION, 'Dos')
        de_la_app = notificaciones.crear(self.jefa, Tipo.MENSAJE, 'Aviso de la app')
        de_la_otra = notificaciones.crear(self.otra, Tipo.INCIDENCIA_ESCALADA, 'De la otra')
        self.client.force_login(self.jefa)
        respuesta = self.client.post(reverse('admin:usuarios_notificacion_marcar_leidas'))
        self.assertRedirects(respuesta, self.portada, fetch_redirect_response=False)
        self.assertFalse(self.novedades(self.jefa).filter(leida=False).exists())
        for aviso in (de_la_app, de_la_otra):
            aviso.refresh_from_db()
            self.assertFalse(aviso.leida)

    def test_marcar_todas_solo_por_post_y_con_csrf(self):
        aviso = notificaciones.crear(self.jefa, Tipo.INCIDENCIA_ESCALADA, 'Uno')
        url = reverse('admin:usuarios_notificacion_marcar_leidas')
        self.client.force_login(self.jefa)
        self.assertEqual(self.client.get(url).status_code, 405)
        con_csrf = Client(enforce_csrf_checks=True)
        con_csrf.force_login(self.jefa)
        self.assertEqual(con_csrf.post(url).status_code, 403)
        aviso.refresh_from_db()
        self.assertFalse(aviso.leida)

    def test_se_borran_con_la_incidencia_desde_el_panel(self):
        incidencia = self.incidencia()
        self.escalar(incidencia)
        self.client.force_login(self.jefa)
        respuesta = self.client.post(
            reverse('admin:usuarios_incidencia_delete', args=[incidencia.pk]), {'post': 'yes'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(Incidencia.objects.exists())
        self.assertFalse(Notificacion.objects.exists())


# ===== 6. Textos legales y datos de ejemplo =====

class LegalTests(TestCase):

    def test_los_textos_mencionan_avisos_y_recordatorio(self):
        terminos = ' '.join(p for c in legal.CLAUSULAS_TERMINOS for p in c.parrafos)
        privacidad = ' '.join(p for c in legal.CLAUSULAS_PRIVACIDAD for p in c.parrafos)
        self.assertIn('campana', terminos)
        self.assertIn('recordatorio', terminos)
        self.assertIn('avisos de la aplicación', privacidad)
        self.assertIn('recordatorio', privacidad)


@override_settings(DEBUG=True)
class DatosEjemploTests(TestCase):

    def test_crea_avisos_para_ana_y_laura_sin_duplicar(self):
        call_command('datos_ejemplo', stdout=StringIO())
        call_command('datos_ejemplo', stdout=StringIO())  # otra vez: no duplica
        ana = Usuario.objects.get(username='ejemplo_ana')
        laura = Usuario.objects.get(username='ejemplo_laura')
        avisos_ana = Notificacion.objects.filter(usuario=ana)
        avisos_laura = Notificacion.objects.filter(usuario=laura)
        self.assertEqual(avisos_ana.count(), 4)
        self.assertEqual(avisos_laura.count(), 3)
        self.assertTrue(avisos_ana.filter(leida=False).exists())
        self.assertTrue(avisos_ana.filter(leida=True).exists())
        self.assertTrue(avisos_laura.filter(leida=False).exists())
        self.assertEqual(avisos_ana.filter(tipo=Tipo.MENSAJE).count(), 1)
        # Solo las cuentas de ejemplo que pidió la tarea tienen avisos
        self.assertEqual(Notificacion.objects.exclude(usuario__in=[ana, laura]).count(), 0)
