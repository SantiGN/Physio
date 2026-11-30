"""Pruebas de los avisos de incidencias y reportes de usuario (RF-12 + RF-18).

- Incidencia o reporte nuevo: a cada cuenta activa de Soporte.
- Escalada que resuelve el administrador: a la cuenta de Soporte que la escaló.
- Resuelta (Soporte o administrador): a quien la envió, si tenía cuenta.
- La persona reportada nunca recibe aviso, y ningún texto lleva datos del reporte.

Correr solo estas: python manage.py test usuarios.tests_avisos_soporte --noinput
"""
from django.test import Client, TestCase
from django.urls import reverse

from . import legal, notificaciones
from .models import (
    Conversacion, Incidencia, Mensaje, Notificacion, PerfilEspecialista, Usuario,
)

CONTRASENA = 'Fisio-2026-segura'
Tipo = Notificacion.Tipo
Estado = Incidencia.Estado
DESCRIPCION = 'Me duele la espalda y la app no me deja pedir cita'
TEXTO_CHAT = 'Texto privado del chat'


def crear_usuario(usuario, nombre, apellido, rol=Usuario.Rol.PACIENTE, **extra):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=rol, **extra)


class AvisosSoporteBase(TestCase):
    """Dos cuentas de Soporte (y una desactivada), una administradora, Ana (paciente
    que reporta) y Luis (especialista reportado, con perfil público)."""

    def setUp(self):
        self.soporte1 = crear_usuario('soporte1', 'Sofía', 'Soporte', Usuario.Rol.SOPORTE)
        self.soporte2 = crear_usuario('soporte2', 'Saúl', 'Soporte', Usuario.Rol.SOPORTE)
        self.baja = crear_usuario('soporte_baja', 'Bruno', 'Baja', Usuario.Rol.SOPORTE,
                                  is_active=False)
        self.admin = crear_usuario('jefa', 'Jefa', 'Admin', Usuario.Rol.ADMIN,
                                   is_staff=True, is_superuser=True)
        self.ana = crear_usuario('ana', 'Ana', 'López')
        self.beto = crear_usuario('beto', 'Beto', 'Ríos')
        self.luis = crear_usuario('luis', 'Luis', 'Pérez', Usuario.Rol.DOCTOR)
        self.perfil = PerfilEspecialista.objects.create(
            usuario=self.luis, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
            municipio='Zapopan', estado='Jalisco', direccion='Calle 1',
            estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)

    def avisos(self, usuario, tipo=None):
        consulta = Notificacion.objects.filter(usuario=usuario)
        return consulta.filter(tipo=tipo) if tipo else consulta

    def incidencia(self, **extra):
        extra.setdefault('tipo', Incidencia.Tipo.FALLO)
        extra.setdefault('correo_contacto', 'ana@correo-privado.example')
        extra.setdefault('descripcion', DESCRIPCION)
        return Incidencia.objects.create(**extra)

    def reporte(self, **extra):
        return self.incidencia(
            tipo=Incidencia.Tipo.REPORTE_USUARIO, reportante=self.ana,
            usuario_reportado=self.luis, motivo_reporte=Incidencia.MotivoReporte.ACOSO,
            origen_reporte=Incidencia.OrigenReporte.PERFIL, **extra)

    def soporte_cambia(self, usuario, incidencia, estado, nota=''):
        self.client.force_login(usuario)
        return self.client.post(
            reverse('cambiar_estado_incidencia', args=[incidencia.pk]),
            {'estado': estado, 'nota': nota})

    def soporte_escala(self, usuario, incidencia):
        self.client.force_login(usuario)
        return self.client.post(reverse('escalar_incidencia', args=[incidencia.pk]),
                                {'escalar-nota': 'Necesita al administrador'})

    def admin_resuelve(self, incidencia, nota='Ya quedó.'):
        self.client.force_login(self.admin)
        return self.client.post(
            reverse('admin:usuarios_incidencia_change', args=[incidencia.pk]),
            {'estado': Estado.RESUELTA, 'agregar_nota': nota})


# ===== 1. Incidencia o reporte nuevo: a Soporte =====

class IncidenciaNuevaTests(AvisosSoporteBase):

    def enviar_incidencia(self, usuario=None):
        if usuario:
            self.client.force_login(usuario)
        return self.client.post(reverse('reportar_incidencia', args=['fallo']), {
            'descripcion': DESCRIPCION, 'correo_contacto': 'ana@correo-privado.example'})

    def test_incidencia_con_sesion_avisa_a_cada_soporte_activo(self):
        self.enviar_incidencia(self.ana)
        incidencia = Incidencia.objects.get()
        for soporte in (self.soporte1, self.soporte2):
            with self.subTest(soporte=soporte.username):
                aviso = self.avisos(soporte).get()
                self.assertEqual(aviso.tipo, Tipo.INCIDENCIA_NUEVA)
                self.assertEqual(aviso.incidencia, incidencia)
                self.assertFalse(aviso.leida)
                self.assertEqual(
                    aviso.mensaje,
                    f'Nuevo en Soporte: incidencia {incidencia.folio} (fallo de la aplicación).')
        # Ni la cuenta desactivada, ni quien la envió, ni la administradora
        for nadie in (self.baja, self.ana, self.admin, self.luis):
            self.assertFalse(self.avisos(nadie).exists(), nadie.username)

    def test_incidencia_sin_sesion_tambien_avisa(self):
        self.enviar_incidencia()
        self.assertEqual(Notificacion.objects.filter(tipo=Tipo.INCIDENCIA_NUEVA).count(), 2)

    def test_incidencia_con_errores_no_avisa(self):
        self.client.post(reverse('reportar_incidencia', args=['fallo']), {'descripcion': ''})
        self.assertFalse(Notificacion.objects.exists())

    def test_reporte_de_usuario_avisa_sin_decir_quien_ni_a_quien(self):
        self.client.force_login(self.ana)
        respuesta = self.client.post(
            reverse('reportar_especialista', args=[self.perfil.pk]),
            {'motivo': Incidencia.MotivoReporte.ACOSO, 'descripcion': DESCRIPCION})
        self.assertEqual(respuesta.status_code, 302)
        reporte = Incidencia.objects.get()
        aviso = self.avisos(self.soporte1).get()
        self.assertEqual(aviso.mensaje, f'Nuevo en Soporte: reporte de usuario {reporte.folio} '
                                        '(motivo: acoso u ofensas).')
        for privado in ('Ana', 'López', 'ana', 'Luis', 'Pérez', 'luis', 'espalda'):
            self.assertNotIn(privado, aviso.mensaje)
        self.assertEqual(self.avisos(self.soporte2).count(), 1)
        # La persona reportada y quien reporta no reciben nada
        self.assertFalse(self.avisos(self.luis).exists())
        self.assertFalse(self.avisos(self.ana).exists())

    def test_reporte_desde_un_chat_no_lleva_nada_de_la_conversacion(self):
        conversacion = Conversacion.objects.create(paciente=self.ana, especialista=self.luis)
        Mensaje.objects.create(conversacion=conversacion, remitente=self.luis, texto=TEXTO_CHAT)
        self.client.force_login(self.ana)
        self.client.post(reverse('reportar_chat', args=[conversacion.pk]),
                         {'motivo': Incidencia.MotivoReporte.SPAM, 'descripcion': DESCRIPCION})
        aviso = self.avisos(self.soporte1).get()
        self.assertIn('spam o estafa', aviso.mensaje)
        self.assertNotIn(TEXTO_CHAT, aviso.mensaje)
        self.assertFalse(self.avisos(self.luis).exists())

    def test_reporte_rechazado_por_los_limites_no_avisa(self):
        self.client.force_login(self.ana)
        datos = {'motivo': Incidencia.MotivoReporte.ACOSO, 'descripcion': DESCRIPCION}
        url = reverse('reportar_especialista', args=[self.perfil.pk])
        self.client.post(url, datos)
        self.client.post(url, datos)  # ya hay uno abierto con esta persona: 409
        self.assertEqual(self.avisos(self.soporte1).count(), 1)

    def test_sin_cuentas_de_soporte_no_pasa_nada(self):
        Usuario.objects.filter(rol=Usuario.Rol.SOPORTE).delete()
        self.enviar_incidencia(self.ana)
        self.assertEqual(Incidencia.objects.count(), 1)
        self.assertFalse(Notificacion.objects.exists())


# ===== 2. Escalada que el administrador resuelve: a quien la escaló =====

class EscaladaResueltaTests(AvisosSoporteBase):

    def test_se_guarda_quien_la_escalo(self):
        incidencia = self.incidencia()
        self.soporte_escala(self.soporte1, incidencia)
        incidencia.refresh_from_db()
        self.assertEqual(incidencia.escalada_por, self.soporte1)
        # El administrador la toma y cambia atendida_por, pero escalada_por no se pierde
        self.admin_resuelve(incidencia)
        incidencia.refresh_from_db()
        self.assertEqual(incidencia.atendida_por, self.admin)
        self.assertEqual(incidencia.escalada_por, self.soporte1)

    def test_el_administrador_resuelve_y_avisa_solo_a_quien_la_escalo(self):
        incidencia = self.incidencia()
        self.soporte_escala(self.soporte1, incidencia)
        self.admin_resuelve(incidencia)
        aviso = self.avisos(self.soporte1, Tipo.ESCALADA_RESUELTA).get()
        self.assertEqual(
            aviso.mensaje, 'El administrador resolvió lo que escalaste: '
                           f'incidencia {incidencia.folio} (fallo de la aplicación).')
        self.assertEqual(aviso.incidencia, incidencia)
        self.assertFalse(aviso.leida)
        # La otra cuenta de Soporte no recibe este aviso
        self.assertFalse(self.avisos(self.soporte2, Tipo.ESCALADA_RESUELTA).exists())

    def test_el_texto_no_lleva_la_descripcion_ni_las_notas(self):
        reporte = self.reporte()
        self.soporte_escala(self.soporte1, reporte)
        self.admin_resuelve(reporte, nota='Nota privada del administrador')
        aviso = self.avisos(self.soporte1, Tipo.ESCALADA_RESUELTA).get()
        self.assertIn('reporte de usuario', aviso.mensaje)
        for privado in (DESCRIPCION, 'espalda', 'Necesita', 'Nota privada', 'Luis', 'Ana'):
            self.assertNotIn(privado, aviso.mensaje)

    def test_otros_estados_del_administrador_no_avisan_a_soporte(self):
        incidencia = self.incidencia()
        self.soporte_escala(self.soporte1, incidencia)
        self.client.force_login(self.admin)
        self.client.post(reverse('admin:usuarios_incidencia_change', args=[incidencia.pk]),
                         {'estado': Estado.EN_ATENCION, 'agregar_nota': 'La reviso'})
        self.assertFalse(self.avisos(self.soporte1, Tipo.ESCALADA_RESUELTA).exists())

    def test_si_soporte_ya_no_esta_activa_no_se_avisa(self):
        incidencia = self.incidencia()
        self.soporte_escala(self.soporte1, incidencia)
        Usuario.objects.filter(pk=self.soporte1.pk).update(is_active=False)
        self.admin_resuelve(incidencia)
        self.assertFalse(self.avisos(self.soporte1).filter(
            tipo=Tipo.ESCALADA_RESUELTA).exists())

    def test_si_se_borra_la_cuenta_que_escalo_no_falla(self):
        incidencia = self.incidencia()
        self.soporte_escala(self.soporte1, incidencia)
        self.soporte1.delete()
        self.assertEqual(self.admin_resuelve(incidencia).status_code, 302)
        incidencia.refresh_from_db()
        self.assertEqual(incidencia.estado, Estado.RESUELTA)
        self.assertIsNone(incidencia.escalada_por)
        self.assertFalse(Notificacion.objects.filter(tipo=Tipo.ESCALADA_RESUELTA).exists())

    def test_una_resuelta_por_soporte_no_manda_aviso_de_escalada(self):
        incidencia = self.incidencia()
        self.soporte_cambia(self.soporte1, incidencia, Estado.RESUELTA, 'Listo')
        self.assertFalse(Notificacion.objects.filter(tipo=Tipo.ESCALADA_RESUELTA).exists())

    def test_se_vuelve_a_escalar_y_el_aviso_va_a_la_ultima_que_escalo(self):
        incidencia = self.incidencia()
        self.soporte_escala(self.soporte1, incidencia)
        self.client.force_login(self.admin)
        self.client.post(reverse('admin:usuarios_incidencia_change', args=[incidencia.pk]),
                         {'estado': Estado.ABIERTA, 'agregar_nota': 'Que la vea Soporte'})
        self.soporte_escala(self.soporte2, incidencia)
        self.admin_resuelve(incidencia)
        self.assertFalse(self.avisos(self.soporte1, Tipo.ESCALADA_RESUELTA).exists())
        self.assertEqual(self.avisos(self.soporte2, Tipo.ESCALADA_RESUELTA).count(), 1)


# ===== 3. Resuelta: a quien la envió =====

class IncidenciaResueltaTests(AvisosSoporteBase):

    def test_soporte_resuelve_y_avisa_a_quien_la_envio(self):
        incidencia = self.incidencia(reportante=self.ana)
        self.soporte_cambia(self.soporte1, incidencia, Estado.RESUELTA, 'Listo')
        aviso = self.avisos(self.ana).get()
        self.assertEqual(aviso.tipo, Tipo.INCIDENCIA_RESUELTA)
        self.assertEqual(
            aviso.mensaje,
            f'Quedó resuelto tu envío: incidencia {incidencia.folio} (fallo de la aplicación).')
        self.assertNotIn('Listo', aviso.mensaje)  # tampoco la nota de Soporte
        self.assertNotIn(DESCRIPCION, aviso.mensaje)
        # Nadie más recibe aviso: ni Soporte ni la administradora ni otro paciente
        for nadie in (self.soporte1, self.soporte2, self.admin, self.beto):
            self.assertFalse(self.avisos(nadie).exists(), nadie.username)

    def test_el_administrador_resuelve_una_escalada_y_avisa_a_las_dos_partes(self):
        incidencia = self.incidencia(reportante=self.ana)
        self.soporte_escala(self.soporte1, incidencia)
        self.admin_resuelve(incidencia)
        self.assertEqual(self.avisos(self.ana, Tipo.INCIDENCIA_RESUELTA).count(), 1)
        self.assertEqual(self.avisos(self.soporte1, Tipo.ESCALADA_RESUELTA).count(), 1)

    def test_sin_cuenta_no_hay_aviso(self):
        incidencia = self.incidencia(reportante=None)  # enviada sin sesión
        self.soporte_cambia(self.soporte1, incidencia, Estado.RESUELTA)
        self.assertFalse(Notificacion.objects.exists())

    def test_cuenta_desactivada_no_recibe(self):
        Usuario.objects.filter(pk=self.ana.pk).update(is_active=False)
        incidencia = self.incidencia(reportante=self.ana)
        self.soporte_cambia(self.soporte1, incidencia, Estado.RESUELTA)
        self.assertFalse(self.avisos(self.ana).exists())

    def test_reporte_de_usuario_avisa_a_quien_reporto_nunca_al_reportado(self):
        reporte = self.reporte()
        self.soporte_cambia(self.soporte1, reporte, Estado.RESUELTA, 'Se descarta')
        aviso = self.avisos(self.ana).get()
        self.assertEqual(aviso.mensaje, f'Quedó resuelto tu envío: reporte de usuario '
                                        f'{reporte.folio} (motivo: acoso u ofensas).')
        for privado in ('Luis', 'Pérez', 'espalda', 'Se descarta'):
            self.assertNotIn(privado, aviso.mensaje)
        self.assertFalse(self.avisos(self.luis).exists())

    def test_quien_reporto_es_un_administrador_no_recibe(self):
        """El administrador no usa la app: no vería el aviso."""
        incidencia = self.incidencia(reportante=self.admin)
        self.soporte_cambia(self.soporte1, incidencia, Estado.RESUELTA)
        self.assertFalse(self.avisos(self.admin).exists())

    def test_pasos_que_no_son_resolver_no_avisan(self):
        incidencia = self.incidencia(reportante=self.ana)
        self.soporte_cambia(self.soporte1, incidencia, Estado.EN_ATENCION)
        self.soporte_escala(self.soporte1, incidencia)
        self.assertFalse(self.avisos(self.ana).exists())


# ===== No duplicar =====

class SinDuplicadosTests(AvisosSoporteBase):

    def test_guardar_otra_vez_la_resuelta_desde_el_panel_no_repite(self):
        incidencia = self.incidencia(reportante=self.ana)
        self.soporte_escala(self.soporte1, incidencia)
        self.admin_resuelve(incidencia)
        self.admin_resuelve(incidencia, nota='Otra nota sin cambiar el estado')
        self.admin_resuelve(incidencia, nota='')
        self.assertEqual(self.avisos(self.ana, Tipo.INCIDENCIA_RESUELTA).count(), 1)
        self.assertEqual(self.avisos(self.soporte1, Tipo.ESCALADA_RESUELTA).count(), 1)

    def test_resolver_dos_veces_con_cambiar_estado_no_repite(self):
        incidencia = self.incidencia(reportante=self.ana)
        self.assertTrue(incidencia.cambiar_estado(Estado.RESUELTA, self.soporte1))
        self.assertTrue(incidencia.cambiar_estado(Estado.RESUELTA, self.admin,
                                                  solo_si_soporte=False))
        self.assertEqual(self.avisos(self.ana).count(), 1)

    def test_soporte_no_puede_resolver_una_ya_resuelta_ni_se_avisa_otra_vez(self):
        incidencia = self.incidencia(reportante=self.ana)
        self.soporte_cambia(self.soporte1, incidencia, Estado.RESUELTA)
        self.soporte_cambia(self.soporte2, incidencia, Estado.RESUELTA)
        self.assertEqual(self.avisos(self.ana).count(), 1)

    def test_si_se_reabre_y_se_vuelve_a_resolver_si_es_otro_cambio(self):
        """Resolver, reabrir y resolver otra vez SÍ es un cambio nuevo de estado."""
        incidencia = self.incidencia(reportante=self.ana)
        incidencia.cambiar_estado(Estado.RESUELTA, self.soporte1)
        incidencia.cambiar_estado(Estado.ABIERTA, self.admin, solo_si_soporte=False)
        incidencia.cambiar_estado(Estado.RESUELTA, self.soporte1, solo_si_soporte=False)
        self.assertEqual(self.avisos(self.ana).count(), 2)

    def test_si_el_cambio_falla_no_queda_aviso(self):
        incidencia = self.incidencia(reportante=self.ana)
        incidencia.cambiar_estado(Estado.ESCALADA, self.soporte1)
        # Soporte ya no puede cambiarla: devuelve False y no avisa
        self.assertFalse(incidencia.cambiar_estado(Estado.RESUELTA, self.soporte2))
        self.assertFalse(Notificacion.objects.filter(tipo=Tipo.INCIDENCIA_RESUELTA).exists())

    def test_el_aviso_de_escalada_a_administradores_sigue_igual(self):
        incidencia = self.incidencia()
        self.soporte_escala(self.soporte1, incidencia)
        self.assertEqual(self.avisos(self.admin, Tipo.INCIDENCIA_ESCALADA).count(), 1)


# ===== A dónde lleva cada aviso y quién lo ve =====

class EnlacesTests(AvisosSoporteBase):

    def test_incidencia_nueva_lleva_al_detalle_que_soporte_puede_abrir(self):
        incidencia = self.incidencia()
        notificaciones.incidencia_nueva(incidencia)
        aviso = self.avisos(self.soporte1).get()
        self.assertEqual(notificaciones.enlace_de(aviso),
                         reverse('detalle_incidencia', args=[incidencia.pk]))
        self.client.force_login(self.soporte1)
        abrir = self.client.get(reverse('abrir_notificacion', args=[aviso.pk]))
        self.assertRedirects(abrir, reverse('detalle_incidencia', args=[incidencia.pk]))
        aviso.refresh_from_db()
        self.assertTrue(aviso.leida)

    def test_escalada_resuelta_lleva_al_detalle_aunque_este_resuelta(self):
        incidencia = self.incidencia()
        self.soporte_escala(self.soporte1, incidencia)
        self.admin_resuelve(incidencia)
        aviso = self.avisos(self.soporte1, Tipo.ESCALADA_RESUELTA).get()
        url = notificaciones.enlace_de(aviso)
        self.assertEqual(url, reverse('detalle_incidencia', args=[incidencia.pk]))
        self.client.force_login(self.soporte1)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_resuelta_lleva_a_mis_reportes_que_quien_la_envio_puede_abrir(self):
        incidencia = self.incidencia(reportante=self.ana)
        self.soporte_cambia(self.soporte1, incidencia, Estado.RESUELTA)
        aviso = self.avisos(self.ana).get()
        self.assertEqual(notificaciones.enlace_de(aviso), reverse('mis_reportes'))
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse('abrir_notificacion', args=[aviso.pk]),
                                    follow=True)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, incidencia.folio)

    def test_los_enlaces_no_llevan_al_panel_del_administrador(self):
        for incidencia in (self.incidencia(reportante=self.ana), self.reporte()):
            notificaciones.incidencia_nueva(incidencia)
            incidencia.cambiar_estado(Estado.RESUELTA, self.soporte1)
        for aviso in Notificacion.objects.filter(tipo__in=(Tipo.INCIDENCIA_NUEVA,
                                                           Tipo.INCIDENCIA_RESUELTA)):
            self.assertNotIn(reverse('admin:index'), notificaciones.enlace_de(aviso))

    def test_no_son_avisos_del_panel_del_administrador(self):
        for tipo in (Tipo.INCIDENCIA_NUEVA, Tipo.ESCALADA_RESUELTA, Tipo.INCIDENCIA_RESUELTA):
            self.assertNotIn(tipo, Notificacion.TIPOS_DEL_PANEL)

    def test_otro_usuario_recibe_404_al_abrir_el_aviso(self):
        incidencia = self.incidencia(reportante=self.ana)
        self.soporte_cambia(self.soporte1, incidencia, Estado.RESUELTA)
        aviso = self.avisos(self.ana).get()
        for otro in (self.beto, self.luis, self.soporte2):
            with self.subTest(otro=otro.username):
                self.client.force_login(otro)
                self.assertEqual(
                    self.client.get(reverse('abrir_notificacion', args=[aviso.pk])).status_code,
                    404)
        aviso.refresh_from_db()
        self.assertFalse(aviso.leida)

    def test_otro_soporte_ve_solo_los_suyos_en_la_lista(self):
        notificaciones.crear(self.soporte2, Tipo.MENSAJE, 'Aviso privado de Saúl')
        notificaciones.incidencia_nueva(self.incidencia())
        self.client.force_login(self.soporte1)
        respuesta = self.client.get(reverse('notificaciones'))
        self.assertContains(respuesta, 'Nuevo en Soporte')
        self.assertNotContains(respuesta, 'Aviso privado de Saúl')

    def test_la_persona_reportada_no_ve_nada_en_su_lista(self):
        self.client.force_login(self.ana)
        self.client.post(reverse('reportar_especialista', args=[self.perfil.pk]),
                         {'motivo': Incidencia.MotivoReporte.ACOSO, 'descripcion': DESCRIPCION})
        reporte = Incidencia.objects.get()
        self.soporte_cambia(self.soporte1, reporte, Estado.RESUELTA)
        # Otro navegador: así no le llega el mensaje "quedó resuelta" que vio Soporte
        navegador = Client()
        navegador.force_login(self.luis)
        self.assertNotContains(navegador.get(reverse('notificaciones')), reporte.folio)
        self.assertFalse(self.avisos(self.luis).exists())


# ===== Campana de Soporte, legal y admin =====

class CampanaYLegalTests(AvisosSoporteBase):

    def test_soporte_ve_la_campana_con_el_numero_de_avisos(self):
        notificaciones.incidencia_nueva(self.incidencia())
        self.client.force_login(self.soporte1)
        respuesta = self.client.get(reverse('panel_soporte'))
        self.assertContains(respuesta, 'barra-campana')
        self.assertContains(respuesta, 'Notificaciones: 1 sin leer')

    def test_el_administrador_sigue_sin_campana_ni_pagina_de_la_app(self):
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.get(reverse('notificaciones')),
                             reverse('admin:index'), fetch_redirect_response=False)

    def test_los_tipos_nuevos_tienen_etiqueta_con_texto(self):
        etiquetas = dict(Notificacion.Tipo.choices)
        self.assertEqual(etiquetas['incidencia_nueva'], 'Incidencia nueva')
        self.assertEqual(etiquetas['escalada_resuelta'], 'Incidencia escalada resuelta')
        self.assertEqual(etiquetas['incidencia_resuelta'], 'Incidencia resuelta')

    def test_se_borran_con_la_incidencia(self):
        incidencia = self.incidencia(reportante=self.ana)
        notificaciones.incidencia_nueva(incidencia)
        incidencia.cambiar_estado(Estado.RESUELTA, self.soporte1)
        self.assertEqual(Notificacion.objects.count(), 3)
        incidencia.delete()
        self.assertFalse(Notificacion.objects.exists())

    def test_los_textos_legales_mencionan_los_avisos_de_incidencias(self):
        texto = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_TERMINOS)
        self.assertIn('Soporte', texto)
        self.assertIn('queda resuelto', texto)
        privacidad = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_PRIVACIDAD)
        self.assertIn('qué cuenta de Soporte la escaló', privacidad)

    def test_el_campo_escalada_por_no_se_edita_desde_un_formulario(self):
        self.assertFalse(Incidencia._meta.get_field('escalada_por').editable)
        self.client.force_login(self.admin)
        incidencia = self.incidencia()
        self.client.post(reverse('admin:usuarios_incidencia_change', args=[incidencia.pk]),
                         {'estado': Estado.ABIERTA, 'escalada_por': self.beto.pk})
        incidencia.refresh_from_db()
        self.assertIsNone(incidencia.escalada_por)
