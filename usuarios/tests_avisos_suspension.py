"""Pruebas de la cancelación de citas al suspender una cuenta, con aviso a la otra persona.

Suspender = desactivar la cuenta (is_active) desde el panel interno. Sus citas futuras
solicitadas o confirmadas se cancelan y la otra persona recibe un aviso.

Correr solo estas: python manage.py test usuarios.tests_avisos_suspension --noinput
"""
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

from django.forms import MultiWidget
from django.test import Client, TestCase
from django.urls import reverse

from . import citas, legal, notificaciones
from .models import Cita, Notificacion, PerfilEspecialista, Usuario

CONTRASENA = 'Fisio-2026-segura'
MEXICO = ZoneInfo('America/Mexico_City')
# "Ahora" fijo: lunes 23 de noviembre de 2026, 10:30 en México
AHORA = datetime(2026, 11, 23, 10, 30, tzinfo=MEXICO)
Tipo = Notificacion.Tipo
Estado = Cita.Estado


def en_mexico(texto):
    return datetime.fromisoformat(texto).replace(tzinfo=MEXICO)


def crear_usuario(usuario, nombre, apellido, rol=Usuario.Rol.PACIENTE, **extra):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=rol, **extra)


def crear_especialista(usuario, nombre, apellido):
    doctor = crear_usuario(usuario, nombre, apellido, Usuario.Rol.DOCTOR)
    PerfilEspecialista.objects.create(
        usuario=doctor, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
        municipio='Zapopan', estado='Jalisco', direccion='Calle 1',
        estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)
    return doctor


def datos_del_formulario(formulario):
    """Lo que el navegador mandaría al guardar el formulario tal como está: cada campo con
    su valor actual (los casilleros apagados y los vacíos no se mandan; la fecha de
    registro va partida en fecha y hora, como en el panel)."""
    datos = {}
    for nombre, campo in formulario.fields.items():
        valor = formulario[nombre].value()
        if isinstance(campo.widget, MultiWidget):
            for numero, parte in enumerate(campo.widget.decompress(valor)):
                datos[f'{nombre}_{numero}'] = '' if parte is None else parte
        elif valor not in (None, '', False, [], ()):
            datos[nombre] = 'on' if valor is True else valor
    return datos


class SuspensionBase(TestCase):
    """Ana y Beto (pacientes), Luis y Marta (especialistas) y la administradora.
    "Ahora" es el lunes 23 de noviembre a las 10:30."""

    def setUp(self):
        parche = mock.patch('usuarios.agenda.ahora_local', return_value=AHORA)
        parche.start()
        self.addCleanup(parche.stop)
        self.ana = crear_usuario('ana', 'Ana', 'López')
        self.beto = crear_usuario('beto', 'Beto', 'Ríos')
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        self.marta = crear_especialista('marta', 'Marta', 'Ruiz')
        self.admin = crear_usuario('jefa', 'Jefa', 'Admin', Usuario.Rol.ADMIN,
                                   is_staff=True, is_superuser=True)

    def cita(self, paciente, especialista, cuando, estado=Estado.CONFIRMADA):
        return Cita.objects.create(paciente=paciente, especialista=especialista,
                                   fecha_hora=en_mexico(cuando), estado=estado)

    def avisos(self, usuario):
        return Notificacion.objects.filter(usuario=usuario)

    def suspender_desde_el_panel(self, usuario):
        """Desmarca 'Activo' en el formulario de la cuenta, como lo hace el administrador."""
        self.client.force_login(self.admin)
        url = reverse('admin:usuarios_usuario_change', args=[usuario.pk])
        formulario = self.client.get(url).context['adminform'].form
        datos = datos_del_formulario(formulario)
        datos.pop('is_active', None)
        respuesta = self.client.post(url, datos)
        errores = respuesta.context['adminform'].form.errors if respuesta.status_code == 200 else ''
        self.assertEqual(respuesta.status_code, 302, f'el formulario no se guardó: {errores}')
        usuario.refresh_from_db()
        self.assertFalse(usuario.is_active)
        return respuesta


class CancelarPorSuspensionTests(SuspensionBase):

    def test_suspender_un_especialista_cancela_sus_citas_futuras_y_avisa_a_los_pacientes(self):
        solicitada = self.cita(self.ana, self.luis, '2026-11-30 09:00', Estado.SOLICITADA)
        confirmada = self.cita(self.beto, self.luis, '2026-12-07 09:00')
        self.suspender_desde_el_panel(self.luis)
        for cita in (solicitada, confirmada):
            cita.refresh_from_db()
            self.assertEqual(cita.estado, Estado.CANCELADA)
        aviso = self.avisos(self.ana).get()
        self.assertEqual(aviso.tipo, Tipo.CITA_CANCELADA)
        self.assertEqual(aviso.cita, solicitada)
        self.assertEqual(
            aviso.mensaje,
            'La cuenta de Luis Pérez ya no está disponible en Physio y se canceló la cita '
            'del lunes 30 de noviembre a las 9:00. El horario quedó libre.')
        self.assertEqual(self.avisos(self.beto).count(), 1)

    def test_suspender_un_paciente_avisa_a_cada_especialista(self):
        con_luis = self.cita(self.ana, self.luis, '2026-11-30 09:00')
        con_marta = self.cita(self.ana, self.marta, '2026-12-01 09:00', Estado.SOLICITADA)
        self.suspender_desde_el_panel(self.ana)
        for cita, especialista in ((con_luis, self.luis), (con_marta, self.marta)):
            with self.subTest(especialista=especialista.username):
                cita.refresh_from_db()
                self.assertEqual(cita.estado, Estado.CANCELADA)
                aviso = self.avisos(especialista).get()
                self.assertEqual(aviso.tipo, Tipo.CITA_CANCELADA)
                self.assertIn('La cuenta de Ana López ya no está disponible', aviso.mensaje)
        self.assertFalse(self.avisos(self.ana).exists())  # a quien se suspende no se le avisa

    def test_el_aviso_no_dice_el_motivo_ni_nada_de_un_reporte(self):
        self.cita(self.ana, self.luis, '2026-11-30 09:00')
        self.suspender_desde_el_panel(self.luis)
        mensaje = self.avisos(self.ana).get().mensaje.lower()
        for prohibida in ('suspend', 'report', 'motivo', 'incumpl', 'foto', 'acoso'):
            self.assertNotIn(prohibida, mensaje)

    def test_solo_se_cancelan_las_futuras_que_ocupan_horario(self):
        pasada = self.cita(self.ana, self.luis, '2026-11-16 09:00')  # ya pasó
        completada = self.cita(self.ana, self.luis, '2026-11-09 09:00', Estado.COMPLETADA)
        rechazada = self.cita(self.beto, self.luis, '2026-12-14 09:00', Estado.RECHAZADA)
        cancelada = self.cita(self.ana, self.luis, '2026-12-21 09:00', Estado.CANCELADA)
        futura = self.cita(self.beto, self.luis, '2026-12-28 09:00')
        self.suspender_desde_el_panel(self.luis)
        for cita, esperado in ((pasada, Estado.CONFIRMADA), (completada, Estado.COMPLETADA),
                               (rechazada, Estado.RECHAZADA), (cancelada, Estado.CANCELADA),
                               (futura, Estado.CANCELADA)):
            cita.refresh_from_db()
            self.assertEqual(cita.estado, esperado, cita.fecha_hora)
        # Solo la futura avisó
        self.assertEqual(Notificacion.objects.count(), 1)
        self.assertEqual(self.avisos(self.beto).get().cita, futura)

    def test_no_toca_las_citas_de_otras_cuentas(self):
        ajena = self.cita(self.beto, self.marta, '2026-11-30 09:00')
        self.cita(self.ana, self.luis, '2026-11-30 10:00')
        self.suspender_desde_el_panel(self.luis)
        ajena.refresh_from_db()
        self.assertEqual(ajena.estado, Estado.CONFIRMADA)
        self.assertFalse(self.avisos(self.beto).exists())
        self.assertFalse(self.avisos(self.marta).exists())

    def test_el_horario_cancelado_queda_libre_para_otra_cita(self):
        self.cita(self.ana, self.luis, '2026-11-30 09:00')
        self.suspender_desde_el_panel(self.luis)
        self.assertFalse(Cita.objects.filter(especialista=self.luis,
                                             ocupa_horario=True).exists())

    def test_cuenta_sin_citas_no_avisa_a_nadie(self):
        self.suspender_desde_el_panel(self.luis)
        self.assertFalse(Notificacion.objects.exists())

    def test_la_otra_cuenta_desactivada_no_recibe_aviso(self):
        cita = self.cita(self.ana, self.luis, '2026-11-30 09:00')
        Usuario.objects.filter(pk=self.ana.pk).update(is_active=False)
        self.suspender_desde_el_panel(self.luis)
        cita.refresh_from_db()
        self.assertEqual(cita.estado, Estado.CANCELADA)
        self.assertFalse(Notificacion.objects.exists())


class SoloAlSuspenderTests(SuspensionBase):

    def setUp(self):
        super().setUp()
        self.cita_ana = self.cita(self.ana, self.luis, '2026-11-30 09:00')

    def guardar(self, usuario, **cambios):
        """Guarda la cuenta desde el panel dejándola activa (con un cambio de nombre, etc.)."""
        self.client.force_login(self.admin)
        url = reverse('admin:usuarios_usuario_change', args=[usuario.pk])
        formulario = self.client.get(url).context['adminform'].form
        datos = datos_del_formulario(formulario)
        datos.update(cambios)
        self.assertEqual(self.client.post(url, datos).status_code, 302)

    def test_editar_otros_datos_con_la_cuenta_activa_no_cancela_nada(self):
        self.guardar(self.luis, first_name='Luis Alberto')
        self.cita_ana.refresh_from_db()
        self.assertEqual(self.cita_ana.estado, Estado.CONFIRMADA)
        self.assertFalse(Notificacion.objects.exists())

    def test_reactivar_no_restaura_las_citas_ni_avisa(self):
        self.suspender_desde_el_panel(self.luis)
        self.assertEqual(Notificacion.objects.count(), 1)
        self.guardar(self.luis, is_active='on')
        self.cita_ana.refresh_from_db()
        self.assertEqual(self.cita_ana.estado, Estado.CANCELADA)
        self.assertEqual(Notificacion.objects.count(), 1)

    def test_guardar_una_cuenta_ya_desactivada_no_repite_avisos(self):
        self.suspender_desde_el_panel(self.luis)
        self.guardar(self.luis, first_name='Luis Alberto')  # sigue desactivada
        self.assertEqual(Notificacion.objects.count(), 1)

    def test_el_panel_avisa_al_administrador_cuantas_citas_se_cancelaron(self):
        self.cita(self.beto, self.luis, '2026-12-07 09:00')
        respuesta = self.suspender_desde_el_panel(self.luis)
        mensajes = [str(m) for m in self.client.get(respuesta.url).context['messages']]
        self.assertTrue(any('Se cancelaron 2 citas futuras' in m for m in mensajes), mensajes)


class FuncionesTests(SuspensionBase):

    def test_cancelar_por_suspension_devuelve_cuantas_cancelo(self):
        self.cita(self.ana, self.luis, '2026-11-30 09:00')
        self.cita(self.beto, self.luis, '2026-11-30 10:00', Estado.SOLICITADA)
        self.assertEqual(citas.cancelar_por_suspension(self.luis), 2)
        self.assertEqual(citas.cancelar_por_suspension(self.luis), 0)  # ya no hay más
        self.assertEqual(Notificacion.objects.count(), 2)  # una por cita, sin repetir

    def test_el_aviso_lleva_a_una_pagina_que_su_dueno_puede_abrir(self):
        cita = self.cita(self.ana, self.luis, '2026-11-30 09:00')
        citas.cancelar_por_suspension(self.luis)
        aviso = self.avisos(self.ana).get()
        self.assertEqual(notificaciones.enlace_de(aviso),
                         f'{reverse("mis_citas")}#cita-{cita.pk}')
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse('abrir_notificacion', args=[aviso.pk]), follow=True)
        self.assertEqual(respuesta.status_code, 200)

    def test_el_aviso_al_especialista_lleva_a_sus_citas(self):
        cita = self.cita(self.ana, self.luis, '2026-11-30 09:00')
        citas.cancelar_por_suspension(self.ana)
        aviso = self.avisos(self.luis).get()
        self.assertEqual(notificaciones.enlace_de(aviso),
                         f'{reverse("citas_especialista")}#cita-{cita.pk}')

    def test_otro_usuario_recibe_404_al_abrir_el_aviso(self):
        self.cita(self.ana, self.luis, '2026-11-30 09:00')
        citas.cancelar_por_suspension(self.luis)
        aviso = self.avisos(self.ana).get()
        otro = Client()
        otro.force_login(self.beto)
        self.assertEqual(otro.get(reverse('abrir_notificacion', args=[aviso.pk])).status_code,
                         404)

    def test_no_se_agregan_tipos_nuevos(self):
        """Usa el tipo existente "cita cancelada": no hace falta migración."""
        valores = Notificacion.Tipo.values
        self.assertIn('cita_cancelada', valores)
        self.assertFalse([valor for valor in valores if 'suspen' in valor])

    def test_los_textos_legales_lo_mencionan(self):
        terminos = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_TERMINOS)
        self.assertIn('Si se suspende la cuenta de la otra persona de una cita futura',
                      terminos)
        self.assertIn('sin decir el motivo', terminos)
