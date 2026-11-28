import io
import os
import re
import shutil
import tempfile
import time
from collections import Counter
from datetime import date, datetime, time as hora_del_dia, timedelta
from unittest import mock
from urllib.parse import parse_qs, quote, urlparse
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count
from django.http import HttpResponse
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import include, path, reverse
from django.views.defaults import permission_denied

from .models import (
    Cita, HorarioAtencion, PerfilEspecialista, SolicitudVerificacion, Usuario,
    formatear_ubicacion,
)
from .agenda import DIAS_CALENDARIO, horarios_libres, horas_del_rango
from .almacen import almacen_documentos
from .views import error_500

CONTRASENA = 'Fisio-2026-segura'


def datos_registro(**cambios):
    """Datos válidos para el registro; se pueden cambiar campos sueltos."""
    datos = {
        'email': 'ana@example.com',
        'first_name': 'Ana',
        'last_name': 'López',
        'username': 'ana_lopez',
        'password': CONTRASENA,
        'terminos': 'on',
        'datos_sensibles': 'on',
    }
    datos.update(cambios)
    return datos


class RegistroPacienteTests(TestCase):
    url = reverse('registro_paciente')

    def test_registro_correcto_crea_paciente_con_terminos(self):
        respuesta = self.client.post(self.url, datos_registro())

        self.assertRedirects(respuesta, reverse('inicio'))
        usuario = Usuario.objects.get(username='ana_lopez')
        self.assertEqual(usuario.rol, Usuario.Rol.PACIENTE)
        self.assertIsNotNone(usuario.terminos_aceptados_en)
        self.assertTrue(usuario.check_password(CONTRASENA))
        # Quedó con la sesión iniciada
        self.assertEqual(int(self.client.session['_auth_user_id']), usuario.pk)

    def test_paciente_nuevo_no_es_staff_ni_superusuario(self):
        self.client.post(self.url, datos_registro())

        usuario = Usuario.objects.get(username='ana_lopez')
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)

    def test_sin_aceptar_terminos_no_crea_cuenta(self):
        datos = datos_registro()
        del datos['terminos']
        respuesta = self.client.post(self.url, datos)

        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Usuario.objects.exists())
        self.assertFormError(
            respuesta.context['form'], 'terminos',
            'Debes aceptar los Términos y condiciones y la Política de privacidad.',
        )

    def test_correo_repetido_no_crea_cuenta(self):
        Usuario.objects.create_user('otra', 'ana@example.com', CONTRASENA)
        respuesta = self.client.post(self.url, datos_registro(email='ANA@example.com'))

        self.assertEqual(Usuario.objects.count(), 1)
        self.assertFormError(
            respuesta.context['form'], 'email',
            'Ya existe una cuenta con este correo electrónico.',
        )

    def test_usuario_repetido_no_crea_cuenta(self):
        Usuario.objects.create_user('ana_lopez', 'otra@example.com', CONTRASENA)
        respuesta = self.client.post(self.url, datos_registro())

        self.assertEqual(Usuario.objects.count(), 1)
        self.assertFormError(
            respuesta.context['form'], 'username',
            'Ese nombre de usuario ya está en uso. Elige otro.',
        )

    def test_usuario_con_longitud_valida_se_acepta(self):
        # 4 y 30 caracteres son los límites permitidos
        for i, usuario in enumerate(['abcd', 'a' * 30]):
            with self.subTest(largo=len(usuario)):
                datos = datos_registro(username=usuario, email=f'persona{i}@example.com')
                respuesta = self.client.post(self.url, datos)
                self.assertRedirects(respuesta, reverse('inicio'))
                self.assertTrue(Usuario.objects.filter(username=usuario).exists())
                self.client.logout()

    def test_usuario_muy_corto_o_muy_largo_no_crea_cuenta(self):
        for usuario in ['abc', 'a' * 31]:
            with self.subTest(largo=len(usuario)):
                respuesta = self.client.post(self.url, datos_registro(username=usuario))
                self.assertFalse(Usuario.objects.exists())
                self.assertFormError(
                    respuesta.context['form'], 'username',
                    f'El usuario debe tener entre 4 y 30 caracteres (escribiste {len(usuario)}).',
                )

    def test_nombre_y_apellido_obligatorios(self):
        respuesta = self.client.post(self.url, datos_registro(first_name='', last_name=''))

        self.assertFalse(Usuario.objects.exists())
        form = respuesta.context['form']
        self.assertIn('first_name', form.errors)
        self.assertIn('last_name', form.errors)


def datos_especialista(**cambios):
    datos = datos_registro(
        email='luis@example.com', first_name='Luis', last_name='Pérez',
        username='luis_perez', especialidad='Fisioterapia deportiva',
        ciudad='Guadalajara', municipio='Zapopan', estado='Jalisco',
        direccion='Av. Vallarta 123', telefono='33 1234 5678',
    )
    datos.update(cambios)
    return datos


class RegistroEspecialistaTests(TestCase):
    url = reverse('registro_especialista')

    def test_registro_correcto_crea_doctor_y_perfil_pendiente(self):
        respuesta = self.client.post(self.url, datos_especialista())

        self.assertRedirects(respuesta, reverse('mi_perfil'))
        usuario = Usuario.objects.get(username='luis_perez')
        self.assertEqual(usuario.rol, Usuario.Rol.DOCTOR)
        self.assertIsNotNone(usuario.terminos_aceptados_en)
        self.assertEqual(usuario.telefono, '33 1234 5678')
        self.assertFalse(usuario.mostrar_telefono)
        self.assertFalse(usuario.is_staff)
        perfil = usuario.perfil_especialista
        self.assertEqual(perfil.especialidad, 'Fisioterapia deportiva')
        self.assertEqual(perfil.ciudad, 'Guadalajara')
        self.assertEqual(perfil.municipio, 'Zapopan')
        self.assertEqual(perfil.estado, 'Jalisco')
        self.assertEqual(perfil.direccion, 'Av. Vallarta 123')
        self.assertEqual(perfil.estado_verificacion, PerfilEspecialista.Verificacion.PENDIENTE)
        # Quedó con la sesión iniciada
        self.assertEqual(int(self.client.session['_auth_user_id']), usuario.pk)

    def test_recien_registrado_llega_a_mi_perfil_con_el_aviso(self):
        # follow=True sigue la redirección y devuelve la página final
        respuesta = self.client.post(self.url, datos_especialista(), follow=True)
        self.assertEqual(respuesta.redirect_chain, [(reverse('mi_perfil'), 302)])
        self.assertTemplateUsed(respuesta, 'usuarios/mi_perfil.html')
        self.assertContains(respuesta, 'Tu perfil está en revisión. Todavía no apareces en el buscador.')

    def test_recien_registrado_no_ve_el_buscador_en_el_inicio(self):
        self.client.post(self.url, datos_especialista())
        self.assertRedirects(self.client.get(reverse('inicio')), reverse('mi_perfil'))

    def test_aviso_no_aparece_si_esta_verificado_ni_a_pacientes(self):
        self.client.post(self.url, datos_especialista())
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)
        self.assertNotContains(self.client.get(reverse('mi_perfil')), 'en revisión')

        self.client.logout()
        self.client.post(reverse('registro_paciente'), datos_registro())
        self.assertNotContains(self.client.get(reverse('mi_cuenta')), 'en revisión')

    def test_sin_terminos_no_crea_nada(self):
        datos = datos_especialista()
        del datos['terminos']
        self.client.post(self.url, datos)
        self.assertFalse(Usuario.objects.exists())
        self.assertFalse(PerfilEspecialista.objects.exists())

    def test_campos_profesionales_y_telefono_obligatorios(self):
        campos = ['especialidad', 'estado', 'ciudad', 'municipio', 'direccion', 'telefono']
        respuesta = self.client.post(self.url, datos_especialista(**{c: '' for c in campos}))

        self.assertFalse(Usuario.objects.exists())
        for campo in campos:
            self.assertIn(campo, respuesta.context['form'].errors)

    def test_telefono_invalido(self):
        respuesta = self.client.post(self.url, datos_especialista(telefono='12345'))
        self.assertFalse(Usuario.objects.exists())
        self.assertIn('telefono', respuesta.context['form'].errors)

    def test_correo_repetido_no_crea_perfil(self):
        Usuario.objects.create_user('otra', 'luis@example.com', CONTRASENA)
        self.client.post(self.url, datos_especialista())
        self.assertFalse(PerfilEspecialista.objects.exists())

    def test_campos_en_el_orden_pedido(self):
        form = self.client.get(self.url).context['form']
        self.assertEqual(list(form.fields), [
            'email', 'first_name', 'last_name', 'especialidad', 'especialidad_otra',
            'estado', 'ciudad', 'municipio', 'direccion', 'username', 'password', 'telefono',
            'terminos', 'datos_sensibles',
        ])

    def test_pantalla_tiene_textos_y_enlaces(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'Crear cuenta de especialista')
        self.assertContains(respuesta, 'Tu teléfono no aparecerá en tu perfil a menos que lo actives.')
        self.assertContains(respuesta, 'Tu correo nunca se muestra.')
        self.assertContains(respuesta, 'no recibirás citas hasta enviar tu documentación')
        self.assertContains(respuesta, 'como paciente?')
        self.assertContains(respuesta, 'class="flecha-regresar"')

    def test_tarjeta_y_enlace_del_registro_apuntan_aqui(self):
        self.assertContains(self.client.get(reverse('registro')), f'href="{self.url}"')
        self.assertContains(self.client.get(reverse('registro_paciente')), f'href="{self.url}"')


class RegresarDeTerminosTests(TestCase):
    """Lo básico de Regresar en Términos y Privacidad. El resto está en tests_legales.py."""

    def test_regresa_a_la_pantalla_de_registro(self):
        for origen in ['registro_paciente', 'registro_especialista']:
            for ruta in ['terminos', 'privacidad']:
                with self.subTest(origen=origen, ruta=ruta):
                    respuesta = self.client.get(reverse(ruta), {'desde': reverse(origen)})
                    self.assertContains(
                        respuesta, f'class="boton-regresar" href="{reverse(origen)}"')

    def test_origen_de_otro_sitio_vuelve_a_entrar(self):
        respuesta = self.client.get(reverse('terminos'), {'desde': 'https://malo.example'})
        self.assertContains(
            respuesta, f'class="boton-regresar" href="{reverse("entrar")}"')

    def test_pantallas_de_registro_enlazan_con_su_origen(self):
        for origen in ['registro_paciente', 'registro_especialista']:
            with self.subTest(origen=origen):
                respuesta = self.client.get(reverse(origen))
                self.assertContains(respuesta, f'{reverse("terminos")}?desde={reverse(origen)}')
                self.assertContains(respuesta, f'{reverse("privacidad")}?desde={reverse(origen)}')


class EntrarTests(TestCase):
    url = reverse('entrar')

    def setUp(self):
        self.usuario = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)

    def test_inicio_de_sesion_correcto(self):
        respuesta = self.client.post(self.url, {'username': 'ana', 'password': CONTRASENA})

        self.assertRedirects(respuesta, reverse('inicio'))
        self.assertEqual(int(self.client.session['_auth_user_id']), self.usuario.pk)

    def test_inicio_de_sesion_incorrecto(self):
        respuesta = self.client.post(self.url, {'username': 'ana', 'password': 'equivocada'})

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Usuario o contraseña incorrectos')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_salir_cierra_sesion(self):
        self.client.force_login(self.usuario)
        respuesta = self.client.post(reverse('salir'))

        self.assertRedirects(respuesta, reverse('inicio'))
        self.assertNotIn('_auth_user_id', self.client.session)


class PantallasDeAccesoTests(TestCase):
    # ruta -> (a dónde lleva "Regresar", ¿muestra el enlace Ayuda?)
    PANTALLAS = {
        'entrar': ('inicio', True),
        'registro': ('inicio', True),
        'registro_paciente': ('registro', True),
        'registro_especialista': ('registro', True),
        # Sin origen y sin sesión, Regresar de las páginas legales lleva a Entrar
        'terminos': ('entrar', False),
        'privacidad': ('entrar', False),
    }

    def test_sin_barra_superior_y_con_regresar_correcto(self):
        for ruta, (destino, con_ayuda) in self.PANTALLAS.items():
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(reverse(ruta))
                self.assertNotContains(respuesta, 'class="barra"')
                self.assertContains(respuesta, 'class="acceso-marca"')
                self.assertContains(
                    respuesta, f'class="boton-regresar" href="{reverse(destino)}"'
                )
                enlace_ayuda = f'<a href="{reverse("ayuda")}">Ayuda</a>'
                if con_ayuda:
                    self.assertContains(respuesta, enlace_ayuda)
                else:
                    self.assertNotContains(respuesta, enlace_ayuda)

    def test_inicio_conserva_la_barra_superior(self):
        self.assertContains(self.client.get(reverse('inicio')), 'class="barra"')

    def test_legales_tienen_12_clausulas(self):
        for ruta in ['terminos', 'privacidad']:
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(reverse(ruta))
                self.assertEqual(len(respuesta.context['clausulas']), 12)
                self.assertContains(respuesta, 'aria-current="page"', count=1)


class PaginasDeErrorTests(TestCase):
    def test_404(self):
        respuesta = self.client.get('/esta-pagina-no-existe/')
        self.assertContains(respuesta, 'No encontramos esta página', status_code=404)

    def test_403(self):
        respuesta = permission_denied(RequestFactory().get('/'), exception=None)
        self.assertEqual(respuesta.status_code, 403)
        self.assertIn('No tienes permiso', respuesta.content.decode())

    def test_500_muestra_nombre_de_la_app(self):
        respuesta = error_500(RequestFactory().get('/'))
        self.assertEqual(respuesta.status_code, 500)
        contenido = respuesta.content.decode()
        self.assertIn('Algo falló de nuestro lado', contenido)
        self.assertIn('Physio', contenido)


class SeguridadRegistroTests(TestCase):
    """El registro no debe dejar que el usuario se asigne privilegios."""

    CAMPOS_EXTRA = {
        'rol': 'admin',
        'is_staff': '1',
        'is_superuser': '1',
        'is_active': '1',
        'estado_verificacion': 'verificado',
    }

    def test_paciente_ignora_campos_extra(self):
        self.client.post(reverse('registro_paciente'), datos_registro(**self.CAMPOS_EXTRA))

        usuario = Usuario.objects.get(username='ana_lopez')
        self.assertEqual(usuario.rol, Usuario.Rol.PACIENTE)
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)

    def test_especialista_ignora_campos_extra(self):
        self.client.post(reverse('registro_especialista'),
                         datos_especialista(**self.CAMPOS_EXTRA))

        usuario = Usuario.objects.get(username='luis_perez')
        self.assertEqual(usuario.rol, Usuario.Rol.DOCTOR)
        self.assertFalse(usuario.is_staff)
        self.assertFalse(usuario.is_superuser)
        self.assertEqual(usuario.perfil_especialista.estado_verificacion,
                         PerfilEspecialista.Verificacion.PENDIENTE)


class SeguridadAdminTests(TestCase):
    """Solo un administrador (is_staff) puede abrir el panel de administración."""

    def setUp(self):
        self.url_admin = reverse('admin:index')

    def _comprobar_bloqueado(self, usuario):
        self.client.force_login(usuario)
        respuesta = self.client.get(self.url_admin)
        # El admin redirige al login del admin; nunca muestra el panel (200)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('login', respuesta['Location'])

    def test_paciente_no_puede_abrir_el_admin(self):
        paciente = Usuario.objects.create_user(
            'paciente', 'p@example.com', CONTRASENA, rol=Usuario.Rol.PACIENTE)
        self._comprobar_bloqueado(paciente)

    def test_especialista_no_puede_abrir_el_admin(self):
        doctor = Usuario.objects.create_user(
            'doctor', 'd@example.com', CONTRASENA, rol=Usuario.Rol.DOCTOR)
        self._comprobar_bloqueado(doctor)

    def test_anonimo_no_puede_abrir_el_admin(self):
        respuesta = self.client.get(self.url_admin)
        self.assertEqual(respuesta.status_code, 302)

    def test_admin_ya_no_esta_en_la_ruta_tipica(self):
        self.assertEqual(self.client.get('/admin/').status_code, 404)

    def test_administrador_si_puede_abrir_el_admin(self):
        admin = Usuario.objects.create_superuser('jefe', 'j@example.com', CONTRASENA)
        self.client.force_login(admin)
        self.assertEqual(self.client.get(self.url_admin).status_code, 200)


class BloqueoLoginTests(TestCase):
    """RNF-16: 5 intentos fallidos bloquean 15 minutos, por usuario + IP."""

    url = reverse('entrar')

    def setUp(self):
        self.ana = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        Usuario.objects.create_user('beto', 'beto@example.com', CONTRASENA)

    def fallar(self, usuario='ana', veces=1, ip='10.0.0.1'):
        for _ in range(veces):
            respuesta = self.client.post(
                self.url, {'username': usuario, 'password': 'mala'}, REMOTE_ADDR=ip)
        return respuesta

    def entrar(self, usuario='ana', ip='10.0.0.1'):
        return self.client.post(
            self.url, {'username': usuario, 'password': CONTRASENA}, REMOTE_ADDR=ip)

    def test_cuatro_fallos_no_bloquean(self):
        respuesta = self.fallar(veces=4)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Usuario o contraseña incorrectos')
        self.assertRedirects(self.entrar(), reverse('inicio'))

    def test_el_quinto_fallo_bloquea(self):
        respuesta = self.fallar(veces=5)
        self.assertEqual(respuesta.status_code, 429)
        self.assertContains(
            respuesta, 'Demasiados intentos. Intenta de nuevo en 15 minutos o restablece tu contraseña',
            status_code=429)
        self.assertContains(respuesta, reverse('recuperar_contrasena'), status_code=429)

    def test_con_contrasena_correcta_sigue_bloqueado(self):
        self.fallar(veces=5)
        respuesta = self.entrar()
        self.assertEqual(respuesta.status_code, 429)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_otro_usuario_desde_la_misma_ip_no_queda_bloqueado(self):
        self.fallar('ana', veces=5)
        self.assertRedirects(self.entrar('beto'), reverse('inicio'))

    def test_misma_cuenta_desde_otra_ip_no_queda_bloqueada(self):
        self.fallar('ana', veces=5, ip='10.0.0.1')
        self.assertRedirects(self.entrar('ana', ip='10.0.0.2'), reverse('inicio'))

    def test_usuario_inexistente_se_bloquea_igual_sin_revelar_nada(self):
        existente = self.fallar('ana', veces=5)
        inexistente = self.fallar('nadie', veces=5)
        self.assertEqual(existente.status_code, inexistente.status_code)
        self.assertEqual(existente.content, inexistente.content)

    def test_acceso_correcto_reinicia_el_contador(self):
        self.fallar(veces=4)
        self.entrar()
        self.client.logout()
        # Si no se hubiera reiniciado, el siguiente fallo (5.º en total) bloquearía
        respuesta = self.fallar(veces=4)
        self.assertEqual(respuesta.status_code, 200)

    def test_el_bloqueo_termina_a_los_15_minutos(self):
        from datetime import timedelta
        from axes.models import AccessAttempt

        self.fallar(veces=5)
        AccessAttempt.objects.update(
            attempt_time=AccessAttempt.objects.first().attempt_time - timedelta(minutes=16))
        self.assertRedirects(self.entrar(), reverse('inicio'))

    def test_el_admin_tambien_bloquea(self):
        admin = Usuario.objects.create_superuser('jefe', 'j@example.com', CONTRASENA)
        url = reverse('admin:login')
        for _ in range(5):
            respuesta = self.client.post(
                url, {'username': 'jefe', 'password': 'mala'}, REMOTE_ADDR='10.0.0.9')
        self.assertEqual(respuesta.status_code, 429)
        respuesta = self.client.post(
            url, {'username': 'jefe', 'password': CONTRASENA}, REMOTE_ADDR='10.0.0.9')
        self.assertEqual(respuesta.status_code, 429)

    def test_administrador_puede_desbloquear_desde_el_admin(self):
        from axes.models import AccessAttempt

        self.fallar(veces=5)
        self.assertTrue(AccessAttempt.objects.exists())
        admin = Usuario.objects.create_superuser('jefe', 'j@example.com', CONTRASENA)
        self.client.force_login(admin)
        url = reverse('admin:axes_accessattempt_changelist')
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {
            'action': 'delete_selected',
            '_selected_action': list(AccessAttempt.objects.values_list('pk', flat=True)),
            'post': 'yes',
        })
        self.assertFalse(AccessAttempt.objects.exists())
        self.client.logout()
        self.assertRedirects(self.entrar(), reverse('inicio'))


class LimiteRecuperarContrasenaTests(TestCase):
    url = reverse('recuperar_contrasena')

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.addCleanup(cache.clear)

    def solicitar(self, ip='10.0.0.1'):
        return self.client.post(self.url, {'email': 'alguien@example.com'}, REMOTE_ADDR=ip)

    def test_cinco_solicitudes_por_hora_pasan_y_la_sexta_no(self):
        for _ in range(5):
            self.assertRedirects(self.solicitar(), reverse('recuperar_enviado'))
        respuesta = self.solicitar()
        self.assertEqual(respuesta.status_code, 429)
        self.assertContains(respuesta, 'demasiadas solicitudes', status_code=429)

    def test_el_limite_es_por_ip(self):
        for _ in range(6):
            self.solicitar('10.0.0.1')
        self.assertRedirects(self.solicitar('10.0.0.2'), reverse('recuperar_enviado'))


# --- Los errores 403, 404 y 500 usan NUESTRAS plantillas, no las de Django ---

def _vista_prohibida(request):
    raise PermissionDenied


def _vista_que_falla(request):
    raise RuntimeError('Fallo de prueba')


# Rutas extra solo para estas pruebas: una que da 403 y otra que da 500
urlpatterns = [
    path('prueba/403/', _vista_prohibida),
    path('prueba/500/', _vista_que_falla),
    path('', include('config.urls')),
]
handler500 = 'usuarios.views.error_500'

# Textos que Django pone en SUS páginas de error por defecto
TEXTOS_DE_DJANGO = ['Forbidden', 'Not Found', 'Server Error', 'The requested resource']


@override_settings(ROOT_URLCONF=__name__, DEBUG=False)
class PlantillasDeErrorTests(TestCase):
    """Con DEBUG=False, las páginas de error deben ser las de templates/."""

    def setUp(self):
        # El 500 hace que el cliente de pruebas lance la excepción, salvo que se le diga que no
        self.client.raise_request_exception = False

    def comprobar(self, respuesta, codigo, plantilla, mensaje):
        self.assertEqual(respuesta.status_code, codigo)
        self.assertTemplateUsed(respuesta, plantilla)
        self.assertTemplateUsed(respuesta, 'errores/base_error.html')
        contenido = respuesta.content.decode()
        self.assertIn(mensaje, contenido)
        self.assertIn('Physio', contenido)
        for texto in TEXTOS_DE_DJANGO:
            self.assertNotIn(texto, contenido)

    def test_403_usa_nuestra_plantilla(self):
        self.comprobar(self.client.get('/prueba/403/'), 403, '403.html',
                       'No tienes permiso para ver esta página')

    def test_404_usa_nuestra_plantilla(self):
        self.comprobar(self.client.get('/no-existe/'), 404, '404.html',
                       'No encontramos esta página')

    def test_500_usa_nuestra_plantilla(self):
        self.comprobar(self.client.get('/prueba/500/'), 500, '500.html',
                       'Algo falló de nuestro lado')

    def test_500_no_filtra_detalles_del_error(self):
        contenido = self.client.get('/prueba/500/').content.decode()
        self.assertNotIn('RuntimeError', contenido)
        self.assertNotIn('Fallo de prueba', contenido)
        self.assertNotIn('Traceback', contenido)

    def test_404_no_muestra_las_rutas_del_sitio(self):
        # La página 404 de Django con DEBUG=True lista las rutas; la nuestra no
        contenido = self.client.get('/no-existe/').content.decode()
        self.assertNotIn('URLconf', contenido)
        self.assertNotIn('panel-interno', contenido)


@override_settings(DEBUG=False)
class ErrorCsrfTests(TestCase):
    """Si falla la comprobación CSRF se ve nuestra página, no la de Django."""

    def test_formulario_sin_token_muestra_nuestra_pagina(self):
        cliente = Client(enforce_csrf_checks=True)
        respuesta = cliente.post(reverse('entrar'), {'username': 'ana', 'password': 'x'})

        self.assertEqual(respuesta.status_code, 403)
        self.assertTemplateUsed(respuesta, '403_csrf.html')
        self.assertTemplateUsed(respuesta, 'errores/base_error.html')
        contenido = respuesta.content.decode()
        self.assertIn(
            'Tu sesión expiró o la página estuvo abierta mucho tiempo. Vuelve a intentarlo.',
            contenido)
        self.assertIn('Physio', contenido)
        self.assertNotIn('Forbidden', contenido)
        self.assertNotIn('CSRF', contenido)

    def test_tiene_boton_para_iniciar_sesion(self):
        cliente = Client(enforce_csrf_checks=True)
        respuesta = cliente.post(reverse('entrar'), {})
        self.assertContains(respuesta, f'href="{reverse("entrar")}"', status_code=403)
        self.assertContains(respuesta, 'Ir a iniciar sesión', status_code=403)

        
class RecuperarContrasenaTests(TestCase):
    """Flujo completo: pedir el enlace, abrirlo, cambiar la contraseña y entrar."""

    url = reverse('recuperar_contrasena')

    def setUp(self):
        from django.core.cache import cache
        cache.clear()  # el límite por hora usa la caché
        self.addCleanup(cache.clear)
        self.ana = Usuario.objects.create_user(
            'ana', 'ana@example.com', CONTRASENA, first_name='Ana')

    def test_pantalla_con_textos_correctos(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'Correo electrónico')
        self.assertNotContains(respuesta, 'Correo Electrónico')
        self.assertContains(respuesta, f'class="boton-regresar" href="{reverse("entrar")}"')

    def test_flujo_completo(self):
        respuesta = self.client.post(self.url, {'email': 'ana@example.com'})
        self.assertRedirects(respuesta, reverse('recuperar_enviado'))

        self.assertEqual(len(mail.outbox), 1)
        correo = mail.outbox[0]
        self.assertEqual(correo.subject, 'Restablece tu contraseña')
        self.assertIn('Hola Ana:', correo.body)

        enlace = re.search(r'http://testserver(\S+)', correo.body).group(1)
        respuesta = self.client.get(enlace, follow=True)
        self.assertContains(respuesta, 'Crea tu nueva contraseña')
        self.assertContains(respuesta, 'Confirma tu contraseña nueva')
        self.assertNotContains(respuesta, 'Su contraseña')

        nueva = 'Otra-clave-2026'
        url_nueva = respuesta.redirect_chain[-1][0]
        respuesta = self.client.post(url_nueva, {'new_password1': nueva, 'new_password2': nueva})
        self.assertRedirects(respuesta, reverse('recuperar_listo'))

        respuesta = self.client.post(reverse('entrar'), {'username': 'ana', 'password': nueva})
        self.assertRedirects(respuesta, reverse('inicio'))

    def test_correo_inexistente_no_envia_ni_lo_revela(self):
        respuesta = self.client.post(self.url, {'email': 'nadie@example.com'})
        self.assertRedirects(respuesta, reverse('recuperar_enviado'))
        self.assertEqual(len(mail.outbox), 0)

    def test_enlace_falso_muestra_enlace_vencido(self):
        respuesta = self.client.get(reverse('recuperar_confirmar', args=['MQ', 'token-falso']))
        self.assertContains(respuesta, 'El enlace venció')
        

class MiCuentaTests(TestCase):
    """RF-03: cada quien edita o elimina SOLO su propia cuenta."""

    url = reverse('mi_cuenta')
    url_perfil = reverse('mi_perfil')  # los datos profesionales ahora viven aquí

    def setUp(self):
        self.paciente = Usuario.objects.create_user(
            'ana', 'ana@example.com', CONTRASENA, first_name='Ana', last_name='López')
        self.doctor = Usuario.objects.create_user(
            'luis', 'luis@example.com', CONTRASENA, first_name='Luis', last_name='Pérez',
            rol=Usuario.Rol.DOCTOR, telefono='33 1234 5678')
        self.perfil = PerfilEspecialista.objects.create(
            usuario=self.doctor, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
            estado='Jalisco', direccion='Av. 1',
            estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)

    def datos_paciente(self, **cambios):
        datos = {'email': 'ana@example.com', 'first_name': 'Ana',
                 'last_name': 'López', 'telefono': ''}
        datos.update(cambios)
        return datos

    def datos_doctor(self, **cambios):
        datos = {'email': 'luis@example.com', 'first_name': 'Luis', 'last_name': 'Pérez',
                 'telefono': '33 1234 5678', 'especialidad': 'Fisioterapia deportiva',
                 'ciudad': 'Guadalajara', 'municipio': 'Guadalajara', 'estado': 'Jalisco',
                 'direccion': 'Av. 1'}
        datos.update(cambios)
        return datos

    def test_sin_sesion_manda_a_entrar(self):
        respuesta = self.client.get(self.url)
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next={self.url}")

    def test_paciente_edita_sus_datos(self):
        self.client.force_login(self.paciente)
        respuesta = self.client.post(
            self.url, self.datos_paciente(first_name='Ana María'), follow=True)
        self.assertContains(respuesta, 'Tus cambios se guardaron.')
        self.paciente.refresh_from_db()
        self.assertEqual(self.paciente.first_name, 'Ana María')

    def test_paciente_no_ve_opciones_de_especialista(self):
        self.client.force_login(self.paciente)
        respuesta = self.client.get(self.url)
        self.assertNotIn('mostrar_telefono', respuesta.context['form'].fields)
        self.assertNotContains(respuesta, 'Datos profesionales')
        self.assertNotContains(respuesta, reverse('mi_perfil'))

    def test_correo_de_otra_cuenta_se_rechaza(self):
        self.client.force_login(self.paciente)
        respuesta = self.client.post(self.url, self.datos_paciente(email='LUIS@example.com'))
        self.assertFormError(respuesta.context['form'], 'email',
                             'Ya existe una cuenta con este correo electrónico.')

    def test_no_puede_darse_privilegios(self):
        self.client.force_login(self.paciente)
        self.client.post(self.url, self.datos_paciente(
            rol='admin', is_staff='1', is_superuser='1'))
        self.paciente.refresh_from_db()
        self.assertEqual(self.paciente.rol, Usuario.Rol.PACIENTE)
        self.assertFalse(self.paciente.is_staff)
        self.assertFalse(self.paciente.is_superuser)

    def test_especialista_edita_perfil_sin_perder_verificacion(self):
        self.client.force_login(self.doctor)
        # Teléfono visible: en Mi cuenta. Municipio: en Mi perfil y verificación.
        respuesta = self.client.post(self.url, self.datos_doctor(mostrar_telefono='on'))
        self.assertRedirects(respuesta, self.url)
        respuesta = self.client.post(self.url_perfil, self.datos_doctor(municipio='Zapopan'))
        self.assertRedirects(respuesta, self.url_perfil)
        self.perfil.refresh_from_db()
        self.doctor.refresh_from_db()
        self.assertEqual(self.perfil.municipio, 'Zapopan')
        self.assertTrue(self.doctor.mostrar_telefono)
        self.assertEqual(self.perfil.estado_verificacion,
                         PerfilEspecialista.Verificacion.VERIFICADO)

    def test_cambiar_nombre_regresa_a_revision(self):
        self.client.force_login(self.doctor)
        self.client.post(self.url, self.datos_doctor(last_name='Pérez Gómez'))
        self.perfil.refresh_from_db()
        self.assertEqual(self.perfil.estado_verificacion,
                         PerfilEspecialista.Verificacion.PENDIENTE)

    def test_especialista_no_puede_verificarse_solo(self):
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(self.doctor)
        for url in (self.url, self.url_perfil):
            self.client.post(url, self.datos_doctor(
                estado_verificacion='verificado', motivo_rechazo='nada', rol='admin'))
        self.perfil.refresh_from_db()
        self.doctor.refresh_from_db()
        self.assertEqual(self.perfil.estado_verificacion,
                         PerfilEspecialista.Verificacion.PENDIENTE)
        self.assertEqual(self.perfil.motivo_rechazo, '')
        self.assertEqual(self.doctor.rol, Usuario.Rol.DOCTOR)

    def test_cambiar_contrasena(self):
        self.client.force_login(self.paciente)
        nueva = 'Nueva-clave-2026'
        respuesta = self.client.post(reverse('cambiar_contrasena'), {
            'old_password': CONTRASENA, 'new_password1': nueva, 'new_password2': nueva})
        self.assertRedirects(respuesta, self.url)
        self.paciente.refresh_from_db()
        self.assertTrue(self.paciente.check_password(nueva))
        self.assertIn('_auth_user_id', self.client.session)  # sigue con sesión

    def test_eliminar_con_contrasena_incorrecta_no_borra(self):
        self.client.force_login(self.paciente)
        respuesta = self.client.post(reverse('eliminar_cuenta'), {'password': 'mala'})
        self.assertTrue(Usuario.objects.filter(pk=self.paciente.pk).exists())
        self.assertFormError(respuesta.context['form'], 'password',
                             'La contraseña no es correcta.')

    def test_eliminar_borra_cuenta_y_perfil(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.post(reverse('eliminar_cuenta'), {'password': CONTRASENA})
        self.assertRedirects(respuesta, reverse('inicio'))
        self.assertFalse(Usuario.objects.filter(pk=self.doctor.pk).exists())
        self.assertFalse(PerfilEspecialista.objects.exists())
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_barra_enlaza_a_mi_cuenta(self):
        self.client.force_login(self.paciente)
        self.assertContains(self.client.get(reverse('inicio')), f'href="{self.url}"')

    # --- Campos del perfil público (RF-06), ahora en Mi perfil y verificación ---

    def test_especialista_guarda_datos_del_perfil_publico(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.post(self.url_perfil, self.datos_doctor(
            precio_min='500', precio_max='800', fecha_nacimiento='1990-05-10',
            credenciales='Licenciatura', trayectoria='5 años'))
        self.assertRedirects(respuesta, self.url_perfil)
        self.perfil.refresh_from_db()
        self.assertEqual((self.perfil.precio_min, self.perfil.precio_max), (500, 800))
        self.assertEqual(self.perfil.fecha_nacimiento, date(1990, 5, 10))
        self.assertEqual(self.perfil.trayectoria, '5 años')

    def test_rechaza_precio_minimo_mayor_que_maximo(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.post(
            self.url_perfil, self.datos_doctor(precio_min='900', precio_max='500'))
        self.assertEqual(respuesta.status_code, 200)  # no redirige: hay error
        self.assertFormError(respuesta.context['perfil_form'], 'precio_min',
                             'El precio mínimo no puede ser mayor que el máximo.')
        self.perfil.refresh_from_db()
        self.assertIsNone(self.perfil.precio_min)

    def test_fecha_con_selector_y_textos_largos(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.get(self.url_perfil)
        self.assertContains(respuesta, 'type="date"')
        self.assertContains(respuesta, '<textarea name="credenciales"')
        self.assertContains(respuesta, '<textarea name="trayectoria"')

    def test_verificado_ve_boton_de_perfil_publico(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.get(self.url_perfil)
        self.assertContains(respuesta, 'Ver mi perfil público')
        self.assertContains(
            respuesta, f'href="{reverse("perfil_especialista", args=[self.perfil.pk])}"')

    def test_pendiente_ve_aviso_en_lugar_del_boton(self):
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(self.doctor)
        respuesta = self.client.get(self.url_perfil)
        self.assertNotContains(
            respuesta, f'href="{reverse("perfil_especialista", args=[self.perfil.pk])}"')
        self.assertContains(respuesta, 'estará disponible cuando se verifique tu cuenta.')

    def test_mi_cuenta_ya_no_tiene_datos_profesionales(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.get(self.url)
        self.assertNotIn('perfil_form', respuesta.context)
        self.assertNotContains(respuesta, 'name="especialidad"')
        # Pero enlaza a donde están ahora
        self.assertContains(respuesta, f'href="{self.url_perfil}"')

    def test_paciente_no_ve_seccion_de_perfil_publico(self):
        self.client.force_login(self.paciente)
        self.assertNotContains(self.client.get(self.url), 'Perfil público')


class PerfilPublicoTests(TestCase):
    """RF-06: perfil público del especialista. Se ve sin sesión, solo si está verificado."""

    def setUp(self):
        self.doctor = Usuario.objects.create_user(
            'luis_fisio', 'luis.privado@example.com', CONTRASENA,
            first_name='Luis', last_name='Pérez', rol=Usuario.Rol.DOCTOR,
            telefono='33 1234 5678', mostrar_telefono=False)
        self.perfil = PerfilEspecialista.objects.create(
            usuario=self.doctor, especialidad='Fisioterapia deportiva',
            ciudad='Guadalajara', estado='Jalisco', direccion='Av. Vallarta 789',
            precio_min=600, precio_max=900, fecha_nacimiento=date(1990, 5, 10),
            credenciales='Licenciado en Fisioterapia', trayectoria='Diez años con atletas',
            estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)
        self.url = reverse('perfil_especialista', args=[self.perfil.pk])

    def cambiar_estado(self, estado):
        PerfilEspecialista.objects.filter(pk=self.perfil.pk).update(estado_verificacion=estado)

    def test_ruta(self):
        self.assertEqual(self.url, f'/especialistas/{self.perfil.pk}/')

    def test_verificado_se_ve_sin_sesion(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'usuarios/perfil_especialista.html')
        for texto in ('LP', 'Luis Pérez', 'Fisioterapia deportiva', 'Verificado',
                      'Guadalajara, Jalisco', 'Av. Vallarta 789', 'Ver en Maps',
                      'Licenciado en Fisioterapia', 'Diez años con atletas',
                      'Reseñas', 'Aún no hay reseñas'):
            self.assertContains(respuesta, texto)
        self.assertContains(respuesta, 'Precio aproximado: $600 – $900 por sesión')

    def test_pendiente_da_404(self):
        self.cambiar_estado(PerfilEspecialista.Verificacion.PENDIENTE)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_rechazado_da_404(self):
        self.cambiar_estado(PerfilEspecialista.Verificacion.RECHAZADO)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_inexistente_da_404(self):
        url = reverse('perfil_especialista', args=[self.perfil.pk + 999])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_cuenta_desactivada_da_404(self):
        Usuario.objects.filter(pk=self.doctor.pk).update(is_active=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_otro_usuario_con_sesion_tambien_recibe_404_si_no_esta_verificado(self):
        self.cambiar_estado(PerfilEspecialista.Verificacion.PENDIENTE)
        otro = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(otro)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_no_muestra_correo_ni_usuario(self):
        html = self.client.get(self.url).content.decode()
        self.assertNotIn('luis.privado@example.com', html)
        self.assertNotIn('luis_fisio', html)

    def test_telefono_oculto_si_no_quiere_mostrarlo(self):
        self.assertNotContains(self.client.get(self.url), '33 1234 5678')

    def test_telefono_visible_con_mostrar_telefono(self):
        Usuario.objects.filter(pk=self.doctor.pk).update(mostrar_telefono=True)
        self.assertContains(self.client.get(self.url), '33 1234 5678')

    def test_enlace_a_maps(self):
        respuesta = self.client.get(self.url)
        self.assertIn('Guadalajara', self.perfil.enlace_maps)
        self.assertTrue(self.perfil.enlace_maps.startswith(
            'https://www.google.com/maps/search/?api=1&query='))
        # Los espacios y comas van codificados en la URL
        self.assertIn('Av.%20Vallarta%20789%2C%20Guadalajara%2C%20Jalisco',
                      self.perfil.enlace_maps)
        self.assertContains(respuesta, 'target="_blank" rel="noopener')

    def test_botones_sin_sesion_llevan_a_entrar_con_next(self):
        respuesta = self.client.get(self.url)
        pk = self.perfil.pk
        entrar = reverse('entrar')
        # next lleva la página Próximamente con ?perfil= codificado (%3F = "?", %3D = "=")
        self.assertContains(respuesta, f'href="{entrar}?next=/chat/%3Fperfil%3D{pk}"')
        self.assertContains(respuesta, '¡Escríbeme!')

    def test_botones_con_sesion(self):
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(paciente)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, f'href="/chat/?perfil={self.perfil.pk}"')
        self.assertContains(self.client.get(reverse('chat')), 'Próximamente')

    def agregar_lunes(self):
        HorarioAtencion.objects.create(especialista=self.doctor, dia_semana=0,
                                       hora_inicio=hora_del_dia(9), hora_fin=hora_del_dia(13))

    def test_ya_no_tiene_el_boton_agendar_cita_sino_ver_mas_horarios(self):
        """El diseño "Perfil del especialista" trae un calendario corto y "Ver más horarios"."""
        self.agregar_lunes()
        pk = self.perfil.pk
        for iniciar_sesion in (False, True):
            with self.subTest(con_sesion=iniciar_sesion):
                if iniciar_sesion:
                    self.client.force_login(
                        Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA))
                respuesta = self.client.get(self.url)
                # Ver más horarios lleva al calendario completo, que se ve sin sesión
                self.assertContains(
                    respuesta, f'href="/especialistas/{pk}/agendar/">Ver más horarios</a>')
                # No hay un enlace "Agendar cita" a otra página (el botón de la
                # tarjeta del calendario sí se llama así, pero empieza sin href)
                self.assertNotContains(
                    respuesta, f'href="/especialistas/{pk}/agendar/">Agendar cita</a>')

    def test_calendario_corto_con_leyenda_y_barra_de_abajo(self):
        self.agregar_lunes()
        # Lunes 23 de noviembre de 2026, 10:30 (hora de México)
        lunes = datetime(2026, 11, 23, 10, 30, tzinfo=ZoneInfo('America/Mexico_City'))
        with mock.patch('usuarios.agenda.ahora_local', return_value=lunes):
            respuesta = self.client.get(self.url)
        for texto in ('id="calendario"', 'Calendario disponible', 'js/calendario.js',
                      'data-barra-cita', 'Agendar cita', 'Horarios del lunes 23',
                      'Libre', 'Elegido', 'Reservado', 'No atiende'):
            self.assertContains(respuesta, texto)
        html = respuesta.content.decode()
        # Solo se ven los días en que atiende (4 lunes) y el primero con horas libres
        self.assertEqual(html.count('data-dia-panel'), 4)
        self.assertEqual(len(re.findall(r'data-dia-panel[^>]*hidden', html)), 3)
        # Hoy son las 10:30: 11:00 y 12:00 siguen libres (en 24 horas, sin cero al inicio)
        self.assertIn('data-etiqueta="lunes 23 de noviembre · 11:00">11:00</a>', html)
        self.assertNotIn('>9:00<', html.split('data-dia-panel', 2)[1])

    def test_sin_horario_dice_que_no_lo_publica_y_no_trae_calendario(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'Este especialista todavía no publica su horario.')
        for texto in ('Ver más horarios', 'js/calendario.js', 'data-barra-cita',
                      'class="boton-hora"'):
            self.assertNotContains(respuesta, texto)

    def test_tiene_la_flecha_de_regresar_y_el_pie(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'class="boton-regresar" href="/"')
        for texto in ('Términos y condiciones', 'Política de privacidad', 'Ayuda'):
            self.assertContains(respuesta, texto)

    def test_sin_datos_opcionales_no_muestra_edad_ni_precio(self):
        PerfilEspecialista.objects.filter(pk=self.perfil.pk).update(
            precio_min=None, precio_max=None, fecha_nacimiento=None)
        respuesta = self.client.get(self.url)
        self.assertNotContains(respuesta, 'Precio aproximado')
        self.assertNotContains(respuesta, 'Edad')

    def test_no_permite_html_del_especialista(self):
        PerfilEspecialista.objects.filter(pk=self.perfil.pk).update(
            trayectoria='<script>alert(1)</script>')
        respuesta = self.client.get(self.url)
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        self.assertContains(respuesta, '&lt;script&gt;')


class ProximamenteRegresarAlPerfilTests(TestCase):
    """"Regresar" en Chat vuelve al perfil de ?perfil=<número>.
    (Agendar cita tiene sus propias pruebas: AgendarCitaTests y SolicitarCitaTests.)"""

    def setUp(self):
        self.paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        doctor = Usuario.objects.create_user(
            'luis', 'luis@example.com', CONTRASENA, first_name='Luis', last_name='Pérez',
            rol=Usuario.Rol.DOCTOR)
        self.perfil = PerfilEspecialista.objects.create(
            usuario=doctor, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
            estado='Jalisco', direccion='Av. 1',
            estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)
        self.url_perfil = reverse('perfil_especialista', args=[self.perfil.pk])

    def regresar(self, ruta, perfil):
        """Devuelve a dónde apunta el botón Regresar de la página."""
        self.client.force_login(self.paciente)
        respuesta = self.client.get(reverse(ruta), {'perfil': perfil})
        self.assertEqual(respuesta.status_code, 200)
        return re.search(r'class="boton-regresar" href="([^"]*)"',
                         respuesta.content.decode()).group(1)

    def test_regresar_apunta_al_perfil(self):
        self.assertEqual(self.regresar('chat', self.perfil.pk), self.url_perfil)

    def test_numero_inexistente_regresa_al_inicio(self):
        self.assertEqual(self.regresar('chat', self.perfil.pk + 999), reverse('inicio'))

    def test_perfil_pendiente_regresa_al_inicio(self):
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.assertEqual(self.regresar('chat', self.perfil.pk), reverse('inicio'))

    def test_texto_o_url_regresa_al_inicio(self):
        for valor in ('hola', 'https://malo.example.com', '//malo.example.com',
                      '-1', '1.5', '²', '9' * 30, ''):
            with self.subTest(valor=valor):
                self.assertEqual(self.regresar('chat', valor), reverse('inicio'))

    def test_sin_parametro_regresa_al_inicio(self):
        self.client.force_login(self.paciente)
        html = self.client.get(reverse('chat')).content.decode()
        self.assertIn(f'class="boton-regresar" href="{reverse("inicio")}"', html)

    def test_sin_sesion_entrar_conserva_perfil_y_regresa_al_perfil(self):
        siguiente = f"{reverse('chat')}?perfil={self.perfil.pk}"
        # 1. Sin sesión, la página manda a Entrar conservando ?perfil= en next
        respuesta = self.client.get(siguiente)
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next=/chat/%3Fperfil%3D{self.perfil.pk}",
                             fetch_redirect_response=False)
        # 2. Al entrar, Django lleva a next: la página Próximamente con ?perfil=
        respuesta = self.client.post(
            f"{reverse('entrar')}?next=/chat/%3Fperfil%3D{self.perfil.pk}",
            {'username': 'ana', 'password': CONTRASENA, 'next': siguiente})
        self.assertRedirects(respuesta, siguiente, fetch_redirect_response=False)
        # 3. Y ahí Regresar apunta al perfil
        html = self.client.get(siguiente).content.decode()
        self.assertIn(f'class="boton-regresar" href="{self.url_perfil}"', html)


class PerfilEspecialistaModeloTests(TestCase):
    """Propiedades y validaciones del modelo (edad, Maps, precios)."""

    def perfil(self, **datos):
        return PerfilEspecialista(especialidad='X', ciudad='Monterrey',
                                  estado='Nuevo León', direccion='Centro', **datos)

    @mock.patch('usuarios.models.timezone.localdate', return_value=date(2026, 11, 22))
    def test_edad(self, _hoy):
        self.assertEqual(self.perfil(fecha_nacimiento=date(1990, 11, 22)).edad, 36)  # cumple hoy
        self.assertEqual(self.perfil(fecha_nacimiento=date(1990, 11, 23)).edad, 35)  # mañana
        self.assertEqual(self.perfil(fecha_nacimiento=date(1990, 1, 1)).edad, 36)
        self.assertIsNone(self.perfil().edad)

    def test_enlace_maps_codifica_acentos(self):
        enlace = self.perfil().enlace_maps
        self.assertIn('Monterrey', enlace)
        self.assertIn('Nuevo%20Le%C3%B3n', enlace)

    def test_precio_minimo_mayor_que_maximo_no_es_valido(self):
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError) as error:
            self.perfil(precio_min=900, precio_max=500).clean()
        self.assertIn('precio_min', error.exception.message_dict)
        self.perfil(precio_min=500, precio_max=500).clean()  # iguales sí se permite


class DatosEjemploTests(TestCase):
    """El comando datos_ejemplo crea cuentas de prueba solo en desarrollo."""

    def correr(self, *argumentos):
        from io import StringIO
        from django.core.management import call_command
        call_command('datos_ejemplo', *argumentos, stdout=StringIO())

    @override_settings(DEBUG=True)
    def test_crea_50_especialistas_y_6_pacientes(self):
        self.correr()
        perfiles = PerfilEspecialista.objects.filter(usuario__username__startswith='ejemplo_')
        self.assertEqual(perfiles.count(), 50)
        self.assertEqual(Usuario.objects.filter(
            username__startswith='ejemplo_', rol=Usuario.Rol.DOCTOR).count(), 50)
        self.assertEqual(Usuario.objects.filter(
            username__startswith='ejemplo_', rol=Usuario.Rol.PACIENTE).count(), 6)
        # Todas las cuentas: misma contraseña, correo @example.com, sin permisos de admin
        for cuenta in Usuario.objects.filter(username__startswith='ejemplo_'):
            self.assertTrue(cuenta.check_password('Physio-Ejemplo-2026'))
            self.assertEqual(cuenta.email, f'{cuenta.username}@example.com')
            self.assertFalse(cuenta.is_staff or cuenta.is_superuser)
        # Todos traen los datos del perfil público, y son válidos
        for perfil in perfiles.select_related('usuario'):
            with self.subTest(usuario=perfil.usuario.username):
                self.assertTrue(perfil.precio_min and perfil.precio_max)
                self.assertTrue(perfil.fecha_nacimiento)
                self.assertTrue(perfil.credenciales and perfil.trayectoria)
                perfil.clean()
                self.assertGreaterEqual(
                    sum(c.isdigit() for c in perfil.usuario.telefono), 10)
        # Algunos no muestran su teléfono
        self.assertTrue(perfiles.filter(usuario__mostrar_telefono=False).exists())

    @override_settings(DEBUG=True)
    def test_estados_3_pendientes_y_1_rechazado(self):
        self.correr()
        Verificacion = PerfilEspecialista.Verificacion
        conteo = Counter(PerfilEspecialista.objects.values_list('estado_verificacion', flat=True))
        self.assertEqual(conteo[Verificacion.PENDIENTE], 3)
        self.assertEqual(conteo[Verificacion.RECHAZADO], 1)
        self.assertEqual(conteo[Verificacion.VERIFICADO], 46)
        marta = PerfilEspecialista.objects.get(usuario__username='ejemplo_marta')
        self.assertEqual(marta.estado_verificacion, Verificacion.PENDIENTE)

    @override_settings(DEBUG=True)
    def test_cubre_las_17_especialidades_con_al_menos_2(self):
        from .especialidades import ESPECIALIDADES
        self.correr()
        conteo = Counter(PerfilEspecialista.objects.values_list('especialidad', flat=True))
        # Contamos solo verificados: así cada especialidad se ve en el directorio
        verificados = Counter(PerfilEspecialista.objects.filter(
            estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO,
        ).values_list('especialidad', flat=True))
        for especialidad in ESPECIALIDADES:
            with self.subTest(especialidad=especialidad):
                self.assertGreaterEqual(conteo[especialidad], 2)
                self.assertGreaterEqual(verificados[especialidad], 2)
        # Y 2 escritas a mano con "Otra"
        self.assertEqual(conteo['Rehabilitación vestibular'], 1)
        self.assertEqual(conteo['Drenaje linfático'], 1)

    @override_settings(DEBUG=True)
    def test_ciudades_con_su_estado_y_nombres_sin_repetir(self):
        self.correr()
        estados = {'Ciudad de México': 'Ciudad de México', 'Guadalajara': 'Jalisco',
                   'Monterrey': 'Nuevo León', 'Puebla': 'Puebla', 'Querétaro': 'Querétaro',
                   'Mérida': 'Yucatán', 'León': 'Guanajuato', 'Tijuana': 'Baja California',
                   'Toluca': 'Estado de México', 'Oaxaca': 'Oaxaca'}
        perfiles = PerfilEspecialista.objects.select_related('usuario')
        self.assertEqual({p.ciudad for p in perfiles}, set(estados))  # las 10 ciudades
        for perfil in perfiles:
            self.assertEqual(perfil.estado, estados[perfil.ciudad])
        nombres = [p.usuario.get_full_name() for p in perfiles]
        self.assertEqual(len(nombres), len(set(nombres)))

    @override_settings(DEBUG=True)
    def test_los_5_originales_conservan_sus_datos(self):
        self.correr()
        laura = PerfilEspecialista.objects.select_related('usuario').get(
            usuario__username='ejemplo_laura')
        self.assertEqual(laura.usuario.get_full_name(), 'Laura Méndez Ruiz')
        self.assertEqual(laura.especialidad, 'Fisioterapia deportiva')
        self.assertEqual(laura.direccion, 'Av. Insurgentes Sur 1234, Del Valle')
        self.assertEqual(laura.usuario.telefono, '55 1234 5678')
        self.assertEqual((laura.precio_min, laura.precio_max), (600, 900))
        self.assertEqual(laura.fecha_nacimiento, date(1988, 4, 12))
        originales = {
            'ejemplo_carlos': ('Carlos Hernández Soto', 'Fisioterapia neurológica',
                               'Ciudad de México', 'verificado', date(1982, 9, 3)),
            'ejemplo_sofia': ('Sofía Ramírez Ortega', 'Fisioterapia geriátrica',
                              'Guadalajara', 'verificado', date(1991, 1, 27)),
            'ejemplo_diego': ('Diego Torres Vega', 'Fisioterapia pediátrica',
                              'Monterrey', 'verificado', date(1993, 6, 18)),
            'ejemplo_marta': ('Marta Jiménez Cruz', 'Fisioterapia cardiorrespiratoria',
                              'Ciudad de México', 'pendiente', date(1986, 11, 5)),
        }
        for usuario, (nombre, especialidad, ciudad, estado, nacimiento) in originales.items():
            with self.subTest(usuario=usuario):
                perfil = PerfilEspecialista.objects.select_related('usuario').get(
                    usuario__username=usuario)
                self.assertEqual(perfil.usuario.get_full_name(), nombre)
                self.assertEqual(perfil.especialidad, especialidad)
                self.assertEqual(perfil.ciudad, ciudad)
                self.assertEqual(perfil.estado_verificacion, estado)
                self.assertEqual(perfil.fecha_nacimiento, nacimiento)
                self.assertTrue(perfil.usuario.mostrar_telefono)

    @override_settings(DEBUG=True)
    def test_correrlo_dos_veces_no_duplica_y_da_lo_mismo(self):
        self.correr()
        antes = list(PerfilEspecialista.objects.order_by('usuario__username').values(
            'usuario__username', 'especialidad', 'ciudad', 'direccion', 'precio_min',
            'fecha_nacimiento', 'estado_verificacion'))
        self.correr()
        self.assertEqual(Usuario.objects.filter(username__startswith='ejemplo_').count(), 56)
        self.assertEqual(PerfilEspecialista.objects.count(), 50)
        despues = list(PerfilEspecialista.objects.order_by('usuario__username').values(
            'usuario__username', 'especialidad', 'ciudad', 'direccion', 'precio_min',
            'fecha_nacimiento', 'estado_verificacion'))
        self.assertEqual(antes, despues)  # datos fijos: siempre lo mismo

    @override_settings(DEBUG=True)
    def test_imprime_resumen_y_no_la_lista(self):
        from io import StringIO
        from django.core.management import call_command
        salida = StringIO()
        call_command('datos_ejemplo', stdout=salida)
        texto = salida.getvalue()
        self.assertIn('50 especialistas y 6 pacientes', texto)
        self.assertIn('Pendiente: 3', texto)
        self.assertIn('Rechazado: 1', texto)
        self.assertIn('Verificado: 46', texto)
        self.assertIn('Fisioterapia deportiva', texto)
        self.assertNotIn('ejemplo_alejandro', texto)  # no lista a cada persona

    @override_settings(DEBUG=True)
    def test_borrar_solo_quita_las_cuentas_de_ejemplo(self):
        Usuario.objects.create_user('real', 'real@example.com', CONTRASENA)
        self.correr()
        self.correr('--borrar')
        self.assertFalse(Usuario.objects.filter(username__startswith='ejemplo_').exists())
        self.assertFalse(PerfilEspecialista.objects.exists())
        self.assertTrue(Usuario.objects.filter(username='real').exists())

    @override_settings(DEBUG=False)
    def test_no_funciona_en_produccion(self):
        from django.core.management import CommandError
        with self.assertRaises(CommandError):
            self.correr()
        self.assertFalse(Usuario.objects.exists())


def crear_especialista(usuario, nombre, apellido, especialidad='Fisioterapia geriátrica',
                       ciudad='Guadalajara', estado='Jalisco',
                       verificacion=PerfilEspecialista.Verificacion.VERIFICADO, **datos):
    """Crea un usuario doctor con su perfil (verificado, salvo que se diga otra cosa)."""
    doctor = Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=Usuario.Rol.DOCTOR,
        telefono='55 9876 5432', mostrar_telefono=True)
    return PerfilEspecialista.objects.create(
        usuario=doctor, especialidad=especialidad, ciudad=ciudad, estado=estado,
        direccion='Calle 1', estado_verificacion=verificacion, **datos)


class BuscarEspecialistasTests(TestCase):
    """RF-07: directorio público con filtros de texto y ciudad."""

    def setUp(self):
        self.url = reverse('buscar_especialistas')
        self.luis = crear_especialista(
            'luis_fisio', 'Luis', 'Pérez', 'Fisioterapia deportiva',
            precio_min=600, precio_max=900)
        self.ana = crear_especialista(
            'ana_fisio', 'Ana', 'García', 'Fisioterapia neurológica',
            ciudad='Puebla', estado='Puebla')
        self.pendiente = crear_especialista(
            'pend_fisio', 'Pedro', 'Pendiente', 'Fisioterapia deportiva',
            ciudad='Mérida', estado='Yucatán',
            verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.rechazado = crear_especialista(
            'rech_fisio', 'Raúl', 'Rechazado', ciudad='Toluca', estado='México',
            verificacion=PerfilEspecialista.Verificacion.RECHAZADO)
        self.inactivo = crear_especialista(
            'inac_fisio', 'Iván', 'Inactivo', ciudad='Oaxaca', estado='Oaxaca')
        Usuario.objects.filter(pk=self.inactivo.usuario.pk).update(is_active=False)

    def nombres(self, respuesta):
        return [p.usuario.get_full_name() for p in respuesta.context['pagina'].object_list]

    def test_ruta_y_funciona_sin_sesion(self):
        self.assertEqual(self.url, '/especialistas/')
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'usuarios/buscar_especialistas.html')

    def test_solo_verificados_y_activos(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(self.nombres(respuesta), ['Ana García', 'Luis Pérez'])  # alfabético
        for oculto in ('Pedro Pendiente', 'Raúl Rechazado', 'Iván Inactivo'):
            self.assertNotContains(respuesta, oculto)

    def test_tarjeta_muestra_datos_publicos(self):
        respuesta = self.client.get(self.url)
        for texto in ('LP', 'Luis Pérez', 'Fisioterapia deportiva', 'Verificado',
                      'Guadalajara, Jalisco', 'Precio aproximado: $600 – $900 por sesión',
                      'Ver perfil'):
            self.assertContains(respuesta, texto)
        url_perfil = reverse('perfil_especialista', args=[self.luis.pk])
        self.assertContains(respuesta, f'href="{url_perfil}?desde=busqueda"')

    def test_sin_precio_no_muestra_precio(self):
        respuesta = self.client.get(self.url, {'q': 'Ana'})
        self.assertNotContains(respuesta, 'Precio aproximado')

    def test_html_no_tiene_correos_usuarios_ni_telefonos(self):
        html = self.client.get(self.url).content.decode()
        self.assertNotIn('@correo-privado.example', html)
        self.assertNotIn('55 9876 5432', html)
        for usuario in ('luis_fisio', 'ana_fisio', 'pend_fisio'):
            self.assertNotIn(usuario, html)

    def test_filtra_por_nombre_apellido_y_especialidad(self):
        for texto, esperado in (('luis', ['Luis Pérez']), ('García', ['Ana García']),
                                ('neurológica', ['Ana García']),
                                ('luis deportiva', ['Luis Pérez']),
                                ('Luis Pérez', ['Luis Pérez'])):
            with self.subTest(texto=texto):
                self.assertEqual(self.nombres(self.client.get(self.url, {'q': texto})), esperado)

    def test_mayusculas_y_acentos_no_importan(self):
        for texto in ('LUIS', 'perez', 'PÉREZ', 'DEPORTIVA'):
            with self.subTest(texto=texto):
                self.assertEqual(self.nombres(self.client.get(self.url, {'q': texto})),
                                 ['Luis Pérez'])

    def test_filtra_por_ciudad_con_titulo(self):
        respuesta = self.client.get(self.url, {'ciudad': 'Puebla'})
        self.assertEqual(self.nombres(respuesta), ['Ana García'])
        self.assertContains(respuesta, 'Especialistas en Puebla')
        self.assertContains(respuesta, '<option value="Puebla" selected>')

    def test_texto_y_ciudad_juntos(self):
        respuesta = self.client.get(self.url, {'q': 'luis', 'ciudad': 'Puebla'})
        self.assertEqual(self.nombres(respuesta), [])

    def test_ciudad_desconocida_se_ignora(self):
        respuesta = self.client.get(self.url, {'ciudad': 'Mérida'})  # solo tiene un pendiente
        self.assertEqual(respuesta.context['ciudad'], '')
        self.assertEqual(len(self.nombres(respuesta)), 2)

    def test_selector_solo_tiene_ciudades_de_verificados(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.context['ciudades'], ['Guadalajara', 'Puebla'])
        self.assertContains(respuesta, '<option value="">Todas</option>')
        for ciudad in ('Mérida', 'Toluca', 'Oaxaca'):
            self.assertNotContains(respuesta, f'<option value="{ciudad}"')

    def test_selector_sin_repetidas_y_en_orden(self):
        crear_especialista('otro_gdl', 'Beto', 'Ruiz')  # otra vez Guadalajara
        crear_especialista('otro_ags', 'Carla', 'Díaz', ciudad='Aguascalientes',
                           estado='Aguascalientes')
        self.assertEqual(self.client.get(self.url).context['ciudades'],
                         ['Aguascalientes', 'Guadalajara', 'Puebla'])

    def test_estado_vacio_con_enlace_para_quitar_filtros(self):
        respuesta = self.client.get(self.url, {'q': 'nadie se llama así'})
        self.assertContains(respuesta, 'No encontramos especialistas para')
        self.assertContains(respuesta, f'href="{self.url}">Quitar filtros')

    def test_texto_de_mas_de_100_caracteres_no_rompe(self):
        respuesta = self.client.get(self.url, {'q': 'x' * 5000})
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(len(respuesta.context['q']), 100)
        self.assertContains(respuesta, 'maxlength="100"')

    def test_valores_raros_no_rompen(self):
        for datos in ({'q': "' OR 1=1 --"}, {'q': '%_%'}, {'ciudad': '<script>'},
                      {'pagina': 'abc'}, {'pagina': '99999'}, {'pagina': '-1'}):
            with self.subTest(datos=datos):
                self.assertEqual(self.client.get(self.url, datos).status_code, 200)

    def test_no_permite_html_en_resultados(self):
        PerfilEspecialista.objects.filter(pk=self.luis.pk).update(
            especialidad='<script>alert(1)</script>')
        respuesta = self.client.get(self.url)
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        self.assertContains(respuesta, '&lt;script&gt;')


class PaginacionBusquedaTests(TestCase):
    """10 resultados por página; los enlaces conservan los filtros."""

    def setUp(self):
        self.url = reverse('buscar_especialistas')
        for i in range(12):
            crear_especialista(f'gdl_{i}', f'Nombre{i:02d}', 'Deportivo',
                               especialidad='Fisioterapia deportiva')
        crear_especialista('pue', 'Otra', 'Persona', ciudad='Puebla', estado='Puebla')

    def test_diez_por_pagina(self):
        respuesta = self.client.get(self.url, {'q': 'deportiva'})
        self.assertEqual(len(respuesta.context['pagina'].object_list), 10)
        self.assertContains(respuesta, 'Página 1 de 2')
        respuesta = self.client.get(self.url, {'q': 'deportiva', 'pagina': '2'})
        self.assertEqual(len(respuesta.context['pagina'].object_list), 2)

    def test_mostrando_n_de_total_arriba_y_abajo(self):
        respuesta = self.client.get(self.url, {'q': 'deportiva'})
        # 12 resultados con filtro: página 1 muestra 1–10 de 12, arriba y abajo
        self.assertContains(respuesta, 'Mostrando 1&ndash;10 de 12', count=2)
        respuesta = self.client.get(self.url, {'q': 'deportiva', 'pagina': '2'})
        self.assertContains(respuesta, 'Mostrando 11&ndash;12 de 12', count=2)
        self.assertContains(respuesta, 'Página 2 de 2', count=2)

    def test_enlaces_conservan_filtros(self):
        filtros = {'q': 'fisio deportiva', 'ciudad': 'Guadalajara'}
        # & se escribe &amp; dentro del HTML
        respuesta = self.client.get(self.url, filtros)
        self.assertContains(
            respuesta, 'href="?q=fisio+deportiva&amp;ciudad=Guadalajara&amp;pagina=2"')
        respuesta = self.client.get(self.url, dict(filtros, pagina='2'))
        self.assertContains(
            respuesta, 'href="?q=fisio+deportiva&amp;ciudad=Guadalajara&amp;pagina=1"')
        self.assertEqual(len(respuesta.context['pagina'].object_list), 2)

    def test_ver_perfil_lleva_filtros_y_pagina(self):
        respuesta = self.client.get(
            self.url, {'q': 'deportiva', 'ciudad': 'Guadalajara', 'pagina': '2'})
        self.assertContains(
            respuesta, '?desde=busqueda&amp;q=deportiva&amp;ciudad=Guadalajara&amp;pagina=2"')


class RegresarDelPerfilALaBusquedaTests(TestCase):
    """El Regresar del perfil vuelve a la búsqueda con sus filtros, o al inicio."""

    def setUp(self):
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez', ciudad='Guadalajara')
        self.url = reverse('perfil_especialista', args=[self.perfil.pk])
        self.busqueda = reverse('buscar_especialistas')

    def regresar(self, datos):
        respuesta = self.client.get(self.url, datos)
        self.assertEqual(respuesta.status_code, 200)
        return re.search(r'class="boton-regresar" href="([^"]*)"',
                         respuesta.content.decode()).group(1)

    def test_sin_desde_regresa_al_inicio(self):
        self.assertEqual(self.regresar({}), reverse('inicio'))

    def test_desde_busqueda_sin_filtros(self):
        self.assertEqual(self.regresar({'desde': 'busqueda'}), self.busqueda)

    def test_conserva_filtros_y_pagina(self):
        self.assertEqual(
            self.regresar({'desde': 'busqueda', 'q': 'Luis Pérez', 'ciudad': 'guadalajara',
                           'pagina': '3'}),
            f'{self.busqueda}?q=Luis+P%C3%A9rez&amp;ciudad=Guadalajara&amp;pagina=3')

    def test_el_enlace_de_la_busqueda_regresa_a_ella(self):
        respuesta = self.client.get(self.busqueda, {'q': 'luis', 'ciudad': 'Guadalajara'})
        enlace = re.search(r'href="(/especialistas/\d+/\?[^"]*)"',
                           respuesta.content.decode()).group(1).replace('&amp;', '&')
        html = self.client.get(enlace).content.decode()
        self.assertIn(
            f'class="boton-regresar" href="{self.busqueda}?q=luis&amp;ciudad=Guadalajara"', html)

    def test_rechaza_valores_inseguros(self):
        for valor in ('https://malo.example.com', '//malo.example.com',
                      'javascript:alert(1)', 'Busqueda', ''):
            with self.subTest(valor=valor):
                self.assertEqual(self.regresar({'desde': valor}), reverse('inicio'))

    def test_limpia_filtros_inseguros(self):
        regreso = self.regresar({
            'desde': 'busqueda', 'q': '"><script>alert(1)</script>',
            'ciudad': 'https://malo.example.com', 'pagina': '//malo.example.com',
            'next': 'https://malo.example.com'})
        self.assertTrue(regreso.startswith(f'{self.busqueda}?q='))
        self.assertNotIn('malo', regreso)
        self.assertNotIn('<', regreso)
        self.assertNotIn('"', regreso)

    def test_texto_largo_se_recorta(self):
        regreso = self.regresar({'desde': 'busqueda', 'q': 'x' * 500})
        self.assertEqual(regreso, f'{self.busqueda}?q={"x" * 100}')


class InicioEsElBuscadorTests(TestCase):
    """El inicio (/) es el buscador: mismo formulario, tarjetas y paginación."""

    def setUp(self):
        self.url = reverse('inicio')
        self.perfil = crear_especialista('luis_fisio', 'Luis', 'Pérez', 'Fisioterapia deportiva')
        self.paciente = Usuario.objects.create_user(
            'ana', 'ana@example.com', CONTRASENA, first_name='Ana')

    def revisar_buscador(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'usuarios/buscar_especialistas.html')
        for texto in (f'action="{self.url}"', 'name="q"', 'name="ciudad"',
                      'Buscar</button>', 'Luis Pérez', 'Ver perfil'):
            self.assertContains(respuesta, texto)
        return respuesta

    def test_buscador_sin_sesion(self):
        self.revisar_buscador()

    def test_buscador_con_sesion(self):
        self.client.force_login(self.paciente)
        self.revisar_buscador()

    def test_ya_no_muestra_datos_de_la_cuenta(self):
        self.client.force_login(self.paciente)
        respuesta = self.client.get(self.url)
        self.assertNotContains(respuesta, 'Tu tipo de cuenta')
        self.assertNotContains(respuesta, 'Hola, ')
        self.assertNotContains(respuesta, 'boton-secundario" href="/mi-cuenta/"')
        # La cuenta sigue en el menú del paciente (Mi cuenta) y está Salir
        self.assertContains(
            respuesta, f'class="barra-rol-enlace" href="{reverse("mi_cuenta")}">Mi cuenta</a>')
        self.assertContains(respuesta, f'action="{reverse("salir")}"')

    def test_filtros_y_paginacion_en_el_inicio(self):
        for i in range(11):
            crear_especialista(f'gdl_{i}', f'Nombre{i:02d}', 'Deportivo',
                               especialidad='Fisioterapia deportiva')
        respuesta = self.client.get(self.url, {'q': 'deportiva', 'ciudad': 'Guadalajara'})
        self.assertEqual(len(respuesta.context['pagina'].object_list), 10)
        self.assertContains(respuesta, 'href="?q=deportiva&amp;ciudad=Guadalajara&amp;pagina=2"')
        self.assertContains(respuesta, 'Especialistas en Guadalajara')

    def test_quitar_filtros_vuelve_al_inicio(self):
        respuesta = self.client.get(self.url, {'q': 'nadie'})
        self.assertContains(respuesta, f'href="{self.url}">Quitar filtros')

    def test_sin_boton_regresar_en_el_inicio(self):
        self.assertNotContains(self.client.get(self.url), 'class="boton-regresar"')
        # En /especialistas/ sí está y lleva al inicio
        self.assertContains(self.client.get(reverse('buscar_especialistas')),
                            f'class="boton-regresar" href="{self.url}"')

    def test_ver_perfil_desde_el_inicio_regresa_al_inicio_con_filtros(self):
        respuesta = self.client.get(self.url, {'q': 'luis'})
        url_perfil = reverse('perfil_especialista', args=[self.perfil.pk])
        self.assertContains(respuesta, f'href="{url_perfil}?desde=inicio&amp;q=luis"')
        html = self.client.get(url_perfil, {'desde': 'inicio', 'q': 'luis'}).content.decode()
        self.assertIn(f'class="boton-regresar" href="{self.url}?q=luis"', html)

    def test_especialistas_sigue_funcionando(self):
        self.assertEqual(reverse('buscar_especialistas'), '/especialistas/')
        self.assertContains(self.client.get(reverse('buscar_especialistas')), 'Luis Pérez')


class MiCuentaTipoDeCuentaTests(TestCase):
    """Mi cuenta muestra el tipo de cuenta (antes estaba en el inicio)."""

    def test_muestra_tipo_de_cuenta(self):
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(paciente)
        self.assertContains(self.client.get(reverse('mi_cuenta')),
                            'Tipo de cuenta: <strong>Paciente</strong>')

    def test_especialista_ve_tipo_y_aviso_arriba(self):
        perfil = crear_especialista(
            'luis', 'Luis', 'Pérez', verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(perfil.usuario)
        html = self.client.get(reverse('mi_cuenta')).content.decode()
        self.assertIn('Tipo de cuenta: <strong>Especialista</strong>', html)
        # El aviso de verificación ahora está arriba en "Mi perfil y verificación"
        html = self.client.get(reverse('mi_perfil')).content.decode()
        self.assertLess(html.index('Tu perfil está en revisión'),
                        html.index('<form method="post" class="formulario formulario-compacto"'))


class SinComentariosVisiblesTests(TestCase):
    """Un {# #} de varias líneas se ve como texto en pantalla. Ninguna página debe tenerlo."""

    def test_ninguna_pagina_muestra_comentarios(self):
        perfil = crear_especialista('luis', 'Luis', 'Pérez')
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        rutas = [reverse('inicio'), reverse('buscar_especialistas'),
                 reverse('perfil_especialista', args=[perfil.pk]),
                 reverse('registro'), reverse('registro_paciente'),
                 reverse('registro_especialista'), reverse('entrar')]
        for ruta in rutas:
            with self.subTest(ruta=ruta):
                self.assertNotContains(self.client.get(ruta), '{#')
        # Con sesión: la pantalla de inicio de cada rol, perfil y Mi cuenta
        for usuario, inicio in ((paciente, 'inicio'), (perfil.usuario, 'mi_perfil')):
            self.client.force_login(usuario)
            for ruta in (reverse(inicio), reverse('mi_cuenta'), rutas[2]):
                with self.subTest(usuario=usuario.username, ruta=ruta):
                    self.assertNotContains(self.client.get(ruta), '{#')


class EspecialidadesTests(TestCase):
    """Lista única de especialidades: selector con "Otra" en registro y Mi perfil y verificación."""

    url_registro = reverse('registro_especialista')
    url_perfil = reverse('mi_perfil')

    def test_lista_tiene_17_sin_repetir(self):
        from .especialidades import ESPECIALIDADES
        self.assertEqual(len(ESPECIALIDADES), 17)
        self.assertEqual(len(set(ESPECIALIDADES)), 17)
        self.assertEqual(ESPECIALIDADES[0], 'Fisioterapia ortopédica y traumatológica')
        self.assertEqual(ESPECIALIDADES[-1], 'Fisioterapia dermatofuncional y estética')

    # --- Registro ---

    def test_registro_con_especialidad_de_la_lista(self):
        respuesta = self.client.post(self.url_registro, datos_especialista(
            especialidad='Acupuntura y punción seca', especialidad_otra='se ignora'))
        self.assertRedirects(respuesta, self.url_perfil)
        self.assertEqual(PerfilEspecialista.objects.get().especialidad,
                         'Acupuntura y punción seca')

    def test_registro_con_otra_guarda_el_texto(self):
        respuesta = self.client.post(self.url_registro, datos_especialista(
            especialidad='otra', especialidad_otra='  Fisioterapia vestibular  '))
        self.assertRedirects(respuesta, self.url_perfil)
        self.assertEqual(PerfilEspecialista.objects.get().especialidad, 'Fisioterapia vestibular')

    def test_otra_sin_texto_da_error(self):
        respuesta = self.client.post(self.url_registro, datos_especialista(
            especialidad='otra', especialidad_otra='   '))
        self.assertFalse(Usuario.objects.exists())
        self.assertEqual(respuesta.context['form'].errors['especialidad_otra'],
                         ['Escribe tu especialidad.'])

    def test_otra_con_mas_de_100_caracteres_da_error(self):
        respuesta = self.client.post(self.url_registro, datos_especialista(
            especialidad='otra', especialidad_otra='x' * 101))
        self.assertFalse(Usuario.objects.exists())
        self.assertIn('especialidad_otra', respuesta.context['form'].errors)

    def test_valor_fuera_de_la_lista_se_rechaza(self):
        for valor in ('Brujería', 'Fisioterapia general', 'OTRA', '<script>'):
            with self.subTest(valor=valor):
                respuesta = self.client.post(self.url_registro, datos_especialista(
                    especialidad=valor, especialidad_otra='Algo'))
                self.assertFalse(Usuario.objects.exists())
                self.assertEqual(respuesta.context['form'].errors['especialidad'],
                                 ['Elige una especialidad de la lista u "Otra".'])

    def test_registro_muestra_selector_con_otra(self):
        respuesta = self.client.get(self.url_registro)
        self.assertContains(respuesta, '<select name="especialidad"')
        self.assertContains(respuesta, 'data-especialidad="id_especialidad_otra"')
        self.assertContains(respuesta, '<option value="otra">Otra</option>')
        self.assertContains(respuesta, '<option value="Fisioterapia deportiva">')
        self.assertContains(respuesta, 'Escribe tu especialidad')
        self.assertContains(respuesta, 'js/especialidad.js')

    # --- Mi perfil y verificación ---

    def crear_doctor(self, especialidad):
        perfil = crear_especialista('luis', 'Luis', 'Pérez', especialidad=especialidad)
        self.client.force_login(perfil.usuario)
        return perfil

    def datos_cuenta(self, **cambios):
        datos = {'email': 'luis@correo-privado.example', 'first_name': 'Luis',
                 'last_name': 'Pérez', 'telefono': '55 9876 5432', 'mostrar_telefono': 'on',
                 'ciudad': 'Guadalajara', 'municipio': 'Guadalajara', 'estado': 'Jalisco',
                 'direccion': 'Calle 1'}
        datos.update(cambios)
        return datos

    def test_mi_perfil_preselecciona_la_de_la_lista(self):
        self.crear_doctor('Fisioterapia pediátrica')
        respuesta = self.client.get(self.url_perfil)
        form = respuesta.context['perfil_form']
        self.assertEqual(form['especialidad'].value(), 'Fisioterapia pediátrica')
        self.assertFalse(form['especialidad_otra'].value())
        self.assertContains(respuesta,
                            '<option value="Fisioterapia pediátrica" selected>')

    def test_mi_perfil_preselecciona_otra_con_su_texto(self):
        self.crear_doctor('Fisioterapia vestibular')
        respuesta = self.client.get(self.url_perfil)
        form = respuesta.context['perfil_form']
        self.assertEqual(form['especialidad'].value(), 'otra')
        self.assertEqual(form['especialidad_otra'].value(), 'Fisioterapia vestibular')
        self.assertContains(respuesta, '<option value="otra" selected>Otra</option>')
        self.assertContains(respuesta, 'value="Fisioterapia vestibular"')

    def test_mi_perfil_cambia_a_otra_y_de_vuelta_a_la_lista(self):
        perfil = self.crear_doctor('Fisioterapia deportiva')
        self.client.post(self.url_perfil, self.datos_cuenta(
            especialidad='otra', especialidad_otra='Fisioterapia vestibular'))
        perfil.refresh_from_db()
        self.assertEqual(perfil.especialidad, 'Fisioterapia vestibular')

        self.client.post(self.url_perfil, self.datos_cuenta(
            especialidad='Fisioterapia geriátrica', especialidad_otra='Fisioterapia vestibular'))
        perfil.refresh_from_db()
        self.assertEqual(perfil.especialidad, 'Fisioterapia geriátrica')

    def test_mi_perfil_otra_sin_texto_no_guarda(self):
        perfil = self.crear_doctor('Fisioterapia deportiva')
        respuesta = self.client.post(self.url_perfil, self.datos_cuenta(
            especialidad='otra', especialidad_otra=''))
        self.assertIn('especialidad_otra', respuesta.context['perfil_form'].errors)
        perfil.refresh_from_db()
        self.assertEqual(perfil.especialidad, 'Fisioterapia deportiva')

    def test_mi_perfil_rechaza_valor_fuera_de_la_lista(self):
        perfil = self.crear_doctor('Fisioterapia deportiva')
        respuesta = self.client.post(self.url_perfil, self.datos_cuenta(especialidad='Brujería'))
        self.assertIn('especialidad', respuesta.context['perfil_form'].errors)
        perfil.refresh_from_db()
        self.assertEqual(perfil.especialidad, 'Fisioterapia deportiva')

    # --- Buscador ---

    def lista_sugerencias(self, ruta):
        """Devuelve (HTML completo, etiqueta del campo, etiqueta de apertura de la lista)."""
        html = self.client.get(ruta).content.decode()
        campo = re.search(r'<input[^>]*name="q"[^>]*>', html).group(0)
        lista = re.search(r'<div[^>]*id="lista-sugerencias"[^>]*>', html).group(0)
        return html, campo, lista

    def opciones(self, html, grupo):
        """Textos de las opciones de un grupo ('especialidad' o 'nombre'), en orden."""
        return re.findall(
            r'<div class="sugerencia" id="sugerencia-\w+-\d+" role="option" '
            rf'aria-selected="false" data-grupo="{grupo}"[^>]*>([^<]*)</div>', html)

    def test_buscador_tiene_lista_propia_con_las_17(self):
        from .especialidades import ESPECIALIDADES
        for ruta in (reverse('inicio'), reverse('buscar_especialistas')):
            with self.subTest(ruta=ruta):
                html, campo, _ = self.lista_sugerencias(ruta)
                self.assertNotIn('<datalist', html)
                # Texto del diseño "Inicio": el campo busca por nombre, especialidad o ciudad
                self.assertIn('placeholder="Nombre, especialidad o ciudad"', campo)
                # las 17, en el orden de especialidades.py
                self.assertEqual(self.opciones(html, 'especialidad'), list(ESPECIALIDADES))
                self.assertIn('js/sugerencias.js', html)

    def test_lista_de_sugerencias_es_accesible(self):
        crear_especialista('luis', 'Luis', 'Pérez')
        html, campo, lista = self.lista_sugerencias(reverse('inicio'))
        for atributo in ('role="combobox"', 'aria-expanded="false"',
                         'aria-controls="lista-sugerencias"', 'aria-autocomplete="list"',
                         'autocomplete="off"'):
            self.assertIn(atributo, campo)
        self.assertIn('role="listbox"', lista)
        self.assertIn('aria-label="Sugerencias"', lista)
        # Empieza oculta: sin JavaScript el campo es un texto normal
        self.assertIn(' hidden', lista)
        # Tres grupos con encabezado visible que no se puede elegir
        for grupo, titulo in (('grupo-especialidades', 'Especialidades'),
                              ('grupo-especialistas', 'Especialistas'),
                              ('grupo-lugares', 'Lugares')):
            self.assertIn(f'role="group" aria-labelledby="{grupo}"', html)
            self.assertIn(f'id="{grupo}" role="presentation" data-encabezado>{titulo}</div>',
                          html)
        # Los id de las opciones no se repiten (aria-activedescendant los usa)
        ids = re.findall(r'id="(sugerencia-\w+-\d+)"', html)
        self.assertEqual(len(ids), 19)  # 17 especialidades + 1 nombre + 1 lugar (Jalisco)
        self.assertEqual(len(set(ids)), 19)

    def test_sin_javascript_la_busqueda_escrita_funciona(self):
        crear_especialista('vesti', 'Rosa', 'Luna', especialidad='Fisioterapia vestibular')
        _, campo, _ = self.lista_sugerencias(reverse('inicio') + '?q=vestibular')
        self.assertIn('value="vestibular"', campo)
        self.assertIn('name="q"', campo)

    def test_buscar_especialidad_de_la_lista_encuentra_a_quien_la_eligio(self):
        crear_especialista('suelo', 'Rosa', 'Luna',
                           especialidad='Fisioterapia uroginecológica y obstétrica (suelo pélvico)')
        crear_especialista('ortho', 'Beto', 'Sol',
                           especialidad='Fisioterapia ortopédica y traumatológica')
        crear_especialista('labor', 'Carla', 'Mar',
                           especialidad='Fisioterapia laboral, ocupacional y ergonomía')
        for texto, esperado in (
                ('Fisioterapia uroginecológica y obstétrica (suelo pélvico)', ['Rosa Luna']),
                ('suelo pélvico', ['Rosa Luna']),
                ('Fisioterapia laboral, ocupacional y ergonomía', ['Carla Mar']),
                ('Fisioterapia ortopédica y traumatológica', ['Beto Sol'])):
            with self.subTest(texto=texto):
                respuesta = self.client.get(reverse('inicio'), {'q': texto})
                self.assertEqual([p.usuario.get_full_name() for p in respuesta.context['pagina']],
                                 esperado)

    def test_buscar_especialidad_escrita_con_otra(self):
        crear_especialista('vesti', 'Rosa', 'Luna', especialidad='Fisioterapia vestibular')
        respuesta = self.client.get(reverse('inicio'), {'q': 'vestibular'})
        self.assertContains(respuesta, 'Rosa Luna')

    # --- Sugerencias con nombres de especialistas ---

    def test_sugerencias_solo_con_nombres_de_verificados_y_activos(self):
        crear_especialista('carlos_hs', 'Carlos', 'Hernández Soto')
        crear_especialista('ana_g', 'Ana', 'García')
        crear_especialista('pend_x', 'Pedro', 'Pendiente',
                           verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        crear_especialista('rech_x', 'Raúl', 'Rechazado',
                           verificacion=PerfilEspecialista.Verificacion.RECHAZADO)
        inactivo = crear_especialista('inac_x', 'Iván', 'Inactivo')
        Usuario.objects.filter(pk=inactivo.usuario.pk).update(is_active=False)
        # Un paciente no es especialista: no aparece
        Usuario.objects.create_user('paci', 'paci@example.com', CONTRASENA,
                                    first_name='Paty', last_name='Paciente')

        html, _, _ = self.lista_sugerencias(reverse('inicio'))
        # En orden alfabético
        self.assertEqual(self.opciones(html, 'nombre'), ['Ana García', 'Carlos Hernández Soto'])
        for oculto in ('Pedro Pendiente', 'Raúl Rechazado', 'Iván Inactivo', 'Paty Paciente'):
            self.assertNotIn(oculto, html)

    def test_sugerencias_no_tienen_usuarios_ni_correos(self):
        crear_especialista('carlos_hs', 'Carlos', 'Hernández Soto')
        html, _, _ = self.lista_sugerencias(reverse('inicio'))
        self.assertIn('Carlos Hernández Soto', html)
        self.assertNotIn('carlos_hs', html)
        self.assertNotIn('@correo-privado.example', html)
        self.assertNotIn('55 9876 5432', html)

    def test_nombres_repetidos_aparecen_una_vez(self):
        crear_especialista('ana_1', 'Ana', 'García')
        crear_especialista('ana_2', 'Ana', 'García', ciudad='Puebla', estado='Puebla')
        html, _, _ = self.lista_sugerencias(reverse('inicio'))
        self.assertEqual(self.opciones(html, 'nombre'), ['Ana García'])

    def test_sin_especialistas_no_hay_grupo_de_nombres(self):
        html, _, _ = self.lista_sugerencias(reverse('inicio'))
        self.assertNotIn('grupo-especialistas', html)

    def test_elegir_un_nombre_busca_igual_que_escribirlo(self):
        crear_especialista('carlos_hs', 'Carlos', 'Hernández Soto')
        crear_especialista('ana_g', 'Ana', 'García')
        # El JavaScript escribe el nombre completo en el campo; el servidor lo busca
        for texto in ('Carlos Hernández Soto', 'hernandez', 'carlos soto'):
            with self.subTest(texto=texto):
                respuesta = self.client.get(reverse('inicio'), {'q': texto})
                self.assertEqual([p.usuario.get_full_name() for p in respuesta.context['pagina']],
                                 ['Carlos Hernández Soto'])


class DatosEjemploEspecialidadesTests(TestCase):
    """datos_ejemplo usa la lista y al volver a correrlo actualiza los perfiles."""

    @override_settings(DEBUG=True)
    def test_usa_la_lista_y_actualiza_perfiles_viejos(self):
        from io import StringIO
        from django.core.management import call_command
        from .especialidades import ESPECIALIDADES
        from .management.commands.datos_ejemplo import ESPECIALIDADES_OTRA
        call_command('datos_ejemplo', stdout=StringIO())
        # Simulamos un perfil creado con la versión anterior del comando
        PerfilEspecialista.objects.filter(usuario__username='ejemplo_carlos').update(
            especialidad='Rehabilitación neurológica')
        call_command('datos_ejemplo', stdout=StringIO())
        especialidades = dict(PerfilEspecialista.objects.values_list(
            'usuario__username', 'especialidad'))
        self.assertEqual(especialidades['ejemplo_carlos'], 'Fisioterapia neurológica')
        self.assertEqual(especialidades['ejemplo_marta'], 'Fisioterapia cardiorrespiratoria')
        # Todas son de la lista, salvo las 2 escritas a mano con "Otra"
        for usuario, especialidad in especialidades.items():
            with self.subTest(usuario=usuario):
                self.assertIn(especialidad, ESPECIALIDADES + ESPECIALIDADES_OTRA)


# ===== Sesión expirada por inactividad (RNF-12) =====

def inactivo_desde(client, minutos):
    """Simula que la última actividad fue hace <minutos> minutos."""
    sesion = client.session
    sesion['ultima_actividad'] = time.time() - minutos * 60
    sesion.save()


# Las pruebas fijan 30 minutos, así no dependen del valor de settings.py
# (por ejemplo, si alguien lo baja a 1 para probar a mano).
@override_settings(SESION_INACTIVIDAD_MINUTOS=30)
class SesionInactivaTests(TestCase):
    """La sesión se cierra tras SESION_INACTIVIDAD_MINUTOS (30) sin actividad."""

    def setUp(self):
        self.paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.url = reverse('mi_cuenta')

    def inactivo_desde(self, minutos):
        inactivo_desde(self.client, minutos)

    def test_el_tiempo_sale_de_settings(self):
        self.client.force_login(self.paciente)
        with self.settings(SESION_INACTIVIDAD_MINUTOS=5):
            self.inactivo_desde(4)
            self.assertEqual(self.client.get(self.url).status_code, 200)
            self.inactivo_desde(6)
            self.assertRedirects(self.client.get(self.url),
                                 f"{reverse('sesion_expirada')}?next=%2Fmi-cuenta%2F",
                                 fetch_redirect_response=False)

    def test_29_minutos_sigue_con_sesion(self):
        self.client.force_login(self.paciente)
        self.inactivo_desde(29)
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.wsgi_request.user, self.paciente)

    def test_31_minutos_cierra_sesion_y_manda_a_sesion_expirada(self):
        self.client.force_login(self.paciente)
        self.inactivo_desde(31)
        respuesta = self.client.get(self.url)
        self.assertRedirects(respuesta, f"{reverse('sesion_expirada')}?next=%2Fmi-cuenta%2F",
                             fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)
        # Ya sin sesión, Mi cuenta pide entrar
        respuesta = self.client.get(self.url)
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next={self.url}")

    def test_expirada_conserva_la_busqueda_en_next(self):
        self.client.force_login(self.paciente)
        self.inactivo_desde(31)
        respuesta = self.client.get(reverse('buscar_especialistas'), {'q': 'luis', 'ciudad': 'Puebla'})
        destino = respuesta['Location']
        self.assertTrue(destino.startswith(reverse('sesion_expirada')))
        # Al seguir la redirección, el botón lleva a Entrar con la misma búsqueda
        respuesta = self.client.get(destino)
        self.assertContains(
            respuesta,
            'href="/entrar/?next=%2Fespecialistas%2F%3Fq%3Dluis%26ciudad%3DPuebla"')

    def test_cada_peticion_renueva_el_tiempo(self):
        self.client.force_login(self.paciente)
        self.inactivo_desde(29)
        antes = self.client.session['ultima_actividad']
        self.assertEqual(self.client.get(self.url).status_code, 200)
        despues = self.client.session['ultima_actividad']
        self.assertGreater(despues, antes + 28 * 60)
        # Pasan otros 29 minutos desde la renovación: sigue dentro (58 en total)
        sesion = self.client.session
        sesion['ultima_actividad'] = despues - 29 * 60
        sesion.save()
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_al_iniciar_sesion_se_guarda_la_hora(self):
        self.client.post(reverse('entrar'), {'username': 'ana', 'password': CONTRASENA})
        self.assertIn('ultima_actividad', self.client.session)

    def test_visitante_sin_sesion_no_se_ve_afectado(self):
        perfil = crear_especialista('luis', 'Luis', 'Pérez')
        # Aunque tuviera una hora vieja guardada, sin sesión no pasa nada
        self.inactivo_desde(500)
        publicas = [reverse('inicio'), reverse('buscar_especialistas'),
                    reverse('perfil_especialista', args=[perfil.pk]),
                    reverse('terminos'), reverse('privacidad'), reverse('ayuda')]
        for ruta in publicas:
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(ruta)
                self.assertEqual(respuesta.status_code, 200)
                self.assertNotContains(respuesta, 'Tu sesión se cerró por inactividad')

    def test_formulario_post_expirado_no_conserva_next(self):
        self.client.force_login(self.paciente)
        self.inactivo_desde(31)
        respuesta = self.client.post(self.url, {'email': 'otro@example.com'})
        self.assertRedirects(respuesta, reverse('sesion_expirada'), fetch_redirect_response=False)
        self.paciente.refresh_from_db()
        self.assertEqual(self.paciente.email, 'ana@example.com')  # no se guardó nada


@override_settings(SESION_INACTIVIDAD_MINUTOS=30)
class PaginaSesionExpiradaTests(TestCase):
    url = reverse('sesion_expirada')

    def test_contenido(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'errores/base_error.html')
        self.assertContains(respuesta, 'Tu sesión se cerró por inactividad')
        self.assertContains(
            respuesta, 'Por tu seguridad, cerramos tu sesión después de 30 minutos sin '
                       'actividad. Vuelve a iniciar sesión para continuar.')
        self.assertContains(respuesta, '<svg class="error-icono"')
        self.assertContains(respuesta, 'Iniciar sesión')
        self.assertNotContains(respuesta, '{#')
        self.assertNotContains(respuesta, 'Recuérdame')

    def boton(self, siguiente):
        respuesta = self.client.get(self.url, {'next': siguiente})
        return re.search(r'class="boton boton-principal" href="([^"]*)"',
                         respuesta.content.decode()).group(1)

    def test_boton_conserva_next(self):
        self.assertEqual(self.boton('/mi-cuenta/'), '/entrar/?next=%2Fmi-cuenta%2F')

    def test_boton_rechaza_rutas_externas(self):
        for malo in ('https://malo.example.com/', '//malo.example.com/', '/\\malo.example.com',
                     'javascript:alert(1)', 'mi-cuenta/', ''):
            with self.subTest(next=malo):
                self.assertEqual(self.boton(malo), reverse('entrar'))

    def test_entrar_regresa_a_la_pagina(self):
        Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        respuesta = self.client.post(f"{reverse('entrar')}?next=%2Fmi-cuenta%2F",
                                     {'username': 'ana', 'password': CONTRASENA,
                                      'next': '/mi-cuenta/'})
        self.assertRedirects(respuesta, reverse('mi_cuenta'), fetch_redirect_response=False)


class EscribirRequiereSesionTests(TestCase):
    """Chat y Agendar cita (ruta solicitar_cita) sin sesión llevan a Entrar con next."""

    def test_chat_y_cita_sin_sesion_llevan_a_entrar_con_next(self):
        perfil = crear_especialista('luis', 'Luis', 'Pérez')
        for ruta in ('chat', 'solicitar_cita'):
            with self.subTest(ruta=ruta):
                url = reverse(ruta)
                respuesta = self.client.get(url, {'perfil': perfil.pk})
                self.assertRedirects(
                    respuesta, f"{reverse('entrar')}?next={url}%3Fperfil%3D{perfil.pk}",
                    fetch_redirect_response=False)


class CerrarSesionEnMiCuentaTests(TestCase):

    def setUp(self):
        self.paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(self.paciente)

    def test_boton_en_formulario_post_entre_cambiar_y_eliminar(self):
        html = self.client.get(reverse('mi_cuenta')).content.decode()
        seguridad = html[html.index('Seguridad</h2>'):]
        formulario = re.search(
            r'<form method="post" action="/salir/">\s*<input type="hidden" '
            r'name="csrfmiddlewaretoken"[^>]*>\s*<button type="submit" '
            r'class="boton boton-principal">Cerrar sesión</button>\s*</form>', seguridad)
        self.assertIsNotNone(formulario)
        cambiar = seguridad.index('Cambiar contraseña')
        eliminar = seguridad.index('Eliminar mi cuenta')
        self.assertLess(cambiar, formulario.start())
        self.assertLess(formulario.end(), eliminar)
        # No hay enlace GET para cerrar sesión
        self.assertNotIn('href="/salir/"', html)

    def test_al_pulsarlo_cierra_sesion_y_llega_al_inicio(self):
        respuesta = self.client.post(reverse('salir'))
        self.assertRedirects(respuesta, reverse('inicio'))
        self.assertNotIn('_auth_user_id', self.client.session)


# ===== Aviso y cierre sin recargar: /sesion/estado/, /sesion/renovar/, js/sesion.js =====

@override_settings(SESION_INACTIVIDAD_MINUTOS=30)
class SesionEstadoTests(TestCase):
    url = reverse('sesion_estado')

    def setUp(self):
        self.paciente = Usuario.objects.create_user(
            'ana', 'ana@example.com', CONTRASENA, first_name='Ana', last_name='López')

    def test_con_sesion_regresa_activa_y_segundos(self):
        self.client.force_login(self.paciente)
        inactivo_desde(self.client, 10)
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()
        self.assertEqual(set(datos), {'activa', 'segundos_restantes'})
        self.assertIs(datos['activa'], True)
        self.assertAlmostEqual(datos['segundos_restantes'], 20 * 60, delta=5)

    def test_no_incluye_datos_del_usuario(self):
        self.client.force_login(self.paciente)
        texto = self.client.get(self.url).content.decode()
        for dato in ('ana', 'Ana', 'López', 'example.com', 'usuario', 'email'):
            self.assertNotIn(dato, texto)

    def test_no_renueva_la_hora(self):
        self.client.force_login(self.paciente)
        inactivo_desde(self.client, 10)
        antes = self.client.session['ultima_actividad']
        self.client.get(self.url)
        self.client.get(self.url)
        self.assertEqual(self.client.session['ultima_actividad'], antes)

    def test_si_vencio_cierra_la_sesion_y_regresa_activa_false(self):
        self.client.force_login(self.paciente)
        inactivo_desde(self.client, 31)
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)  # JSON, no redirección
        self.assertEqual(respuesta.json(), {'activa': False, 'segundos_restantes': 0})
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_sin_sesion_regresa_activa_false(self):
        self.assertEqual(self.client.get(self.url).json(),
                         {'activa': False, 'segundos_restantes': 0})

    def test_no_se_guarda_en_cache(self):
        self.assertIn('no-store', self.client.get(self.url)['Cache-Control'])

    def test_solo_get(self):
        self.client.force_login(self.paciente)
        self.assertEqual(self.client.post(self.url).status_code, 405)


@override_settings(SESION_INACTIVIDAD_MINUTOS=30)
class SesionRenovarTests(TestCase):
    url = reverse('sesion_renovar')

    def setUp(self):
        self.paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        # Este cliente SÍ revisa el token CSRF (el normal de pruebas se lo salta)
        self.client = Client(enforce_csrf_checks=True)

    def token(self):
        """Visita una página con formulario para obtener la cookie y el token CSRF
        (Entrar sin sesión; el inicio con sesión, por el botón Salir)."""
        self.client.get(reverse('entrar'))
        self.client.get(reverse('inicio'))
        return self.client.cookies['csrftoken'].value

    def test_con_sesion_y_csrf_renueva(self):
        self.client.force_login(self.paciente)
        token = self.token()
        inactivo_desde(self.client, 20)
        antes = self.client.session['ultima_actividad']
        respuesta = self.client.post(self.url, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json(), {'activa': True, 'segundos_restantes': 30 * 60})
        self.assertGreater(self.client.session['ultima_actividad'], antes + 19 * 60)

    def test_sin_csrf_se_rechaza_y_no_renueva(self):
        self.client.force_login(self.paciente)
        inactivo_desde(self.client, 20)
        antes = self.client.session['ultima_actividad']
        self.assertEqual(self.client.post(self.url).status_code, 403)
        self.assertEqual(self.client.session['ultima_actividad'], antes)

    def test_sin_sesion_se_rechaza(self):
        token = self.token()
        respuesta = self.client.post(self.url, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(respuesta.status_code, 401)
        self.assertEqual(respuesta.json(), {'activa': False, 'segundos_restantes': 0})

    def test_si_ya_vencio_no_la_revive(self):
        self.client.force_login(self.paciente)
        token = self.token()
        inactivo_desde(self.client, 31)
        respuesta = self.client.post(self.url, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(respuesta.status_code, 401)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_get_no_permitido(self):
        self.client.force_login(self.paciente)
        self.assertEqual(self.client.get(self.url).status_code, 405)


@override_settings(SESION_INACTIVIDAD_MINUTOS=30)
class ScriptSesionEnBaseTests(TestCase):

    def test_sin_sesion_no_se_carga(self):
        for ruta in (reverse('inicio'), reverse('entrar'), reverse('sesion_expirada')):
            with self.subTest(ruta=ruta):
                self.assertNotContains(self.client.get(ruta), 'js/sesion.js')

    def test_con_sesion_se_carga_con_datos(self):
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(paciente)
        for ruta in (reverse('inicio'), reverse('mi_cuenta')):
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(ruta)
                self.assertContains(respuesta, 'js/sesion.js')
                self.assertContains(respuesta, 'data-minutos="30"')
                self.assertContains(respuesta, f'data-url-estado="{reverse("sesion_estado")}"')
                self.assertContains(respuesta, f'data-url-renovar="{reverse("sesion_renovar")}"')
                self.assertContains(respuesta, f'data-url-expirada="{reverse("sesion_expirada")}"')
                self.assertContains(respuesta, 'data-csrf="')
                self.assertNotContains(respuesta, '{#')

    def test_con_sesion_todas_las_paginas_lo_cargan_una_vez(self):
        """Páginas con otra plantilla base (acceso, error, Próximamente, admin)
        también cargan el aviso, una sola vez y con los mismos atributos."""
        admin = Usuario.objects.create_user('jefa', 'jefa@example.com', CONTRASENA,
                                            is_staff=True, is_superuser=True)
        self.client.force_login(admin)
        paginas = {
            'cambiar contraseña': reverse('cambiar_contrasena'),
            'eliminar cuenta': reverse('eliminar_cuenta'),
            'Próximamente (chat)': reverse('chat'),
            'ayuda': reverse('ayuda'),
            'términos': reverse('terminos'),
            '403': '/prueba/403/',
            '404': '/no-existe-esta-pagina/',
            'admin': reverse('admin:index'),
            'admin (lista de usuarios)': reverse('admin:usuarios_usuario_changelist'),
        }
        with self.settings(ROOT_URLCONF=__name__, DEBUG=False):
            for nombre, ruta in paginas.items():
                with self.subTest(pagina=nombre):
                    html = self.client.get(ruta).content.decode()
                    self.assertEqual(html.count('js/sesion.js'), 1)
                    self.assertEqual(html.count('css/sesion.css'), 1)
                    self.assertIn('data-minutos="30"', html)
                    self.assertIn(f'data-url-estado="{reverse("sesion_estado")}"', html)
                    self.assertIn(f'data-url-renovar="{reverse("sesion_renovar")}"', html)
                    self.assertIn(f'data-url-expirada="{reverse("sesion_expirada")}"', html)
                    self.assertRegex(html, r'data-csrf="[^"]+"')

    def test_sin_sesion_el_login_del_admin_no_lo_carga(self):
        respuesta = self.client.get(reverse('admin:login'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'js/sesion.js')

    def test_el_js_no_tiene_tiempos_ni_rutas_fijas_ni_localstorage(self):
        from django.conf import settings
        js = (settings.BASE_DIR / 'static' / 'js' / 'sesion.js').read_text(encoding='utf-8')
        for prohibido in ('/sesion/', '/sesion-expirada/', 'localStorage', 'sessionStorage',
                          'innerHTML'):
            with self.subTest(prohibido=prohibido):
                self.assertNotIn(prohibido, js)


# ===== Municipio: formato de la ubicación, filtros en cascada, formularios =====

class FormatoUbicacionTests(TestCase):
    """'Municipio, Ciudad, Estado' sin repetir y sin comas sueltas."""

    def test_formatos(self):
        casos = [
            (('Zapopan', 'Guadalajara', 'Jalisco'), 'Zapopan, Guadalajara, Jalisco'),
            (('León', 'León', 'Guanajuato'), 'León, Guanajuato'),          # municipio = ciudad
            (('Coyoacán', 'Ciudad de México', 'Ciudad de México'),
             'Coyoacán, Ciudad de México'),                                   # ciudad = estado
            (('Puebla', 'Puebla', 'Puebla'), 'Puebla'),
            (('LEON', 'León', 'Guanajuato'), 'LEON, Guanajuato'),           # sin acentos/mayúsculas
            (('', 'Guadalajara', 'Jalisco'), 'Guadalajara, Jalisco'),       # sin municipio
            (('Zapopan', '', 'Jalisco'), 'Zapopan, Jalisco'),
            (('Zapopan', 'Guadalajara', ''), 'Zapopan, Guadalajara'),
            (('   ', ' Mérida ', None), 'Mérida'),                          # espacios y None
            (('', '', ''), ''),
        ]
        for partes, esperado in casos:
            with self.subTest(partes=partes):
                resultado = formatear_ubicacion(*partes)
                self.assertEqual(resultado, esperado)
                self.assertFalse(resultado.startswith(',') or resultado.endswith(','))
                self.assertNotIn(', ,', resultado)

    def test_propiedad_del_modelo(self):
        perfil = PerfilEspecialista(municipio='Zapopan', ciudad='Guadalajara', estado='Jalisco',
                                    direccion='Av. 1')
        self.assertEqual(perfil.ubicacion, 'Zapopan, Guadalajara, Jalisco')
        self.assertIn('Av.%201%2C%20Zapopan%2C%20Guadalajara%2C%20Jalisco', perfil.enlace_maps)
        # Perfil anterior a la migración: municipio vacío
        viejo = PerfilEspecialista(municipio='', ciudad='Guadalajara', estado='Jalisco')
        self.assertEqual(viejo.ubicacion, 'Guadalajara, Jalisco')

    def test_perfil_y_tarjeta_usan_el_mismo_formato(self):
        perfil = crear_especialista('luis', 'Luis', 'Pérez', municipio='Zapopan')
        leon = crear_especialista('leo', 'Leo', 'Ríos', ciudad='León', municipio='León',
                                  estado='Guanajuato')
        tarjetas = self.client.get(reverse('buscar_especialistas')).content.decode()
        self.assertIn('<p class="tarjeta-especialista-lugar">Zapopan, Guadalajara, Jalisco</p>',
                      tarjetas)
        self.assertIn('<p class="tarjeta-especialista-lugar">León, Guanajuato</p>', tarjetas)
        for p, texto in ((perfil, 'Zapopan, Guadalajara, Jalisco'), (leon, 'León, Guanajuato')):
            with self.subTest(perfil=texto):
                html = self.client.get(reverse('perfil_especialista', args=[p.pk])).content.decode()
                self.assertIn(f'<dd>{texto}</dd>', html)
        self.assertNotIn('León, León', tarjetas)


class FiltrosEnCascadaTests(TestCase):
    """Estado -> Ciudad -> Municipio, solo con lugares de perfiles verificados."""

    url = reverse('buscar_especialistas')

    def setUp(self):
        crear_especialista('zap', 'Zoe', 'Zapopana', municipio='Zapopan')
        crear_especialista('gdl', 'Gil', 'Tapatío', municipio='Guadalajara')
        crear_especialista('pv', 'Pía', 'Vallarta', ciudad='Puerto Vallarta',
                           municipio='Puerto Vallarta')
        crear_especialista('spgg', 'Sam', 'Regio', ciudad='Monterrey',
                           municipio='San Pedro Garza García', estado='Nuevo León')
        crear_especialista('pend', 'Pedro', 'Pendiente', municipio='San Pedro Tlaquepaque',
                           verificacion=PerfilEspecialista.Verificacion.PENDIENTE)

    def buscar(self, **filtros):
        return self.client.get(self.url, filtros)

    def nombres(self, respuesta):
        return [p.usuario.get_full_name() for p in respuesta.context['pagina'].object_list]

    def test_sin_filtros_muestra_todas_las_opciones_publicas(self):
        r = self.buscar()
        self.assertEqual(r.context['estados'], ['Jalisco', 'Nuevo León'])
        self.assertEqual(r.context['ciudades'], ['Guadalajara', 'Monterrey', 'Puerto Vallarta'])
        self.assertEqual(r.context['municipios'], ['Guadalajara', 'Puerto Vallarta',
                                                   'San Pedro Garza García', 'Zapopan'])
        self.assertContains(r, '<label for="id_estado">Estado</label>')
        self.assertContains(r, '<label for="id_municipio">Municipio</label>')
        # El pendiente no aporta opciones
        self.assertNotContains(r, 'Tlaquepaque')

    def test_orden_de_los_selectores(self):
        html = self.buscar().content.decode()
        self.assertLess(html.index('id="id_estado"'), html.index('id="id_ciudad"'))
        self.assertLess(html.index('id="id_ciudad"'), html.index('id="id_municipio"'))

    def test_estado_limita_ciudades(self):
        r = self.buscar(estado='Jalisco')
        self.assertEqual(r.context['ciudades'], ['Guadalajara', 'Puerto Vallarta'])
        self.assertEqual(sorted(self.nombres(r)), ['Gil Tapatío', 'Pía Vallarta', 'Zoe Zapopana'])
        self.assertContains(r, 'Especialistas en Jalisco')
        self.assertContains(r, '<option value="Jalisco" selected>')

    def test_ciudad_limita_municipios(self):
        r = self.buscar(estado='Jalisco', ciudad='Guadalajara')
        self.assertEqual(r.context['municipios'], ['Guadalajara', 'Zapopan'])  # sin el pendiente
        self.assertEqual(sorted(self.nombres(r)), ['Gil Tapatío', 'Zoe Zapopana'])

    def test_ciudad_sin_estado_tambien_limita_municipios(self):
        r = self.buscar(ciudad='Monterrey')
        self.assertEqual(r.context['municipios'], ['San Pedro Garza García'])

    def test_los_tres_filtros(self):
        r = self.buscar(estado='Jalisco', ciudad='Guadalajara', municipio='Zapopan')
        self.assertEqual(self.nombres(r), ['Zoe Zapopana'])
        self.assertContains(r, 'Especialistas en Zapopan, Guadalajara, Jalisco')
        self.assertContains(r, '<option value="Zapopan" selected>')

    def test_municipio_inventado_se_ignora(self):
        for municipio in ('Narnia', '<script>', 'x' * 5000, 'San Pedro Tlaquepaque'):
            with self.subTest(municipio=municipio[:20]):
                r = self.buscar(estado='Jalisco', ciudad='Guadalajara', municipio=municipio)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.context['municipio'], '')
                self.assertEqual(sorted(self.nombres(r)), ['Gil Tapatío', 'Zoe Zapopana'])
                self.assertContains(r, 'Especialistas en Guadalajara, Jalisco')

    def test_valores_de_otra_rama_se_ignoran(self):
        # Ciudad que no es de ese estado
        r = self.buscar(estado='Nuevo León', ciudad='Guadalajara')
        self.assertEqual(r.context['ciudad'], '')
        self.assertEqual(self.nombres(r), ['Sam Regio'])
        # Municipio que no es de esa ciudad
        r = self.buscar(ciudad='Monterrey', municipio='Zapopan')
        self.assertEqual(r.context['municipio'], '')
        self.assertEqual(self.nombres(r), ['Sam Regio'])
        # Estado inventado
        r = self.buscar(estado='Narnia')
        self.assertEqual(r.context['estado'], '')
        self.assertEqual(len(self.nombres(r)), 4)

    def test_sin_acentos_ni_mayusculas(self):
        r = self.buscar(estado='nuevo leon', municipio='SAN PEDRO GARZA GARCIA')
        self.assertEqual(r.context['estado'], 'Nuevo León')
        self.assertEqual(r.context['municipio'], 'San Pedro Garza García')
        self.assertEqual(self.nombres(r), ['Sam Regio'])

    def test_paginacion_y_regresar_conservan_los_filtros(self):
        for i in range(11):
            crear_especialista(f'zap{i}', f'Zapo{i:02}', 'Extra', municipio='Zapopan')
        filtros = {'estado': 'Jalisco', 'ciudad': 'Guadalajara', 'municipio': 'Zapopan'}
        r = self.buscar(**filtros)
        self.assertContains(r, 'href="?estado=Jalisco&amp;ciudad=Guadalajara'
                               '&amp;municipio=Zapopan&amp;pagina=2"')
        r = self.buscar(**filtros, pagina='2')
        self.assertEqual(r.context['municipio'], 'Zapopan')
        self.assertContains(r, '?desde=busqueda&amp;estado=Jalisco&amp;ciudad=Guadalajara'
                               '&amp;municipio=Zapopan&amp;pagina=2"')

    def test_datos_para_la_cascada_en_la_pagina(self):
        r = self.buscar()
        self.assertContains(r, '<script id="datos-ubicaciones" type="application/json">')
        self.assertContains(r, 'js/ubicacion.js')
        datos = r.context['ubicaciones']
        self.assertIn(['Jalisco', 'Guadalajara', 'Zapopan'], datos)
        self.assertNotIn('San Pedro Tlaquepaque', str(datos))  # nada del pendiente
        # Solo lugares: ni usuarios, ni correos, ni teléfonos
        html = r.content.decode()
        for privado in ('@correo-privado.example', '55 9876 5432', '"zap"', '"pend"'):
            self.assertNotIn(privado, html)


class MunicipioEnFormulariosTests(TestCase):

    def test_registro_en_orden_y_obligatorio(self):
        url = reverse('registro_especialista')
        html = self.client.get(url).content.decode()
        self.assertLess(html.index('id="id_estado"'), html.index('id="id_ciudad"'))
        self.assertLess(html.index('id="id_ciudad"'), html.index('id="id_municipio"'))
        self.assertIn('<label for="id_municipio">Municipio</label>', html)
        respuesta = self.client.post(url, datos_especialista(municipio=''))
        self.assertIn('municipio', respuesta.context['form'].errors)
        self.assertFalse(PerfilEspecialista.objects.exists())

    def test_registro_guarda_municipio(self):
        self.client.post(reverse('registro_especialista'),
                         datos_especialista(municipio='  Zapopan '))
        self.assertEqual(PerfilEspecialista.objects.get().municipio, 'Zapopan')

    def test_mi_perfil_en_orden_y_guarda(self):
        perfil = crear_especialista('luis', 'Luis', 'Pérez')  # perfil viejo: municipio vacío
        self.assertEqual(perfil.municipio, '')
        self.client.force_login(perfil.usuario)
        url = reverse('mi_perfil')
        html = self.client.get(url).content.decode()
        self.assertLess(html.index('id="id_estado"'), html.index('id="id_ciudad"'))
        self.assertLess(html.index('id="id_ciudad"'), html.index('id="id_municipio"'))
        self.assertLess(html.index('id="id_municipio"'), html.index('id="id_direccion"'))
        datos = {'especialidad': 'Fisioterapia geriátrica', 'estado': 'Jalisco',
                 'ciudad': 'Guadalajara', 'direccion': 'Calle 1'}
        # Obligatorio también en Mi perfil y verificación
        respuesta = self.client.post(url, {**datos, 'municipio': ''})
        self.assertIn('municipio', respuesta.context['perfil_form'].errors)
        # Con municipio se guarda
        respuesta = self.client.post(url, {**datos, 'municipio': 'Zapopan'})
        self.assertRedirects(respuesta, url)
        perfil.refresh_from_db()
        self.assertEqual(perfil.municipio, 'Zapopan')

    def test_paciente_no_tiene_municipio(self):
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(paciente)
        self.assertNotContains(self.client.get(reverse('mi_cuenta')), 'id_municipio')
        self.assertNotContains(self.client.get(reverse('registro_paciente')), 'id_municipio')


@override_settings(DEBUG=True)
class DatosEjemploMunicipiosTests(TestCase):

    ALCALDIAS_CDMX = {'Álvaro Obregón', 'Azcapotzalco', 'Benito Juárez', 'Coyoacán',
                      'Cuajimalpa de Morelos', 'Cuauhtémoc', 'Gustavo A. Madero', 'Iztacalco',
                      'Iztapalapa', 'La Magdalena Contreras', 'Miguel Hidalgo', 'Milpa Alta',
                      'Tláhuac', 'Tlalpan', 'Venustiano Carranza', 'Xochimilco'}
    METRO_GDL = {'Guadalajara', 'Zapopan', 'San Pedro Tlaquepaque', 'Tonalá',
                 'Tlajomulco de Zúñiga', 'El Salto'}
    METRO_MTY = {'Monterrey', 'San Pedro Garza García', 'San Nicolás de los Garza',
                 'Guadalupe', 'Apodaca', 'Santa Catarina', 'General Escobedo'}

    def setUp(self):
        from io import StringIO
        from django.core.management import call_command
        call_command('datos_ejemplo', stdout=StringIO())

    def test_todos_tienen_municipio_que_corresponde(self):
        for perfil in PerfilEspecialista.objects.all():
            with self.subTest(perfil=perfil.pk):
                self.assertTrue(perfil.municipio)
                if perfil.ciudad == 'Ciudad de México':
                    self.assertIn(perfil.municipio, self.ALCALDIAS_CDMX)
                elif perfil.ciudad == 'Guadalajara':
                    self.assertIn(perfil.municipio, self.METRO_GDL)
                elif perfil.ciudad == 'Monterrey':
                    self.assertIn(perfil.municipio, self.METRO_MTY)
        originales = dict(PerfilEspecialista.objects.filter(
            usuario__username__in=['ejemplo_laura', 'ejemplo_carlos', 'ejemplo_sofia'],
        ).values_list('usuario__username', 'municipio'))
        self.assertEqual(originales, {'ejemplo_laura': 'Benito Juárez',
                                      'ejemplo_carlos': 'Coyoacán',
                                      'ejemplo_sofia': 'Guadalajara'})

    def test_varias_ciudades_con_mas_de_un_municipio_verificado(self):
        por_ciudad = {}
        for ciudad, municipio in PerfilEspecialista.objects.filter(
                estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO,
        ).values_list('ciudad', 'municipio'):
            por_ciudad.setdefault(ciudad, set()).add(municipio)
        varias = [c for c, municipios in por_ciudad.items() if len(municipios) > 1]
        self.assertGreaterEqual(len(varias), 3)
        for ciudad in ('Ciudad de México', 'Guadalajara', 'Monterrey'):
            self.assertIn(ciudad, varias)

    def test_la_cascada_funciona_con_los_datos_de_ejemplo(self):
        r = self.client.get(reverse('buscar_especialistas'),
                            {'estado': 'Jalisco', 'ciudad': 'Guadalajara'})
        self.assertGreaterEqual(len(r.context['municipios']), 2)
        self.assertEqual(r.context['ciudades'], ['Guadalajara'])
        r = self.client.get(reverse('buscar_especialistas'),
                            {'ciudad': 'Ciudad de México', 'municipio': 'Coyoacán'})
        nombres = [p.usuario.get_full_name() for p in r.context['pagina'].object_list]
        self.assertIn('Carlos Hernández Soto', nombres)
        self.assertContains(r, 'Especialistas en Coyoacán, Ciudad de México')


# ===== Interfaz del especialista (Fase 3, sección 3) =====

class PantallaDeInicioDelEspecialistaTests(TestCase):
    """El especialista llega a "Mi perfil y verificación"; paciente y visitante, al buscador."""

    url_perfil = reverse('mi_perfil')

    def setUp(self):
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')
        self.doctor = self.perfil.usuario
        self.paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)

    def entrar(self, usuario, siguiente=None):
        datos = {'username': usuario, 'password': CONTRASENA}
        url = reverse('entrar')
        if siguiente is not None:
            datos['next'] = siguiente
        return self.client.post(url, datos)

    def test_ruta(self):
        self.assertEqual(self.url_perfil, '/mi-perfil/')

    def test_especialista_llega_a_su_pantalla_al_entrar(self):
        respuesta = self.entrar('luis')
        self.assertRedirects(respuesta, self.url_perfil)

    def test_especialista_que_abre_el_inicio_va_a_su_pantalla(self):
        self.client.force_login(self.doctor)
        self.assertRedirects(self.client.get(reverse('inicio')), self.url_perfil)
        # También con filtros en la dirección
        self.assertRedirects(self.client.get(reverse('inicio'), {'q': 'luis'}), self.url_perfil)

    def test_especialista_ya_con_sesion_que_abre_entrar_va_a_su_pantalla(self):
        self.client.force_login(self.doctor)
        self.assertRedirects(self.client.get(reverse('entrar')), self.url_perfil)

    def test_paciente_llega_al_buscador(self):
        self.assertRedirects(self.entrar('ana'), reverse('inicio'))
        respuesta = self.client.get(reverse('inicio'))
        self.assertTemplateUsed(respuesta, 'usuarios/buscar_especialistas.html')

    def test_visitante_ve_el_buscador(self):
        respuesta = self.client.get(reverse('inicio'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'usuarios/buscar_especialistas.html')

    def test_next_se_respeta(self):
        siguiente = reverse('mi_cuenta')
        self.assertRedirects(self.entrar('luis', siguiente), siguiente)

    def test_next_con_parametros_se_respeta(self):
        siguiente = f"{reverse('chat')}?perfil={self.perfil.pk}"
        self.assertRedirects(self.entrar('luis', siguiente), siguiente,
                             fetch_redirect_response=False)

    def test_next_de_otro_sitio_se_ignora(self):
        for malo in ('https://malo.example.com/', '//malo.example.com/'):
            with self.subTest(next=malo):
                self.client.logout()
                self.assertRedirects(self.entrar('luis', malo), self.url_perfil)

    def test_sin_sesion_pide_entrar_y_luego_regresa(self):
        respuesta = self.client.get(self.url_perfil)
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next={self.url_perfil}")
        self.assertRedirects(self.entrar('luis', self.url_perfil), self.url_perfil)

    def test_registro_de_especialista_llega_a_su_pantalla(self):
        self.client.logout()
        respuesta = self.client.post(reverse('registro_especialista'), datos_especialista())
        self.assertRedirects(respuesta, self.url_perfil)


class SoloEspecialistaTests(TestCase):
    """Las pantallas del especialista dan 403 a cualquier otro rol."""

    RUTAS = ('mi_perfil', 'mi_agenda', 'mis_promociones')

    def test_otros_roles_reciben_403(self):
        for rol in (Usuario.Rol.PACIENTE, Usuario.Rol.SOPORTE, Usuario.Rol.ADMIN):
            usuario = Usuario.objects.create_user(
                f'u_{rol}', f'{rol}@example.com', CONTRASENA, rol=rol)
            self.client.force_login(usuario)
            for ruta in self.RUTAS:
                with self.subTest(rol=rol, ruta=ruta):
                    respuesta = self.client.get(reverse(ruta))
                    self.assertEqual(respuesta.status_code, 403)
                    self.assertTemplateUsed(respuesta, '403.html')
                    self.assertContains(respuesta, 'No tienes permiso para ver esta página',
                                        status_code=403)
                    # Tampoco puede guardar nada por POST
                    self.assertEqual(self.client.post(reverse(ruta), {}).status_code, 403)

    def test_superusuario_paciente_tambien_recibe_403(self):
        """is_staff o is_superuser no cuentan: la pantalla es del ROL especialista."""
        admin = Usuario.objects.create_superuser('jefe', 'jefe@example.com', CONTRASENA)
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse('mi_perfil')).status_code, 403)

    def test_visitante_va_a_entrar_con_next(self):
        for ruta in self.RUTAS:
            with self.subTest(ruta=ruta):
                url = reverse(ruta)
                self.assertRedirects(self.client.get(url), f"{reverse('entrar')}?next={url}")

    def test_especialista_sin_perfil_recibe_404(self):
        doctor = Usuario.objects.create_user(
            'sinperfil', 'sp@example.com', CONTRASENA, rol=Usuario.Rol.DOCTOR)
        self.client.force_login(doctor)
        self.assertEqual(self.client.get(reverse('mi_perfil')).status_code, 404)


class EstadoDeVerificacionTests(TestCase):
    """Aviso de arriba de "Mi perfil y verificación" según el estado."""

    url = reverse('mi_perfil')
    PENDIENTE = 'Tu perfil está en revisión. Todavía no apareces en el buscador.'
    VERIFICADO = 'Tu perfil es visible para los pacientes.'
    RECHAZADO = 'Tu perfil fue rechazado'

    def ver(self, estado, **datos):
        perfil = crear_especialista('luis', 'Luis', 'Pérez', verificacion=estado, **datos)
        self.client.force_login(perfil.usuario)
        return perfil, self.client.get(self.url)

    def test_pendiente(self):
        _, respuesta = self.ver(PerfilEspecialista.Verificacion.PENDIENTE)
        self.assertContains(respuesta, self.PENDIENTE)
        self.assertNotContains(respuesta, self.VERIFICADO)
        self.assertNotContains(respuesta, self.RECHAZADO)

    def test_verificado(self):
        perfil, respuesta = self.ver(PerfilEspecialista.Verificacion.VERIFICADO)
        self.assertContains(respuesta, self.VERIFICADO)
        self.assertNotContains(respuesta, self.PENDIENTE)
        self.assertNotContains(respuesta, self.RECHAZADO)
        self.assertContains(respuesta, 'Ver mi perfil público')
        self.assertContains(
            respuesta, f'href="{reverse("perfil_especialista", args=[perfil.pk])}"')

    def test_rechazado_muestra_que_corregir(self):
        _, respuesta = self.ver(PerfilEspecialista.Verificacion.RECHAZADO,
                                motivo_rechazo='La cédula no se lee bien.')
        self.assertContains(respuesta, self.RECHAZADO)
        self.assertContains(respuesta, 'Esto es lo que debes corregir:')
        self.assertContains(respuesta, 'La cédula no se lee bien.')
        self.assertNotContains(respuesta, self.PENDIENTE)
        self.assertNotContains(respuesta, self.VERIFICADO)

    def test_rechazado_sin_motivo_da_indicacion_general(self):
        _, respuesta = self.ver(PerfilEspecialista.Verificacion.RECHAZADO)
        self.assertContains(respuesta, 'Revisa que tus datos estén completos')

    def test_motivo_no_permite_html(self):
        _, respuesta = self.ver(PerfilEspecialista.Verificacion.RECHAZADO,
                                motivo_rechazo='<script>alert(1)</script>')
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        self.assertContains(respuesta, '&lt;script&gt;')

    def test_motivo_no_se_muestra_si_no_esta_rechazado(self):
        _, respuesta = self.ver(PerfilEspecialista.Verificacion.PENDIENTE,
                                motivo_rechazo='Motivo viejo')
        self.assertNotContains(respuesta, 'Motivo viejo')

    def test_pendiente_y_rechazado_no_enlazan_al_perfil_publico(self):
        for estado in (PerfilEspecialista.Verificacion.PENDIENTE,
                       PerfilEspecialista.Verificacion.RECHAZADO):
            with self.subTest(estado=estado):
                Usuario.objects.all().delete()
                perfil, respuesta = self.ver(estado)
                self.assertNotContains(
                    respuesta, f'href="{reverse("perfil_especialista", args=[perfil.pk])}"')

    def test_rechazado_que_corrige_vuelve_a_revision(self):
        perfil, _ = self.ver(PerfilEspecialista.Verificacion.RECHAZADO,
                             motivo_rechazo='Falta tu trayectoria.')
        respuesta = self.client.post(self.url, {
            'especialidad': perfil.especialidad, 'estado': 'Jalisco', 'ciudad': 'Guadalajara',
            'municipio': 'Zapopan', 'direccion': 'Calle 1', 'trayectoria': '10 años'},
            follow=True)
        perfil.refresh_from_db()
        self.assertEqual(perfil.estado_verificacion, PerfilEspecialista.Verificacion.PENDIENTE)
        self.assertContains(respuesta, 'tu perfil vuelve a revisión')
        self.assertContains(respuesta, self.PENDIENTE)

    def test_muestra_los_campos_del_perfil_y_documentos(self):
        _, respuesta = self.ver(PerfilEspecialista.Verificacion.PENDIENTE)
        for campo in ('fecha_nacimiento', 'especialidad', 'credenciales', 'trayectoria',
                      'precio_min', 'precio_max', 'estado', 'ciudad', 'municipio', 'direccion'):
            self.assertContains(respuesta, f'name="{campo}"')
        # El formulario nunca deja cambiar el estado ni el motivo
        self.assertNotContains(respuesta, 'name="estado_verificacion"')
        self.assertNotContains(respuesta, 'name="motivo_rechazo"')
        self.assertContains(respuesta, 'Documentos para la verificación')
        self.assertContains(respuesta, 'js/especialidad.js')


class SoloSuPropioPerfilTests(TestCase):
    """Cada especialista ve y cambia SOLO su perfil (no hay número en la dirección)."""

    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez', trayectoria='Trayectoria de Luis')
        self.marta = crear_especialista(
            'marta', 'Marta', 'Ruiz', especialidad='Fisioterapia deportiva',
            ciudad='Monterrey', estado='Nuevo León', trayectoria='Trayectoria de Marta',
            precio_min=777)

    def test_ve_solo_sus_datos(self):
        self.client.force_login(self.luis.usuario)
        respuesta = self.client.get(reverse('mi_perfil'))
        self.assertEqual(respuesta.context['perfil'], self.luis)
        self.assertContains(respuesta, 'Trayectoria de Luis')
        for ajeno in ('Marta', 'Ruiz', 'Trayectoria de Marta', 'Monterrey', 'value="777"',
                      reverse('perfil_especialista', args=[self.marta.pk])):
            self.assertNotContains(respuesta, ajeno)

    def test_guardar_no_toca_el_perfil_de_otro(self):
        self.client.force_login(self.luis.usuario)
        self.client.post(reverse('mi_perfil'), {
            'especialidad': 'Fisioterapia geriátrica', 'estado': 'Jalisco',
            'ciudad': 'Guadalajara', 'municipio': 'Zapopan', 'direccion': 'Calle 1',
            'usuario': self.marta.usuario.pk, 'pk': self.marta.pk, 'id': self.marta.pk})
        self.marta.refresh_from_db()
        self.luis.refresh_from_db()
        self.assertEqual(self.marta.municipio, '')
        self.assertEqual(self.marta.usuario.username, 'marta')
        self.assertEqual(self.luis.municipio, 'Zapopan')
        self.assertEqual(self.luis.usuario.username, 'luis')


class MenuPorRolTests(TestCase):
    """Cada rol tiene su propio menú superior (Fase 3, sección 3)."""

    OPCIONES = [
        ('mi_perfil', 'Mi perfil y verificación'),
        ('mi_agenda', 'Mi agenda'),
        ('citas_especialista', 'Citas'),
        ('mis_promociones', 'Mis promociones'),
        ('chat', 'Chat'),
        ('mi_cuenta', 'Mi cuenta'),
    ]

    def setUp(self):
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')
        self.otro = crear_especialista('marta', 'Marta', 'Ruiz', trayectoria='Secreto de Marta')

    def menu(self, html):
        """Devuelve solo el HTML del menú del especialista (o None si no está)."""
        encontrado = re.search(r'<nav class="barra-rol".*?</nav>', html, re.S)
        return encontrado.group(0) if encontrado else None

    def test_especialista_tiene_sus_5_opciones_en_orden(self):
        self.client.force_login(self.perfil.usuario)
        for ruta in ('mi_perfil', 'mi_cuenta', 'cambiar_contrasena'):
            with self.subTest(ruta=ruta):
                menu = self.menu(self.client.get(reverse(ruta)).content.decode())
                enlaces = re.findall(r'href="([^"]*)"[^>]*>([^<]*)</a>', menu)
                self.assertEqual(enlaces, [(reverse(r), texto) for r, texto in self.OPCIONES])

    def test_especialista_tiene_salir(self):
        self.client.force_login(self.perfil.usuario)
        html = self.client.get(reverse('mi_perfil')).content.decode()
        self.assertIn(f'action="{reverse("salir")}"', html)
        self.assertIn('>Salir</button>', html)

    def test_marca_la_opcion_actual(self):
        self.client.force_login(self.perfil.usuario)
        menu = self.menu(self.client.get(reverse('mi_cuenta')).content.decode())
        self.assertIn(f'href="{reverse("mi_cuenta")}" aria-current="page"', menu)
        self.assertEqual(menu.count('aria-current'), 1)

    def test_menu_no_muestra_datos_de_otros_especialistas(self):
        self.client.force_login(self.perfil.usuario)
        menu = self.menu(self.client.get(reverse('mi_perfil')).content.decode())
        for ajeno in ('Marta', 'Ruiz', 'marta', 'Secreto de Marta',
                      reverse('perfil_especialista', args=[self.otro.pk])):
            self.assertNotIn(ajeno, menu)
        # Ni siquiera datos propios: solo enlaces fijos
        self.assertNotIn('Luis', menu)

    def test_especialista_no_ve_el_buscador(self):
        self.client.force_login(self.perfil.usuario)
        html = self.client.get(reverse('mi_perfil')).content.decode()
        self.assertNotIn('name="q"', html)
        self.assertIn(f'class="barra-marca" href="{reverse("mi_perfil")}"', html)

    def test_visitante_no_tiene_menu_por_rol(self):
        html = self.client.get(reverse('inicio')).content.decode()
        self.assertIsNone(self.menu(html))
        self.assertIn('>Entrar</a>', html)
        self.assertIn('>Registrarme</a>', html)

    def test_paciente_no_tiene_el_menu_del_especialista(self):
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA,
                                               first_name='Ana')
        self.client.force_login(paciente)
        html = self.client.get(reverse('inicio')).content.decode()
        self.assertNotIn('Menú del especialista', html)
        self.assertNotIn('Mis promociones', html)
        self.assertNotIn('Mi agenda', html)
        self.assertIn(f'class="barra-marca" href="{reverse("inicio")}"', html)


class MenuDelPacienteTests(TestCase):
    """Menú superior del paciente (Fase 3): Buscar especialistas, Mis citas, Chat,
    Mi cuenta y Salir. Soporte, administrador y visitantes no cambian."""

    OPCIONES = [
        ('buscar_especialistas', 'Buscar especialistas'),
        ('mis_citas', 'Mis citas'),
        ('chat', 'Chat'),
        ('mi_cuenta', 'Mi cuenta'),
    ]

    def setUp(self):
        self.paciente = Usuario.objects.create_user(
            'ana', 'ana@correo-privado.example', CONTRASENA, first_name='Ana')

    def menu(self, html):
        encontrado = re.search(r'<nav class="barra-rol" aria-label="Menú del paciente">.*?</nav>',
                               html, re.S)
        return encontrado.group(0) if encontrado else None

    def test_tiene_sus_4_opciones_en_orden_y_salir(self):
        self.client.force_login(self.paciente)
        for ruta in ('inicio', 'buscar_especialistas', 'mis_citas', 'mi_cuenta'):
            with self.subTest(ruta=ruta):
                html = self.client.get(reverse(ruta)).content.decode()
                enlaces = re.findall(r'href="([^"]*)"[^>]*>([^<]*)</a>', self.menu(html))
                self.assertEqual(enlaces, [(reverse(r), texto) for r, texto in self.OPCIONES])
                self.assertIn(f'action="{reverse("salir")}"', html)
                self.assertIn('>Salir</button>', html)

    def test_marca_la_opcion_actual(self):
        self.client.force_login(self.paciente)
        casos = {'mis_citas': 'mis_citas', 'mi_cuenta': 'mi_cuenta',
                 'cambiar_contrasena': 'mi_cuenta', 'inicio': 'buscar_especialistas'}
        for ruta, marcada in casos.items():
            with self.subTest(ruta=ruta):
                menu = self.menu(self.client.get(reverse(ruta)).content.decode())
                self.assertIn(f'href="{reverse(marcada)}" aria-current="page"', menu)
                self.assertEqual(menu.count('aria-current'), 1)

    def test_el_menu_no_muestra_datos_personales(self):
        self.client.force_login(self.paciente)
        menu = self.menu(self.client.get(reverse('mis_citas')).content.decode())
        for dato in ('Ana', 'ana@correo-privado.example', '>ana<'):
            self.assertNotIn(dato, menu)

    def test_visitante_soporte_y_admin_no_tienen_menu_de_paciente(self):
        html = self.client.get(reverse('inicio')).content.decode()
        self.assertIsNone(self.menu(html))
        self.assertIn('>Entrar</a>', html)
        for rol in (Usuario.Rol.SOPORTE, Usuario.Rol.ADMIN):
            with self.subTest(rol=rol):
                usuario = Usuario.objects.create_user(
                    f'u_{rol}', f'{rol}@example.com', CONTRASENA, rol=rol, first_name='Beto')
                self.client.force_login(usuario)
                html = self.client.get(reverse('inicio')).content.decode()
                self.assertIsNone(self.menu(html))
                self.assertIn(f'class="barra-usuario" href="{reverse("mi_cuenta")}"', html)

    def test_la_barra_muestra_nombre_y_tipo_de_cuenta(self):
        casos = [(self.paciente, 'Paciente')]
        for rol, etiqueta in ((Usuario.Rol.SOPORTE, 'Soporte'), (Usuario.Rol.ADMIN, 'Administrador'),
                              (Usuario.Rol.DOCTOR, 'Especialista')):
            casos.append((Usuario.objects.create_user(
                f'e_{rol}', f'{rol}@example.com', CONTRASENA, rol=rol, first_name='Beto'), etiqueta))
        for usuario, etiqueta in casos:
            with self.subTest(etiqueta=etiqueta):
                self.client.force_login(usuario)
                html = self.client.get(reverse('mi_cuenta')).content.decode()
                self.assertIn(f'<span class="barra-etiqueta">{etiqueta}</span>', html)
                self.assertIn(usuario.first_name, html.split('barra-usuario')[1][:120])


class ProximamenteDelEspecialistaTests(TestCase):
    """Mis promociones y Chat: Próximamente, y Regresar va a Mi perfil."""

    def setUp(self):
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')
        self.client.force_login(self.perfil.usuario)

    def regresar(self, respuesta):
        return re.search(r'class="boton-regresar" href="([^"]*)"',
                         respuesta.content.decode()).group(1)

    def test_paginas_proximamente(self):
        for ruta, titulo in (('mis_promociones', 'Mis promociones'), ('chat', 'Chat')):
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(reverse(ruta))
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, 'Próximamente')
                self.assertContains(respuesta, f'<h1>{titulo}</h1>')
                self.assertEqual(self.regresar(respuesta), reverse('mi_perfil'))

    def test_regresar_no_acepta_direcciones_del_usuario(self):
        for valor in ('https://malo.example.com', '//malo.example.com', str(self.perfil.pk)):
            for ruta in ('mis_promociones', 'chat'):
                with self.subTest(ruta=ruta, valor=valor):
                    respuesta = self.client.get(
                        reverse(ruta), {'perfil': valor, 'next': valor, 'desde': valor})
                    self.assertEqual(self.regresar(respuesta), reverse('mi_perfil'))

    def test_rutas(self):
        self.assertEqual(reverse('mi_agenda'), '/mi-agenda/')
        self.assertEqual(reverse('mis_promociones'), '/mis-promociones/')


# ===== Documentos de verificación (RF-04 y RF-05) =====

class CarpetaTemporalMixin:
    """Cada clase de pruebas guarda los documentos en una carpeta temporal del
    sistema (no en el proyecto) y la borra al terminar."""

    @classmethod
    def setUpClass(cls):
        cls.carpeta = tempfile.mkdtemp(prefix='physio-pruebas-')
        cls._ajuste = override_settings(DOCUMENTOS_PRIVADOS_ROOT=cls.carpeta)
        cls._ajuste.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._ajuste.disable()
        shutil.rmtree(cls.carpeta, ignore_errors=True)

    def tearDown(self):
        # La base de datos se limpia sola después de cada prueba, la carpeta no:
        # la vaciamos para que los archivos de una prueba no cuenten en la siguiente.
        super().tearDown()
        shutil.rmtree(os.path.join(self.carpeta, 'verificacion'), ignore_errors=True)
        shutil.rmtree(os.path.join(self.carpeta, 'fotos'), ignore_errors=True)

    def archivos_guardados(self):
        """Todos los archivos que hay ahora en la carpeta temporal."""
        encontrados = []
        for raiz, _, archivos in os.walk(self.carpeta):
            encontrados += [os.path.join(raiz, nombre) for nombre in archivos]
        return encontrados

    def crear_solicitud(self, perfil, **datos):
        """Solicitud pendiente con dos imágenes reales guardadas en la carpeta temporal."""
        return SolicitudVerificacion.objects.create(
            especialista=perfil.usuario, numero_cedula=datos.pop('numero_cedula', '1234567'),
            ruta_titulo=imagen_en_memoria(nombre='titulo.jpg'),
            ruta_cedula=imagen_en_memoria('PNG', 'cedula.png'), **datos)


def imagen_en_memoria(formato='JPEG', nombre='foto.jpg', con_gps=False):
    """Una imagen pequeña de 20x20 creada en memoria (no toca el disco).

    con_gps=True le pone metadatos EXIF (marca del celular y ubicación GPS),
    para comprobar que al guardarla se quitan.
    """
    imagen = Image.new('RGB', (20, 20), (52, 81, 117))
    salida = io.BytesIO()
    opciones = {}
    if con_gps:
        exif = Image.Exif()
        exif[0x010F] = 'CelularDePrueba'      # Make: marca de la cámara
        gps = exif.get_ifd(0x8825)            # GPSInfo
        gps[1] = 'N'
        gps[2] = (19.0, 26.0, 0.0)            # latitud
        opciones['exif'] = exif
    imagen.save(salida, formato, **opciones)
    tipo = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'GIF': 'image/gif'}[formato]
    return SimpleUploadedFile(nombre, salida.getvalue(), content_type=tipo)


class EnviarDocumentosTests(CarpetaTemporalMixin, TestCase):
    """Formulario de la sección "Documentos" de Mi perfil y verificación."""

    def setUp(self):
        self.perfil = crear_especialista(
            'luis', 'Luis', 'Pérez', verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(self.perfil.usuario)
        self.url = reverse('enviar_documentos')

    def enviar(self, **cambios):
        datos = {
            'numero_cedula': '12345678',
            'ruta_titulo': imagen_en_memoria(nombre='titulo.jpg'),
            'ruta_cedula': imagen_en_memoria('PNG', 'cedula.png'),
        }
        datos.update(cambios)
        return self.client.post(self.url, datos)

    def test_rutas(self):
        self.assertEqual(self.url, '/mi-perfil/documentos/')
        self.assertEqual(reverse('ver_documento', args=[3, 'titulo']), '/documentos/3/titulo/')

    def test_pendiente_ve_el_formulario(self):
        respuesta = self.client.get(reverse('mi_perfil'))
        self.assertContains(respuesta, 'enctype="multipart/form-data"')
        self.assertContains(respuesta, 'name="numero_cedula"')
        self.assertContains(respuesta, 'accept="image/jpeg,image/png"')

    def test_envio_correcto(self):
        respuesta = self.enviar()
        self.assertRedirects(respuesta, reverse('mi_perfil'))
        solicitud = SolicitudVerificacion.objects.get()
        self.assertEqual(solicitud.especialista, self.perfil.usuario)
        self.assertEqual(solicitud.numero_cedula, '12345678')
        self.assertEqual(solicitud.estado, SolicitudVerificacion.Estado.PENDIENTE)
        self.assertIsNone(solicitud.admin)
        self.assertIsNone(solicitud.fecha_revision)
        # Los dos archivos están en la carpeta privada (temporal en las pruebas)
        self.assertEqual(len(self.archivos_guardados()), 2)

    def test_nombre_aleatorio_y_formato_real(self):
        self.enviar(ruta_titulo=imagen_en_memoria(nombre='mi titulo <script>.jpg'))
        solicitud = SolicitudVerificacion.objects.get()
        for archivo, extension in ((solicitud.ruta_titulo, '.jpg'), (solicitud.ruta_cedula, '.png')):
            nombre = os.path.basename(archivo.name)
            self.assertRegex(nombre, r'^[0-9a-f]{32}\.(jpg|png)$')
            self.assertTrue(nombre.endswith(extension))
            self.assertTrue(archivo.path.startswith(self.carpeta))

    def test_quita_metadatos_gps(self):
        original = imagen_en_memoria(con_gps=True)
        # La imagen de prueba SÍ trae marca y GPS...
        exif_original = Image.open(io.BytesIO(original.read())).getexif()
        self.assertEqual(exif_original[0x010F], 'CelularDePrueba')
        self.assertTrue(exif_original.get_ifd(0x8825))
        original.seek(0)
        self.enviar(ruta_titulo=original)
        # ...y la guardada ya no trae nada
        solicitud = SolicitudVerificacion.objects.get()
        with solicitud.ruta_titulo.open('rb') as guardada:
            imagen = Image.open(guardada)
            self.assertEqual(imagen.format, 'JPEG')
            self.assertEqual(len(imagen.getexif()), 0)
            self.assertFalse(imagen.getexif().get_ifd(0x8825))

    def comprobar_rechazado(self, respuesta, campo, texto):
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn(texto, ' '.join(respuesta.context['documentos_form'].errors[campo]))
        self.assertFalse(SolicitudVerificacion.objects.exists())
        self.assertEqual(self.archivos_guardados(), [])

    def test_archivo_que_no_es_imagen(self):
        falso = SimpleUploadedFile('virus.jpg', b'esto no es una imagen', content_type='image/jpeg')
        self.comprobar_rechazado(self.enviar(ruta_titulo=falso), 'ruta_titulo', 'no es una imagen')

    def test_pdf_con_nombre_de_imagen(self):
        falso = SimpleUploadedFile('cedula.png', b'%PDF-1.4\n%%EOF', content_type='image/png')
        self.comprobar_rechazado(self.enviar(ruta_cedula=falso), 'ruta_cedula', 'no es una imagen')

    def test_imagen_real_de_otro_formato(self):
        gif = imagen_en_memoria('GIF', 'titulo.jpg')  # GIF disfrazado de .jpg
        self.comprobar_rechazado(self.enviar(ruta_titulo=gif), 'ruta_titulo', 'Solo se aceptan')

    def test_archivo_de_mas_de_5_mb(self):
        grande = SimpleUploadedFile('titulo.jpg', b'0' * (5 * 1024 * 1024 + 1),
                                    content_type='image/jpeg')
        self.comprobar_rechazado(self.enviar(ruta_titulo=grande), 'ruta_titulo', 'más de 5 MB')

    def test_faltan_fotos(self):
        respuesta = self.client.post(self.url, {'numero_cedula': '1234567'})
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn('ruta_titulo', respuesta.context['documentos_form'].errors)
        self.assertIn('ruta_cedula', respuesta.context['documentos_form'].errors)
        self.assertFalse(SolicitudVerificacion.objects.exists())

    def test_numero_de_cedula_invalido(self):
        for numero in ('', '123456', '123456789', '12a4567', '1234 567', '１２３４５６７', '-123456'):
            with self.subTest(numero=numero):
                self.comprobar_rechazado(
                    self.enviar(numero_cedula=numero), 'numero_cedula', '')

    def test_numero_de_cedula_valido(self):
        for numero in ('1234567', '12345678'):
            with self.subTest(numero=numero):
                SolicitudVerificacion.objects.all().delete()
                self.assertRedirects(self.enviar(numero_cedula=numero), reverse('mi_perfil'))
                self.assertEqual(SolicitudVerificacion.objects.get().numero_cedula, numero)

    def test_no_puede_enviar_dos_solicitudes_pendientes(self):
        self.enviar()
        respuesta = self.enviar(numero_cedula='7654321')
        self.assertRedirects(respuesta, reverse('mi_perfil'))
        self.assertEqual(SolicitudVerificacion.objects.count(), 1)
        self.assertEqual(SolicitudVerificacion.objects.get().numero_cedula, '12345678')
        self.assertEqual(len(self.archivos_guardados()), 2)

    def test_en_revision_muestra_la_fecha_sin_formulario(self):
        solicitud = self.crear_solicitud(self.perfil)
        SolicitudVerificacion.objects.filter(pk=solicitud.pk).update(
            fecha_envio=timezone.make_aware(datetime(2026, 11, 5, 12, 0)))
        respuesta = self.client.get(reverse('mi_perfil'))
        self.assertContains(respuesta, 'Documentos enviados el 5 de noviembre de 2026, en revisión')
        self.assertNotContains(respuesta, 'name="numero_cedula"')

    def test_verificado_no_ve_el_formulario_ni_puede_enviar(self):
        self.perfil.estado_verificacion = PerfilEspecialista.Verificacion.VERIFICADO
        self.perfil.save()
        respuesta = self.client.get(reverse('mi_perfil'))
        self.assertNotContains(respuesta, 'name="numero_cedula"')
        self.assertNotContains(respuesta, reverse('enviar_documentos'))
        self.assertContains(respuesta, 'tu cuenta está verificada')
        # Aunque mande el formulario a mano, no se guarda nada
        self.enviar()
        self.assertFalse(SolicitudVerificacion.objects.exists())
        self.assertEqual(self.archivos_guardados(), [])

    def test_rechazado_puede_enviar_otra_y_vuelve_a_revision(self):
        anterior = self.crear_solicitud(self.perfil, estado=SolicitudVerificacion.Estado.RECHAZADA)
        self.perfil.estado_verificacion = PerfilEspecialista.Verificacion.RECHAZADO
        self.perfil.motivo_rechazo = 'La foto del título está borrosa.'
        self.perfil.save()
        self.assertContains(self.client.get(reverse('mi_perfil')), 'name="numero_cedula"')

        self.assertRedirects(self.enviar(), reverse('mi_perfil'))
        self.assertEqual(SolicitudVerificacion.objects.count(), 2)
        anterior.refresh_from_db()
        self.assertEqual(anterior.estado, SolicitudVerificacion.Estado.RECHAZADA)
        self.perfil.refresh_from_db()
        self.assertEqual(self.perfil.estado_verificacion, PerfilEspecialista.Verificacion.PENDIENTE)

    def test_no_puede_cambiar_estado_ni_dueno_desde_el_formulario(self):
        otro = crear_especialista('marta', 'Marta', 'Ruiz')
        self.enviar(estado='aprobada', especialista=otro.usuario.pk,
                    admin=otro.usuario.pk, fecha_revision='2026-01-01')
        solicitud = SolicitudVerificacion.objects.get()
        self.assertEqual(solicitud.especialista, self.perfil.usuario)
        self.assertEqual(solicitud.estado, SolicitudVerificacion.Estado.PENDIENTE)
        self.assertIsNone(solicitud.admin)
        self.assertIsNone(solicitud.fecha_revision)

    def test_otros_roles_y_visitantes(self):
        self.client.logout()
        respuesta = self.client.post(self.url, {})
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next={self.url}",
                             fetch_redirect_response=False)
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(paciente)
        self.assertEqual(self.enviar().status_code, 403)
        self.assertFalse(SolicitudVerificacion.objects.exists())


class VerDocumentoTests(CarpetaTemporalMixin, TestCase):
    """Las fotos solo las ven el especialista dueño y el administrador. Los demás: 404."""

    def setUp(self):
        self.perfil = crear_especialista(
            'luis', 'Luis', 'Pérez', verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.solicitud = self.crear_solicitud(self.perfil)
        self.url_titulo = reverse('ver_documento', args=[self.solicitud.pk, 'titulo'])
        self.url_cedula = reverse('ver_documento', args=[self.solicitud.pk, 'cedula'])

    def pedir(self, url):
        respuesta = self.client.get(url)
        if hasattr(respuesta, 'streaming_content'):
            # Leer todo el contenido hace que el cliente de pruebas cierre el archivo
            # (en Windows, un archivo abierto no se puede borrar)
            respuesta.contenido = b''.join(respuesta.streaming_content)
        return respuesta

    def test_el_dueno_ve_sus_fotos(self):
        self.client.force_login(self.perfil.usuario)
        titulo = self.pedir(self.url_titulo)
        self.assertEqual(titulo.status_code, 200)
        self.assertEqual(titulo['Content-Type'], 'image/jpeg')
        self.assertEqual(titulo['Content-Disposition'], 'inline')
        self.assertIn('no-store', titulo['Cache-Control'])
        self.assertEqual(titulo['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(Image.open(io.BytesIO(titulo.contenido)).format, 'JPEG')
        cedula = self.pedir(self.url_cedula)
        self.assertEqual(cedula['Content-Type'], 'image/png')

    def test_el_administrador_ve_las_fotos(self):
        admin = Usuario.objects.create_superuser('jefe', 'j@example.com', CONTRASENA)
        self.client.force_login(admin)
        self.assertEqual(self.pedir(self.url_titulo).status_code, 200)

    def test_staff_necesita_permiso_de_ver_solicitudes(self):
        staff = Usuario.objects.create_user('revisor', 'r@example.com', CONTRASENA, is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.pedir(self.url_titulo).status_code, 404)  # sin permiso
        staff.user_permissions.add(Permission.objects.get(codename='view_solicitudverificacion'))
        self.assertEqual(self.pedir(self.url_titulo).status_code, 200)

    def test_otro_especialista_recibe_404(self):
        otro = crear_especialista('marta', 'Marta', 'Ruiz')
        self.client.force_login(otro.usuario)
        for url in (self.url_titulo, self.url_cedula):
            self.assertEqual(self.pedir(url).status_code, 404)

    def test_paciente_recibe_404(self):
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(paciente)
        for url in (self.url_titulo, self.url_cedula):
            self.assertEqual(self.pedir(url).status_code, 404)

    def test_sin_sesion_va_a_entrar(self):
        respuesta = self.client.get(self.url_titulo)
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next={self.url_titulo}",
                             fetch_redirect_response=False)

    def test_tipo_o_solicitud_inexistente(self):
        self.client.force_login(self.perfil.usuario)
        self.assertEqual(self.pedir(f'/documentos/{self.solicitud.pk}/otro/').status_code, 404)
        self.assertEqual(
            self.pedir(reverse('ver_documento', args=[999999, 'titulo'])).status_code, 404)

    def test_no_hay_url_directa_a_la_carpeta(self):
        with self.assertRaises(NotImplementedError):
            almacen_documentos.url(self.solicitud.ruta_titulo.name)
        # La carpeta privada no está dentro de static/
        for carpeta in settings.STATICFILES_DIRS:
            self.assertFalse(str(settings.DOCUMENTOS_PRIVADOS_ROOT).startswith(str(carpeta)))
        # La ruta del archivo en disco tampoco funciona como dirección del sitio
        self.client.force_login(self.perfil.usuario)
        self.assertEqual(self.client.get('/' + self.solicitud.ruta_titulo.name).status_code, 404)

    def test_carpeta_privada_por_defecto_fuera_de_git(self):
        with open(settings.BASE_DIR / '.gitignore', encoding='utf-8') as archivo:
            self.assertIn('privado/', archivo.read().split())


class RevisarSolicitudesAdminTests(CarpetaTemporalMixin, TestCase):
    """Acciones Aprobar y Rechazar en el panel de administración (RF-05)."""

    def setUp(self):
        self.admin = Usuario.objects.create_superuser('jefe', 'j@example.com', CONTRASENA)
        self.client.force_login(self.admin)
        self.perfil = crear_especialista(
            'luis', 'Luis', 'Pérez', verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.solicitud = self.crear_solicitud(self.perfil, numero_cedula='7654321')
        self.lista = reverse('admin:usuarios_solicitudverificacion_changelist')

    def accion(self, accion, vista='', **extra):
        """Manda una acción de la lista. vista: '?estado=...' de la lista desde donde se hace."""
        datos = {'action': accion, ACTION_CHECKBOX_NAME: [self.solicitud.pk], **extra}
        return self.client.post(self.lista + vista, datos)

    def recargar(self):
        self.solicitud.refresh_from_db()
        self.perfil.refresh_from_db()

    def test_lista_con_filtro_cedula_e_imagenes_protegidas(self):
        respuesta = self.client.get(self.lista, {'estado': 'pendiente'})
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '7654321')
        for tipo in ('titulo', 'cedula'):
            url = reverse('ver_documento', args=[self.solicitud.pk, tipo])
            self.assertContains(respuesta, f'<img src="{url}"')
        self.assertContains(respuesta, 'Aprobar (perfil verificado)')
        self.assertContains(respuesta, 'Rechazar (pide el motivo)')
        # El filtro por estado funciona: en "aprobada" no aparece
        self.assertNotContains(self.client.get(self.lista, {'estado': 'aprobada'}),
                               '7654321')

    def test_aprobar(self):
        self.perfil.motivo_rechazo = 'Motivo viejo'
        self.perfil.save()
        respuesta = self.accion('aprobar')
        self.assertRedirects(respuesta, self.lista)
        self.recargar()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.APROBADA)
        self.assertEqual(self.perfil.estado_verificacion, PerfilEspecialista.Verificacion.VERIFICADO)
        self.assertEqual(self.perfil.motivo_rechazo, '')
        self.assertEqual(self.solicitud.admin, self.admin)
        self.assertIsNotNone(self.solicitud.fecha_revision)

    def test_rechazar_pide_el_motivo(self):
        # 1. Primero solo muestra la pantalla del motivo, sin cambiar nada
        respuesta = self.accion('rechazar')
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Motivo del rechazo')
        # 2. Sin motivo tampoco cambia nada
        respuesta = self.accion('rechazar', confirmar='1', motivo='  ')
        self.assertEqual(respuesta.status_code, 200)
        self.recargar()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.PENDIENTE)
        self.assertEqual(self.perfil.estado_verificacion, PerfilEspecialista.Verificacion.PENDIENTE)

        # 3. Con motivo: los dos quedan rechazados y se guarda el motivo
        respuesta = self.accion('rechazar', confirmar='1', motivo='La cédula no se lee.')
        self.assertRedirects(respuesta, self.lista)
        self.recargar()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.RECHAZADA)
        self.assertEqual(self.perfil.estado_verificacion, PerfilEspecialista.Verificacion.RECHAZADO)
        self.assertEqual(self.perfil.motivo_rechazo, 'La cédula no se lee.')
        self.assertEqual(self.solicitud.admin, self.admin)
        self.assertIsNotNone(self.solicitud.fecha_revision)

        # El especialista ve el motivo y puede volver a enviar documentos
        self.client.force_login(self.perfil.usuario)
        respuesta = self.client.get(reverse('mi_perfil'))
        self.assertContains(respuesta, 'La cédula no se lee.')
        self.assertContains(respuesta, 'name="numero_cedula"')

    def test_motivo_con_html_se_muestra_escapado(self):
        self.accion('rechazar', confirmar='1', motivo='<script>alert(1)</script>')
        self.client.force_login(self.perfil.usuario)
        respuesta = self.client.get(reverse('mi_perfil'))
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        self.assertContains(respuesta, '&lt;script&gt;')

    def test_una_solicitud_revisada_no_cambia_otra_vez(self):
        self.accion('aprobar')
        self.accion('rechazar', confirmar='1', motivo='Otro motivo')
        self.recargar()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.APROBADA)
        self.assertEqual(self.perfil.estado_verificacion, PerfilEspecialista.Verificacion.VERIFICADO)

    def test_no_se_pueden_agregar_solicitudes_desde_el_admin(self):
        respuesta = self.client.get(reverse('admin:usuarios_solicitudverificacion_add'))
        self.assertEqual(respuesta.status_code, 403)


class EliminarCuentaBorraDocumentosTests(CarpetaTemporalMixin, TestCase):
    """Al eliminar la cuenta del especialista se borran sus solicitudes y sus fotos."""

    def test_eliminar_cuenta_borra_solicitudes_y_archivos(self):
        perfil = crear_especialista(
            'luis', 'Luis', 'Pérez', verificacion=PerfilEspecialista.Verificacion.RECHAZADO)
        self.crear_solicitud(perfil, estado=SolicitudVerificacion.Estado.RECHAZADA)
        self.crear_solicitud(perfil)
        otro = crear_especialista('marta', 'Marta', 'Ruiz')
        ajena = self.crear_solicitud(otro)
        self.assertEqual(len(self.archivos_guardados()), 6)

        self.client.force_login(perfil.usuario)
        # Los archivos se borran cuando la base confirma el borrado (on_commit)
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(reverse('eliminar_cuenta'), {'password': CONTRASENA})
        self.assertRedirects(respuesta, reverse('inicio'))

        self.assertFalse(Usuario.objects.filter(username='luis').exists())
        self.assertEqual(list(SolicitudVerificacion.objects.all()), [ajena])
        # Solo quedan las dos fotos de la otra especialista
        restantes = sorted(os.path.basename(ruta) for ruta in self.archivos_guardados())
        esperadas = sorted(os.path.basename(a.name) for a in (ajena.ruta_titulo, ajena.ruta_cedula))
        self.assertEqual(restantes, esperadas)


# ===== Panel de solicitudes: vistas por estado, botones del detalle y volver a pendiente =====

class PanelSolicitudesBase(CarpetaTemporalMixin, TestCase):
    """Un administrador y una solicitud pendiente de Luis."""

    def setUp(self):
        self.admin = Usuario.objects.create_superuser('jefe', 'j@example.com', CONTRASENA)
        self.client.force_login(self.admin)
        self.perfil = crear_especialista(
            'luis', 'Luis', 'Pérez', verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.solicitud = self.crear_solicitud(self.perfil, numero_cedula='7654321')
        self.lista = reverse('admin:usuarios_solicitudverificacion_changelist')
        self.detalle = reverse('admin:usuarios_solicitudverificacion_change',
                               args=[self.solicitud.pk])

    def url(self, nombre):
        return reverse(f'admin:usuarios_solicitudverificacion_{nombre}', args=[self.solicitud.pk])

    def recargar(self):
        self.solicitud.refresh_from_db()
        self.perfil.refresh_from_db()

    def poner_estado(self, estado_solicitud, estado_perfil, motivo=''):
        SolicitudVerificacion.objects.filter(pk=self.solicitud.pk).update(
            estado=estado_solicitud, admin=self.admin, fecha_revision=timezone.now())
        PerfilEspecialista.objects.filter(pk=self.perfil.pk).update(
            estado_verificacion=estado_perfil, motivo_rechazo=motivo)
        self.recargar()

    def comprobar_sin_cambios(self, estado=SolicitudVerificacion.Estado.PENDIENTE,
                              perfil=PerfilEspecialista.Verificacion.PENDIENTE):
        self.recargar()
        self.assertEqual(self.solicitud.estado, estado)
        self.assertEqual(self.perfil.estado_verificacion, perfil)

    def staff(self, *permisos):
        """Un staff sin superusuario, solo con los permisos indicados (view/change)."""
        usuario = Usuario.objects.create_user('revisor', 'r@example.com', CONTRASENA,
                                              is_staff=True)
        for permiso in permisos:
            usuario.user_permissions.add(
                Permission.objects.get(codename=f'{permiso}_solicitudverificacion'))
        return usuario


class PanelListaPorEstadoTests(PanelSolicitudesBase):
    """La lista muestra por defecto las pendientes, con enlaces por estado y su número."""

    def setUp(self):
        super().setUp()
        self.marta = crear_especialista('marta', 'Marta', 'Ruiz')
        self.aprobada = self.crear_solicitud(
            self.marta, numero_cedula='1111111', estado=SolicitudVerificacion.Estado.APROBADA)
        self.otra_pendiente = self.crear_solicitud(
            crear_especialista('sofia', 'Sofía', 'Gómez'), numero_cedula='2222222')

    def test_por_defecto_solo_pendientes(self):
        respuesta = self.client.get(self.lista)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '7654321')
        self.assertContains(respuesta, '2222222')
        self.assertNotContains(respuesta, '1111111')

    def test_enlaces_con_conteo(self):
        html = self.client.get(self.lista).content.decode()
        self.assertIn('<a href="?estado=pendiente" aria-current="page">Pendientes (2)</a>', html)
        self.assertIn('<a href="?estado=aprobada">Aprobadas (1)</a>', html)
        self.assertIn('<a href="?estado=rechazada">Rechazadas (0)</a>', html)

    def test_cambiar_de_vista(self):
        respuesta = self.client.get(self.lista, {'estado': 'aprobada'})
        self.assertContains(respuesta, '1111111')
        self.assertNotContains(respuesta, '7654321')
        self.assertContains(
            respuesta, '<a href="?estado=aprobada" aria-current="page">Aprobadas (1)</a>', html=False)
        self.assertNotContains(self.client.get(self.lista, {'estado': 'rechazada'}), '7654321')

    def test_valor_raro_muestra_pendientes(self):
        respuesta = self.client.get(self.lista, {'estado': '<script>'})
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '7654321')
        self.assertNotContains(respuesta, '1111111')
        self.assertNotContains(respuesta, '<script>')

    def test_estado_con_icono_y_texto(self):
        rechazada = self.crear_solicitud(
            self.marta, numero_cedula='3333333', estado=SolicitudVerificacion.Estado.RECHAZADA)
        casos = (('pendiente', '●', 'Pendiente', '#0A1D36'),
                 ('aprobada', '✓', 'Aprobada', '#14532D'),
                 ('rechazada', '✗', 'Rechazada', '#7F1D1D'))
        for estado, icono, texto, color in casos:
            with self.subTest(estado=estado):
                html = self.client.get(self.lista, {'estado': estado}).content.decode()
                # Ícono decorativo (aria-hidden) + texto: no depende solo del color
                self.assertIn(f'<span aria-hidden="true">{icono}</span> {texto}</span>', html)
                self.assertIn(f'color:{color}', html)
        self.assertTrue(rechazada.pk)


class PanelDetalleBotonesTests(PanelSolicitudesBase):
    """Botones Aprobar / Rechazar / Volver a pendiente abajo de las fotos del detalle."""

    def test_pendiente_muestra_aprobar_y_rechazar(self):
        html = self.client.get(self.detalle).content.decode()
        # Abajo de las fotos
        foto = html.index(reverse('ver_documento', args=[self.solicitud.pk, 'cedula']))
        boton = html.index(f'action="{self.url("aprobar")}"')
        self.assertLess(foto, boton)
        self.assertIn(f'<form method="post" action="{self.url("aprobar")}">', html)
        self.assertIn('name="csrfmiddlewaretoken"', html[boton:])
        self.assertIn(f'href="{self.url("rechazar")}">Rechazar</a>', html)
        self.assertNotIn(self.url('volver_a_pendiente'), html)

    def test_revisada_solo_muestra_volver_a_pendiente(self):
        for estado, perfil in ((SolicitudVerificacion.Estado.APROBADA,
                                PerfilEspecialista.Verificacion.VERIFICADO),
                               (SolicitudVerificacion.Estado.RECHAZADA,
                                PerfilEspecialista.Verificacion.RECHAZADO)):
            with self.subTest(estado=estado):
                self.poner_estado(estado, perfil)
                html = self.client.get(self.detalle).content.decode()
                self.assertIn(f'href="{self.url("volver_a_pendiente")}">Volver a pendiente</a>',
                              html)
                self.assertNotIn(self.url('aprobar'), html)
                self.assertNotIn(self.url('rechazar'), html)

    def test_detalle_no_se_puede_editar(self):
        respuesta = self.client.get(self.detalle)
        self.assertNotContains(respuesta, 'name="_save"')
        self.assertNotContains(respuesta, 'name="_continue"')
        respuesta = self.client.post(self.detalle, {'estado': 'aprobada', 'numero_cedula': '9999999'})
        self.assertEqual(respuesta.status_code, 403)
        self.comprobar_sin_cambios()
        self.assertEqual(self.solicitud.numero_cedula, '7654321')

    def test_boton_aprobar(self):
        respuesta = self.client.post(self.url('aprobar'))
        self.assertRedirects(respuesta, self.detalle)
        self.recargar()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.APROBADA)
        self.assertEqual(self.perfil.estado_verificacion, PerfilEspecialista.Verificacion.VERIFICADO)
        self.assertEqual(self.solicitud.admin, self.admin)
        self.assertIsNotNone(self.solicitud.fecha_revision)

    def test_aprobar_solo_con_post(self):
        self.assertEqual(self.client.get(self.url('aprobar')).status_code, 405)
        self.comprobar_sin_cambios()

    def test_aprobar_exige_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)
        self.assertEqual(cliente.post(self.url('aprobar')).status_code, 403)
        self.comprobar_sin_cambios()

    def test_boton_rechazar_pide_el_motivo(self):
        respuesta = self.client.get(self.url('rechazar'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Motivo del rechazo')
        self.assertContains(respuesta, 'name="csrfmiddlewaretoken"')
        self.assertEqual(self.client.post(self.url('rechazar'), {'motivo': ' '}).status_code, 200)
        self.comprobar_sin_cambios()

        respuesta = self.client.post(self.url('rechazar'), {'motivo': 'La foto está borrosa.'})
        self.assertRedirects(respuesta, self.detalle)
        self.recargar()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.RECHAZADA)
        self.assertEqual(self.perfil.estado_verificacion, PerfilEspecialista.Verificacion.RECHAZADO)
        self.assertEqual(self.perfil.motivo_rechazo, 'La foto está borrosa.')
        self.assertEqual(self.solicitud.admin, self.admin)

    def test_botones_no_cambian_una_solicitud_revisada(self):
        self.poner_estado(SolicitudVerificacion.Estado.APROBADA,
                          PerfilEspecialista.Verificacion.VERIFICADO)
        self.client.post(self.url('aprobar'))
        self.assertRedirects(self.client.get(self.url('rechazar')), self.detalle)
        self.client.post(self.url('rechazar'), {'motivo': 'x'})
        self.comprobar_sin_cambios(SolicitudVerificacion.Estado.APROBADA,
                                   PerfilEspecialista.Verificacion.VERIFICADO)

    def test_volver_a_pendiente_no_aplica_a_pendientes(self):
        self.assertRedirects(self.client.get(self.url('volver_a_pendiente')), self.detalle)
        self.client.post(self.url('volver_a_pendiente'), {'motivo': 'x'})
        self.comprobar_sin_cambios()

    def test_staff_solo_con_permiso_de_ver(self):
        self.client.force_login(self.staff('view'))
        respuesta = self.client.get(self.detalle)
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, self.url('aprobar'))
        self.assertNotContains(respuesta, self.url('rechazar'))
        for nombre, metodo in (('aprobar', 'post'), ('rechazar', 'get'), ('rechazar', 'post')):
            with self.subTest(nombre=nombre, metodo=metodo):
                respuesta = getattr(self.client, metodo)(self.url(nombre), {'motivo': 'x'})
                self.assertEqual(respuesta.status_code, 403)
        # Tampoco con las acciones de la lista
        self.client.post(self.lista, {'action': 'aprobar',
                                      ACTION_CHECKBOX_NAME: [self.solicitud.pk]})
        self.comprobar_sin_cambios()

    def test_staff_con_permiso_de_cambiar(self):
        self.client.force_login(self.staff('view', 'change'))
        self.assertContains(self.client.get(self.detalle), self.url('aprobar'))
        self.assertRedirects(self.client.post(self.url('aprobar')), self.detalle)
        self.recargar()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.APROBADA)

    def test_especialista_o_visitante_no_pueden_usar_los_botones(self):
        for usuario in (self.perfil.usuario, None):
            with self.subTest(usuario=usuario):
                self.client.logout()
                if usuario:
                    self.client.force_login(usuario)
                respuesta = self.client.post(self.url('aprobar'))
                self.assertEqual(respuesta.status_code, 302)
                self.assertIn('login', respuesta['Location'])
                self.comprobar_sin_cambios()

    def test_solicitud_inexistente(self):
        url = reverse('admin:usuarios_solicitudverificacion_aprobar', args=[999999])
        self.assertEqual(self.client.post(url).status_code, 404)


class VolverAPendienteTests(PanelSolicitudesBase):
    """Volver a pendiente: motivo obligatorio, solicitud y perfil a pendiente, en el historial."""

    def setUp(self):
        super().setUp()
        self.poner_estado(SolicitudVerificacion.Estado.APROBADA,
                          PerfilEspecialista.Verificacion.VERIFICADO)

    def comprobar_vuelta_a_pendiente(self, motivo):
        self.recargar()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.PENDIENTE)
        self.assertIsNone(self.solicitud.admin)
        self.assertIsNone(self.solicitud.fecha_revision)
        self.assertEqual(self.perfil.estado_verificacion, PerfilEspecialista.Verificacion.PENDIENTE)
        self.assertEqual(self.perfil.motivo_rechazo, '')
        # Historial del admin: quién, cuándo y por qué
        registro = LogEntry.objects.filter(object_id=str(self.solicitud.pk)).latest('action_time')
        self.assertEqual(registro.user, self.admin)
        self.assertIsNotNone(registro.action_time)
        self.assertEqual(registro.get_change_message(),
                         f'Solicitud vuelta a pendiente. Motivo: {motivo}')

    def test_desde_la_lista(self):
        vista = '?estado=aprobada'
        datos = {'action': 'volver_a_pendiente', ACTION_CHECKBOX_NAME: [self.solicitud.pk]}
        # 1. Primero la pantalla del motivo, sin cambiar nada
        respuesta = self.client.post(self.lista + vista, datos)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Motivo para volver a pendiente')
        # 2. Motivo vacío: no cambia
        self.client.post(self.lista + vista, {**datos, 'confirmar': '1', 'motivo': ''})
        self.comprobar_sin_cambios(SolicitudVerificacion.Estado.APROBADA,
                                   PerfilEspecialista.Verificacion.VERIFICADO)
        # 3. Con motivo
        respuesta = self.client.post(self.lista + vista, {
            **datos, 'confirmar': '1', 'motivo': 'Se aprobó por error.'})
        self.assertRedirects(respuesta, self.lista + vista, fetch_redirect_response=False)
        self.comprobar_vuelta_a_pendiente('Se aprobó por error.')

    def test_desde_el_boton_del_detalle(self):
        respuesta = self.client.get(self.url('volver_a_pendiente'))
        self.assertContains(respuesta, 'Motivo para volver a pendiente')
        self.client.post(self.url('volver_a_pendiente'), {'motivo': ''})
        self.comprobar_sin_cambios(SolicitudVerificacion.Estado.APROBADA,
                                   PerfilEspecialista.Verificacion.VERIFICADO)
        respuesta = self.client.post(self.url('volver_a_pendiente'),
                                     {'motivo': 'La cédula no coincide con el nombre.'})
        self.assertRedirects(respuesta, self.detalle)
        self.comprobar_vuelta_a_pendiente('La cédula no coincide con el nombre.')

    def test_desde_rechazada_borra_el_motivo_de_rechazo(self):
        self.poner_estado(SolicitudVerificacion.Estado.RECHAZADA,
                          PerfilEspecialista.Verificacion.RECHAZADO, motivo='Foto borrosa')
        self.client.post(self.url('volver_a_pendiente'), {'motivo': 'Revisar de nuevo'})
        self.comprobar_vuelta_a_pendiente('Revisar de nuevo')

    def test_sale_del_buscador(self):
        url_publica = reverse('perfil_especialista', args=[self.perfil.pk])
        self.assertEqual(self.client.get(url_publica).status_code, 200)
        self.client.post(self.url('volver_a_pendiente'), {'motivo': 'Revisar'})
        self.assertEqual(self.client.get(url_publica).status_code, 404)
        self.assertNotContains(self.client.get(reverse('buscar_especialistas')), 'Pérez')

    def test_el_especialista_ve_sus_documentos_en_revision(self):
        self.client.post(self.url('volver_a_pendiente'), {'motivo': 'NotaInterna123'})
        self.client.force_login(self.perfil.usuario)
        respuesta = self.client.get(reverse('mi_perfil'))
        self.assertContains(respuesta, 'en revisión.')
        self.assertNotContains(respuesta, 'name="numero_cedula"')
        self.assertNotContains(respuesta, 'NotaInterna123')  # el motivo interno no se le muestra

    def test_no_aplica_a_pendientes_desde_la_lista(self):
        self.poner_estado(SolicitudVerificacion.Estado.PENDIENTE,
                          PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.post(self.lista, {'action': 'volver_a_pendiente', 'confirmar': '1',
                                      'motivo': 'x', ACTION_CHECKBOX_NAME: [self.solicitud.pk]})
        self.recargar()
        self.assertEqual(self.solicitud.admin, self.admin)  # no se tocó
        self.assertFalse(LogEntry.objects.filter(object_id=str(self.solicitud.pk)).exists())

    def test_no_deja_dos_pendientes_del_mismo_especialista(self):
        nueva = self.crear_solicitud(self.perfil, numero_cedula='1234567')
        self.client.post(self.url('volver_a_pendiente'), {'motivo': 'Revisar'})
        self.recargar()
        self.assertEqual(self.solicitud.estado, SolicitudVerificacion.Estado.APROBADA)
        self.assertEqual(SolicitudVerificacion.objects.filter(
            especialista=self.perfil.usuario, estado='pendiente').get(), nueva)


class NoBorrarSolicitudesDesdeElPanelTests(PanelSolicitudesBase):
    """Las solicitudes no se borran desde el panel: solo al eliminar la cuenta del especialista."""

    def test_no_hay_boton_ni_accion_de_eliminar(self):
        self.assertNotContains(self.client.get(self.lista), 'delete_selected')
        detalle = self.client.get(self.detalle)
        self.assertEqual(detalle.status_code, 200)
        self.assertNotContains(detalle, self.url('delete'))

    def test_no_se_puede_borrar_a_mano(self):
        # Ni la página de eliminar, ni enviándola, ni con la acción de la lista
        self.assertEqual(self.client.get(self.url('delete')).status_code, 403)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.post(self.url('delete'), {'post': 'yes'}).status_code,
                             403)
            self.client.post(self.lista, {'action': 'delete_selected', 'post': 'yes',
                                          ACTION_CHECKBOX_NAME: [self.solicitud.pk]})
        self.assertTrue(SolicitudVerificacion.objects.filter(pk=self.solicitud.pk).exists())
        self.assertEqual(len(self.archivos_guardados()), 2)

    def test_el_admin_si_puede_eliminar_la_cuenta_del_especialista(self):
        url = reverse('admin:usuarios_usuario_delete', args=[self.perfil.usuario.pk])
        self.assertContains(self.client.get(url), 'name="post"')  # sin aviso de permisos
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(url, {'post': 'yes'})
        self.assertRedirects(respuesta, reverse('admin:usuarios_usuario_changelist'))
        self.assertFalse(Usuario.objects.filter(pk=self.perfil.usuario.pk).exists())
        self.assertFalse(SolicitudVerificacion.objects.exists())
        self.assertEqual(self.archivos_guardados(), [])


# ===== Horario de atención y calendario (RF-14, CU-16) =====

MEXICO = ZoneInfo('America/Mexico_City')
# "Ahora" fijo para las pruebas: lunes 23 de noviembre de 2026, 10:30 en México
AHORA = datetime(2026, 11, 23, 10, 30, tzinfo=MEXICO)
LUNES, MARTES, MIERCOLES, JUEVES, SABADO = 0, 1, 2, 3, 5


def h(texto):
    """'09:00' -> time(9, 0), para escribir las pruebas más cortas."""
    return hora_del_dia.fromisoformat(texto)


def agregar_horario(perfil, dia, inicio, fin):
    return HorarioAtencion.objects.create(
        especialista=perfil.usuario, dia_semana=dia, hora_inicio=h(inicio), hora_fin=h(fin))


class HorarioAtencionModeloTests(TestCase):
    """Validaciones de los rangos: fin después del inicio y sin encimarse."""

    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        self.marta = crear_especialista('marta', 'Marta', 'Ruiz')

    def rango(self, perfil, dia, inicio, fin):
        return HorarioAtencion(especialista=perfil.usuario, dia_semana=dia,
                               hora_inicio=h(inicio), hora_fin=h(fin))

    def test_fin_igual_o_antes_del_inicio_no_es_valido(self):
        for inicio, fin in (('13:00', '09:00'), ('09:00', '09:00')):
            with self.subTest(inicio=inicio, fin=fin):
                with self.assertRaises(ValidationError) as error:
                    self.rango(self.luis, LUNES, inicio, fin).full_clean()
                self.assertIn('hora_fin', error.exception.message_dict)

    def test_menos_de_una_hora_no_es_valido(self):
        with self.assertRaises(ValidationError):
            self.rango(self.luis, LUNES, '09:00', '09:30').full_clean()
        self.rango(self.luis, LUNES, '09:00', '10:00').full_clean()  # una hora exacta sí

    def test_rangos_encimados_el_mismo_dia_no_son_validos(self):
        agregar_horario(self.luis, LUNES, '09:00', '13:00')
        for inicio, fin in (('12:00', '15:00'), ('08:00', '10:00'), ('10:00', '11:00'),
                            ('08:00', '14:00'), ('09:00', '13:00')):
            with self.subTest(inicio=inicio, fin=fin):
                with self.assertRaises(ValidationError) as error:
                    self.rango(self.luis, LUNES, inicio, fin).full_clean()
                self.assertIn('se encima', str(error.exception))

    def test_varios_rangos_el_mismo_dia_si_no_se_enciman(self):
        agregar_horario(self.luis, LUNES, '09:00', '13:00')
        self.rango(self.luis, LUNES, '16:00', '19:00').full_clean()
        self.rango(self.luis, LUNES, '13:00', '15:00').full_clean()  # empieza justo al terminar

    def test_otro_dia_u_otro_especialista_no_se_enciman(self):
        agregar_horario(self.luis, LUNES, '09:00', '13:00')
        self.rango(self.luis, MARTES, '09:00', '13:00').full_clean()
        self.rango(self.marta, LUNES, '09:00', '13:00').full_clean()

    def test_editar_un_rango_no_choca_consigo_mismo(self):
        rango = agregar_horario(self.luis, LUNES, '09:00', '13:00')
        rango.hora_fin = h('14:00')
        rango.full_clean()

    def test_solo_un_especialista_puede_tener_horario(self):
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        with self.assertRaises(ValidationError):
            HorarioAtencion(especialista=paciente, dia_semana=LUNES,
                            hora_inicio=h('09:00'), hora_fin=h('13:00')).full_clean()

    def test_la_base_de_datos_tambien_rechaza_fin_antes_del_inicio(self):
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            agregar_horario(self.luis, LUNES, '13:00', '09:00')


def tarjeta_de_dia(html, dia):
    """Solo el HTML de la tarjeta de un día de Mi agenda (0 = lunes)."""
    pedazos = html.split('<li class="agenda-dia" id="dia-')
    for pedazo in pedazos[1:]:
        if pedazo.startswith(f'{dia}"'):
            return pedazo
    raise AssertionError(f'No se encontró la tarjeta del día {dia}')


class MiAgendaTests(TestCase):
    """Mi agenda: una tarjeta por día para ver, agregar y eliminar rangos."""

    url = reverse('mi_agenda')
    DIA_LIBRE = 'Este día no recibes citas.'

    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        self.client.force_login(self.luis.usuario)

    def agregar(self, dia, inicio, fin, **extra):
        return self.client.post(reverse('agregar_horario', args=[dia]),
                                {'hora_inicio': inicio, 'hora_fin': fin, **extra})

    def ver(self, **parametros):
        return self.client.get(self.url, parametros).content.decode()

    def test_ya_no_es_proximamente_y_tiene_espacio_para_solicitudes(self):
        respuesta = self.client.get(self.url)
        self.assertTemplateUsed(respuesta, 'usuarios/mi_agenda.html')
        self.assertContains(respuesta, '<h1>Mi agenda</h1>')
        # Las solicitudes ya no están aquí: viven en la pestaña Citas
        self.assertNotContains(respuesta, 'Solicitudes')
        self.assertContains(
            respuesta, f'href="{reverse("citas_especialista")}">Ver mis citas</a>')
        self.assertNotContains(respuesta, 'Próximamente')
        # Enlace a su página pública de Agendar cita
        self.assertContains(
            respuesta, f'href="{reverse("agendar_cita", args=[self.luis.pk])}">Agendar cita</a>')

    def test_muestra_los_dias_de_lunes_a_domingo(self):
        dias = re.findall(r'<h3>([^<]+)</h3>', self.ver())
        self.assertEqual(dias, ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes',
                                'Sábado', 'Domingo'])

    def test_ya_no_hay_formulario_general_con_selector_de_dia(self):
        html = self.ver()
        self.assertNotIn('name="dia_semana"', html)
        self.assertNotIn('Agregar un rango', html)
        self.assertNotIn('name="hora_inicio"', html)  # ningún formulario abierto

    def test_dia_sin_horario_cerrado_dice_no_atiende(self):
        tarjeta = tarjeta_de_dia(self.ver(), MARTES)
        self.assertIn('No atiende', tarjeta)
        self.assertIn(f'href="{self.url}?dia={MARTES}#dia-{MARTES}"', tarjeta)  # tocar abre
        self.assertNotIn('Agregar horario', tarjeta)  # el botón está en la tarjeta abierta

    def test_dia_sin_horario_abierto_ofrece_agregar(self):
        tarjeta = tarjeta_de_dia(self.ver(dia=MARTES), MARTES)
        self.assertIn('No atiendes este día', tarjeta)
        self.assertIn(self.DIA_LIBRE, tarjeta)
        self.assertIn(f'href="{self.url}?agregar={MARTES}#dia-{MARTES}"', tarjeta)
        self.assertIn('Agregar horario', tarjeta)

    def test_dia_con_rangos_cerrado_muestra_el_resumen(self):
        agregar_horario(self.luis, LUNES, '09:00', '13:00')
        agregar_horario(self.luis, LUNES, '16:00', '19:00')
        tarjeta = tarjeta_de_dia(self.ver(), LUNES)
        self.assertIn('9:00 a 13:00 · 16:00 a 19:00', tarjeta)
        self.assertIn(f'href="{self.url}?dia={LUNES}#dia-{LUNES}"', tarjeta)
        self.assertNotIn('Eliminar', tarjeta)  # los botones están en la tarjeta abierta
        self.assertNotIn('No atiende', tarjeta)

    def test_dia_con_rangos_tiene_editar_eliminar_y_agregar_otro(self):
        rango = agregar_horario(self.luis, LUNES, '09:00', '13:00')
        tarjeta = tarjeta_de_dia(self.ver(dia=LUNES), LUNES)
        self.assertIn('9:00 a 13:00', tarjeta)
        self.assertIn(f'href="{self.url}?editar={rango.pk}#dia-{LUNES}"', tarjeta)
        self.assertIn(f'action="{reverse("eliminar_horario", args=[rango.pk])}"', tarjeta)
        self.assertIn('+ Agregar otro rango', tarjeta)
        self.assertIn(f'href="{self.url}?agregar={LUNES}#dia-{LUNES}"', tarjeta)
        self.assertNotIn('No atiendes este día', tarjeta)

    def test_agregar_abre_el_formulario_en_esa_tarjeta(self):
        html = self.ver(agregar=JUEVES)
        tarjeta = tarjeta_de_dia(html, JUEVES)
        self.assertIn(f'action="{reverse("agregar_horario", args=[JUEVES])}"', tarjeta)
        self.assertIn('name="hora_inicio"', tarjeta)
        self.assertIn('name="hora_fin"', tarjeta)
        self.assertIn('>Guardar</button>', tarjeta)
        self.assertIn(f'href="{self.url}#dia-{JUEVES}">Cancelar</a>', tarjeta)
        self.assertNotIn('name="dia_semana"', tarjeta)
        self.assertEqual(html.count('name="hora_inicio"'), 1)  # solo en esa tarjeta

    def test_parametros_invalidos_se_ignoran(self):
        for valor in ('7', '9', '-1', 'hola', '²', '0' * 20, ''):
            with self.subTest(valor=valor):
                self.assertNotIn('name="hora_inicio"', self.ver(agregar=valor))
                self.assertNotIn('name="hora_inicio"', self.ver(editar=valor))

    def test_agregar_rango(self):
        respuesta = self.agregar(LUNES, '09:00', '13:00')
        self.assertRedirects(respuesta, f'{self.url}#dia-{LUNES}', fetch_redirect_response=False)
        rango = HorarioAtencion.objects.get()
        self.assertEqual((rango.especialista, rango.dia_semana, rango.hora_inicio, rango.hora_fin),
                         (self.luis.usuario, LUNES, h('09:00'), h('13:00')))
        self.assertIn('9:00 a 13:00', tarjeta_de_dia(self.ver(), LUNES))

    def test_agregar_usa_el_dia_de_la_tarjeta_aunque_manden_otro(self):
        self.agregar(SABADO, '09:00', '13:00', dia_semana=LUNES)
        self.assertEqual(HorarioAtencion.objects.get().dia_semana, SABADO)

    def test_agregar_a_un_dia_que_no_existe_da_404(self):
        for dia in (7, 9, 99):
            with self.subTest(dia=dia):
                self.assertEqual(self.agregar(dia, '09:00', '13:00').status_code, 404)
        self.assertFalse(HorarioAtencion.objects.exists())

    def test_dos_rangos_el_mismo_dia(self):
        self.agregar(LUNES, '09:00', '13:00')
        self.agregar(LUNES, '16:00', '19:00')
        self.assertEqual(HorarioAtencion.objects.count(), 2)

    def test_rango_encimado_muestra_error_en_esa_tarjeta(self):
        self.agregar(LUNES, '09:00', '13:00')
        respuesta = self.agregar(LUNES, '12:00', '15:00')
        self.assertEqual(respuesta.status_code, 400)
        tarjeta = tarjeta_de_dia(respuesta.content.decode(), LUNES)
        # Horas sin cero al inicio, también en el error
        self.assertIn('Ese rango se encima con otro que ya tienes el lunes: 9:00 a 13:00.', tarjeta)
        self.assertIn(f'action="{reverse("agregar_horario", args=[LUNES])}"', tarjeta)
        self.assertNotIn('se encima', tarjeta_de_dia(respuesta.content.decode(), MARTES))
        self.assertEqual(HorarioAtencion.objects.count(), 1)

    def test_fin_antes_del_inicio_muestra_error(self):
        respuesta = self.agregar(LUNES, '13:00', '09:00')
        self.assertContains(respuesta, 'La hora de fin debe ser después', status_code=400)
        self.assertFalse(HorarioAtencion.objects.exists())

    def test_horas_fuera_de_la_lista_se_rechazan(self):
        for inicio, fin in (('09:30', '13:00'), ('09:00', '25:00'), ('<b>', '13:00')):
            with self.subTest(inicio=inicio, fin=fin):
                self.assertEqual(self.agregar(LUNES, inicio, fin).status_code, 400)
        self.assertFalse(HorarioAtencion.objects.exists())

    def test_horas_sin_cero_al_inicio_en_toda_la_pagina(self):
        rango = agregar_horario(self.luis, LUNES, '09:00', '13:00')
        for parametros in ({}, {'editar': rango.pk}, {'agregar': MARTES}):
            with self.subTest(parametros=parametros):
                html = self.ver(**parametros)
                # Texto visible: >09:00 o " 09:00" no aparecen (value="09:00" sí, es interno)
                self.assertNotRegex(html, r'[>\s]0\d:\d\d')
        respuesta = self.agregar(LUNES, '10:00', '11:00')
        self.assertNotRegex(respuesta.content.decode(), r'[>\s]0\d:\d\d')
        self.agregar(MARTES, '09:00', '13:00')
        self.assertContains(self.client.get(self.url),
                            'Agregaste el horario: Martes de 9:00 a 13:00.')

    def test_eliminar_rango(self):
        rango = agregar_horario(self.luis, LUNES, '09:00', '13:00')
        respuesta = self.client.post(reverse('eliminar_horario', args=[rango.pk]))
        self.assertRedirects(respuesta, f'{self.url}#dia-{LUNES}', fetch_redirect_response=False)
        self.assertFalse(HorarioAtencion.objects.exists())

    def test_eliminar_solo_por_post(self):
        rango = agregar_horario(self.luis, LUNES, '09:00', '13:00')
        respuesta = self.client.get(reverse('eliminar_horario', args=[rango.pk]))
        self.assertEqual(respuesta.status_code, 405)
        self.assertTrue(HorarioAtencion.objects.exists())

    def test_guardar_exige_token_csrf(self):
        rango = agregar_horario(self.luis, LUNES, '09:00', '13:00')
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.luis.usuario)
        datos = {'hora_inicio': '10:00', 'hora_fin': '12:00'}
        for url in (reverse('eliminar_horario', args=[rango.pk]),
                    reverse('editar_horario', args=[rango.pk]),
                    reverse('agregar_horario', args=[MARTES])):
            with self.subTest(url=url):
                self.assertEqual(cliente.post(url, datos).status_code, 403)
        rango.refresh_from_db()
        self.assertEqual((rango.hora_inicio, rango.hora_fin), (h('09:00'), h('13:00')))
        self.assertEqual(HorarioAtencion.objects.count(), 1)

    def test_formularios_usan_post_con_csrf(self):
        rango = agregar_horario(self.luis, LUNES, '09:00', '13:00')
        for parametros in ({}, {'editar': rango.pk}, {'agregar': MARTES}):
            with self.subTest(parametros=parametros):
                html = self.ver(**parametros)
                self.assertEqual(html.count('name="csrfmiddlewaretoken"'),
                                 html.count('<form method="post"'))
                self.assertNotIn('name="especialista"', html)
                self.assertNotIn('name="dia_semana"', html)

    def test_rutas_de_guardar_con_get_abren_el_formulario(self):
        rango = agregar_horario(self.luis, LUNES, '09:00', '13:00')
        self.assertRedirects(self.client.get(reverse('agregar_horario', args=[MARTES])),
                             f'{self.url}?agregar={MARTES}#dia-{MARTES}',
                             fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse('editar_horario', args=[rango.pk])),
                             f'{self.url}?editar={rango.pk}', fetch_redirect_response=False)


class EditarHorarioTests(TestCase):
    """Editar un rango: solo Desde y Hasta, mismas reglas, solo el dueño."""

    url = reverse('mi_agenda')

    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        self.manana = agregar_horario(self.luis, LUNES, '09:00', '13:00')
        self.tarde = agregar_horario(self.luis, LUNES, '16:00', '19:00')
        self.client.force_login(self.luis.usuario)

    def editar(self, rango, inicio, fin, **extra):
        return self.client.post(reverse('editar_horario', args=[rango.pk]),
                                {'hora_inicio': inicio, 'hora_fin': fin, **extra})

    def test_editar_abre_el_formulario_en_lugar_del_rango(self):
        html = self.client.get(self.url, {'editar': self.manana.pk}).content.decode()
        tarjeta = tarjeta_de_dia(html, LUNES)
        self.assertIn(f'action="{reverse("editar_horario", args=[self.manana.pk])}"', tarjeta)
        # Las listas ya marcan las horas actuales del rango
        self.assertIn('<option value="09:00" selected>9:00</option>', tarjeta)
        self.assertIn('<option value="13:00" selected>13:00</option>', tarjeta)
        self.assertIn('>Guardar</button>', tarjeta)
        self.assertIn('Cancelar</a>', tarjeta)
        self.assertIn('16:00 a 19:00', tarjeta)       # el otro rango sigue a la vista
        self.assertNotIn('9:00 a 13:00', tarjeta)     # este se cambió por el formulario
        self.assertNotIn('+ Agregar otro rango', tarjeta)
        self.assertEqual(html.count('name="hora_inicio"'), 1)

    def test_editar_un_rango_propio(self):
        respuesta = self.editar(self.manana, '08:00', '12:00')
        self.assertRedirects(respuesta, f'{self.url}#dia-{LUNES}', fetch_redirect_response=False)
        self.manana.refresh_from_db()
        self.assertEqual((self.manana.dia_semana, self.manana.hora_inicio, self.manana.hora_fin),
                         (LUNES, h('08:00'), h('12:00')))
        self.assertEqual(HorarioAtencion.objects.count(), 2)  # editó, no creó otro

    def test_editar_sin_encimarse_consigo_mismo(self):
        """9-13 -> 10-14 se cruza con el 9-13 de antes, pero ES el mismo rango: se permite."""
        self.assertEqual(self.editar(self.manana, '10:00', '14:00').status_code, 302)
        self.manana.refresh_from_db()
        self.assertEqual((self.manana.hora_inicio, self.manana.hora_fin), (h('10:00'), h('14:00')))

    def test_editar_encimandose_con_otro_rango_da_error_en_la_tarjeta(self):
        respuesta = self.editar(self.manana, '10:00', '17:00')
        self.assertEqual(respuesta.status_code, 400)
        tarjeta = tarjeta_de_dia(respuesta.content.decode(), LUNES)
        self.assertIn('Ese rango se encima con otro que ya tienes el lunes: 16:00 a 19:00.', tarjeta)
        self.assertIn(f'action="{reverse("editar_horario", args=[self.manana.pk])}"', tarjeta)
        self.manana.refresh_from_db()
        self.assertEqual((self.manana.hora_inicio, self.manana.hora_fin), (h('09:00'), h('13:00')))

    def test_editar_con_fin_antes_del_inicio_da_error(self):
        respuesta = self.editar(self.manana, '13:00', '09:00')
        self.assertContains(respuesta, 'La hora de fin debe ser después', status_code=400)

    def test_el_dia_y_el_dueno_no_cambian_aunque_los_manden(self):
        marta = crear_especialista('marta', 'Marta', 'Ruiz')
        self.editar(self.manana, '08:00', '12:00', dia_semana=SABADO,
                    especialista=marta.usuario.pk, especialista_id=marta.usuario.pk)
        self.manana.refresh_from_db()
        self.assertEqual(self.manana.dia_semana, LUNES)
        self.assertEqual(self.manana.especialista, self.luis.usuario)

    def test_editar_el_rango_de_otro_especialista_da_404(self):
        marta = crear_especialista('marta', 'Marta', 'Ruiz')
        rango_marta = agregar_horario(marta, MARTES, '15:00', '20:00')
        respuesta = self.editar(rango_marta, '08:00', '12:00')
        self.assertEqual(respuesta.status_code, 404)
        rango_marta.refresh_from_db()
        self.assertEqual((rango_marta.hora_inicio, rango_marta.hora_fin), (h('15:00'), h('20:00')))
        # Tampoco puede abrir el formulario de ese rango con ?editar=
        html = self.client.get(self.url, {'editar': rango_marta.pk}).content.decode()
        self.assertNotIn('name="hora_inicio"', html)
        self.assertNotIn('15:00', html)

    def test_editar_inexistente_da_404(self):
        respuesta = self.client.post(reverse('editar_horario', args=[self.tarde.pk + 99]),
                                     {'hora_inicio': '08:00', 'hora_fin': '12:00'})
        self.assertEqual(respuesta.status_code, 404)

    def test_no_verificado_no_puede_editar(self):
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        respuesta = self.editar(self.manana, '08:00', '12:00')
        self.assertRedirects(respuesta, self.url)
        self.manana.refresh_from_db()
        self.assertEqual(self.manana.hora_inicio, h('09:00'))

    def test_otros_roles_reciben_403_y_sin_sesion_va_a_entrar(self):
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(paciente)
        self.assertEqual(self.editar(self.manana, '08:00', '12:00').status_code, 403)
        self.client.logout()
        respuesta = self.editar(self.manana, '08:00', '12:00')
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(respuesta.url.startswith(reverse('entrar')))
        self.manana.refresh_from_db()
        self.assertEqual(self.manana.hora_inicio, h('09:00'))


class AgendaNoVerificadoTests(TestCase):
    """RF-14 depende de RF-05: sin verificación no se define horario."""

    url = reverse('mi_agenda')
    AVISO = 'Podrás definir tu horario de atención cuando se verifique tu cuenta.'

    def test_pendiente_y_rechazado_ven_aviso_sin_formulario(self):
        for estado in (PerfilEspecialista.Verificacion.PENDIENTE,
                       PerfilEspecialista.Verificacion.RECHAZADO):
            with self.subTest(estado=estado):
                Usuario.objects.all().delete()
                perfil = crear_especialista('luis', 'Luis', 'Pérez', verificacion=estado)
                self.client.force_login(perfil.usuario)
                # Ni con ?agregar= se abre un formulario
                respuesta = self.client.get(self.url, {'agregar': LUNES})
                self.assertContains(respuesta, self.AVISO)
                for texto in ('name="hora_inicio"', 'Agregar horario', 'Día libre',
                              'class="agenda-dia"'):
                    self.assertNotContains(respuesta, texto)
                # Aunque no esté verificado, puede ir a sus citas
                self.assertContains(respuesta, 'Ver mis citas')

    def test_no_puede_agregar_aunque_mande_el_formulario(self):
        perfil = crear_especialista('luis', 'Luis', 'Pérez',
                                    verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(perfil.usuario)
        respuesta = self.client.post(reverse('agregar_horario', args=[LUNES]),
                                     {'hora_inicio': '09:00', 'hora_fin': '13:00'})
        self.assertRedirects(respuesta, self.url)
        self.assertFalse(HorarioAtencion.objects.exists())

    def test_no_puede_eliminar(self):
        perfil = crear_especialista('luis', 'Luis', 'Pérez')
        rango = agregar_horario(perfil, LUNES, '09:00', '13:00')
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(perfil.usuario)
        self.client.post(reverse('eliminar_horario', args=[rango.pk]))
        self.assertTrue(HorarioAtencion.objects.exists())

    def test_su_calendario_no_es_publico(self):
        perfil = crear_especialista('luis', 'Luis', 'Pérez')
        agregar_horario(perfil, LUNES, '09:00', '13:00')
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        for ruta in ('perfil_especialista', 'agendar_cita'):
            with self.subTest(ruta=ruta):
                url = reverse(ruta, args=[perfil.pk])
                self.assertEqual(self.client.get(url).status_code, 404)


class AgendaDeOtroTests(TestCase):
    """Nadie ve ni cambia el horario de otro especialista."""

    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        self.marta = crear_especialista('marta', 'Marta', 'Ruiz')
        self.rango_marta = agregar_horario(self.marta, MARTES, '15:00', '20:00')
        self.client.force_login(self.luis.usuario)

    def test_no_ve_el_horario_de_otro(self):
        respuesta = self.client.get(reverse('mi_agenda'))
        self.assertNotContains(respuesta, '15:00 a 20:00')
        self.assertNotContains(respuesta, reverse('eliminar_horario', args=[self.rango_marta.pk]))

    def test_eliminar_el_de_otro_da_404(self):
        respuesta = self.client.post(reverse('eliminar_horario', args=[self.rango_marta.pk]))
        self.assertEqual(respuesta.status_code, 404)
        self.assertTrue(HorarioAtencion.objects.filter(pk=self.rango_marta.pk).exists())

    def test_eliminar_inexistente_da_404(self):
        respuesta = self.client.post(reverse('eliminar_horario', args=[self.rango_marta.pk + 99]))
        self.assertEqual(respuesta.status_code, 404)

    def test_agregar_siempre_es_para_el_usuario_de_la_sesion(self):
        self.client.post(reverse('agregar_horario', args=[LUNES]), {
            'hora_inicio': '09:00', 'hora_fin': '13:00',
            'especialista': self.marta.usuario.pk, 'especialista_id': self.marta.usuario.pk})
        nuevo = HorarioAtencion.objects.exclude(pk=self.rango_marta.pk).get()
        self.assertEqual(nuevo.especialista, self.luis.usuario)
        self.assertEqual(HorarioAtencion.objects.filter(especialista=self.marta.usuario).count(), 1)

    def test_otros_roles_no_pueden_eliminar_editar_ni_agregar(self):
        datos = {'hora_inicio': '08:00', 'hora_fin': '12:00'}
        for rol in (Usuario.Rol.PACIENTE, Usuario.Rol.ADMIN):
            otro = Usuario.objects.create_user(f'u_{rol}', f'{rol}@example.com',
                                               CONTRASENA, rol=rol)
            self.client.force_login(otro)
            for url in (reverse('eliminar_horario', args=[self.rango_marta.pk]),
                        reverse('editar_horario', args=[self.rango_marta.pk]),
                        reverse('agregar_horario', args=[LUNES])):
                with self.subTest(rol=rol, url=url):
                    self.assertEqual(self.client.post(url, datos).status_code, 403)
        self.rango_marta.refresh_from_db()
        self.assertEqual(self.rango_marta.hora_inicio, h('15:00'))
        self.assertEqual(HorarioAtencion.objects.count(), 1)

    def test_sin_sesion_eliminar_pide_entrar(self):
        self.client.logout()
        respuesta = self.client.post(reverse('eliminar_horario', args=[self.rango_marta.pk]))
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next={reverse('mi_agenda')}",
                             fetch_redirect_response=False)
        self.assertTrue(HorarioAtencion.objects.filter(pk=self.rango_marta.pk).exists())


class HorasDelRangoTests(TestCase):
    """Cada rango se parte en citas de una hora."""

    def test_bloques_de_una_hora(self):
        self.assertEqual(horas_del_rango(h('09:00'), h('13:00')),
                         [h('09:00'), h('10:00'), h('11:00'), h('12:00')])

    def test_el_pedazo_final_de_menos_de_una_hora_no_cuenta(self):
        self.assertEqual(horas_del_rango(h('09:30'), h('12:00')), [h('09:30'), h('10:30')])

    def test_hasta_la_medianoche(self):
        self.assertEqual(horas_del_rango(h('22:00'), h('23:59')), [h('22:00')])


@mock.patch('usuarios.agenda.ahora_local', return_value=AHORA)
class CalendarioTests(TestCase):
    """Horas libres de los próximos 28 días, en México (lunes 23 de nov. 2026, 10:30)."""

    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        agregar_horario(self.luis, LUNES, '09:00', '13:00')
        agregar_horario(self.luis, LUNES, '16:00', '18:00')
        agregar_horario(self.luis, MIERCOLES, '15:00', '17:00')
        self.url = reverse('agendar_cita', args=[self.luis.pk])

    def calendario(self):
        return dict(horarios_libres(self.luis.usuario))

    def test_settings_en_hora_de_mexico(self, _ahora):
        self.assertEqual(settings.TIME_ZONE, 'America/Mexico_City')
        self.assertTrue(settings.USE_TZ)

    def test_solo_28_dias_empezando_hoy(self, _ahora):
        fechas = list(self.calendario())
        hoy = AHORA.date()
        self.assertEqual(fechas[0], hoy)
        self.assertLessEqual(fechas[-1], hoy + timedelta(days=DIAS_CALENDARIO - 1))
        # 4 lunes (23, 30 nov; 7, 14 dic) y 4 miércoles (25 nov; 2, 9, 16 dic).
        # El lunes 21 de diciembre ya es el día 29: no aparece.
        self.assertEqual(len(fechas), 8)
        self.assertNotIn(date(2026, 12, 21), fechas)
        self.assertIn(date(2026, 12, 16), fechas)
        self.assertTrue(all(f.weekday() in (LUNES, MIERCOLES) for f in fechas))

    def test_hoy_solo_horas_que_no_han_pasado(self, _ahora):
        # Son las 10:30: 9:00 y 10:00 ya empezaron
        self.assertEqual(self.calendario()[AHORA.date()],
                         [h('11:00'), h('12:00'), h('16:00'), h('17:00')])

    def test_otros_dias_todas_las_horas_en_bloques_de_una_hora(self, _ahora):
        calendario = self.calendario()
        self.assertEqual(calendario[date(2026, 11, 30)],
                         [h('09:00'), h('10:00'), h('11:00'), h('12:00'), h('16:00'), h('17:00')])
        self.assertEqual(calendario[date(2026, 11, 25)], [h('15:00'), h('16:00')])

    def test_dia_sin_horas_libres_no_aparece(self, _ahora):
        with mock.patch('usuarios.agenda.ahora_local',
                        return_value=datetime(2026, 11, 23, 17, 30, tzinfo=MEXICO)):
            self.assertNotIn(AHORA.date(), self.calendario())

    def test_la_funcion_descuenta_horas_ocupadas(self, _ahora):
        """Preparada para la siguiente rama: lo que regrese horas_ocupadas() no aparece."""
        ocupada = {(date(2026, 11, 30), h('10:00'))}
        with mock.patch('usuarios.agenda.horas_ocupadas', return_value=ocupada):
            self.assertNotIn(h('10:00'), self.calendario()[date(2026, 11, 30)])

    def test_la_pagina_muestra_las_horas_como_botones(self, _ahora):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'Calendario disponible')
        self.assertContains(respuesta, 'id="calendario"')
        self.assertContains(respuesta, 'js/calendario.js')
        html = respuesta.content.decode()
        horas = re.findall(r'class="boton-hora"[^>]*>([^<]+)</a>', html)
        self.assertEqual(len(horas), 4 + 6 * 3 + 2 * 4)  # hoy + otros 3 lunes + 4 miércoles
        self.assertEqual(horas[:4], ['11:00', '12:00', '16:00', '17:00'])
        self.assertNotIn('9:00', horas[:4])

    def test_con_sesion_la_hora_lleva_a_solicitar_cita(self, _ahora):
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(paciente)
        respuesta = self.client.get(self.url)
        self.assertContains(
            respuesta,
            f'href="/citas/solicitar/?perfil={self.luis.pk}&amp;fecha=2026-11-30&amp;hora=09:00"')

    def test_sin_sesion_la_hora_pasa_por_entrar_y_regresa_al_horario(self, _ahora):
        respuesta = self.client.get(self.url)
        siguiente = f'/citas/solicitar/?perfil={self.luis.pk}&fecha=2026-11-30&hora=09:00'
        self.assertContains(respuesta, f'href="{reverse("entrar")}?next={quote(siguiente, safe="/")}"')

    def test_no_muestra_datos_personales(self, _ahora):
        html = self.client.get(self.url).content.decode()
        self.assertNotIn('luis@correo-privado.example', html)
        self.assertNotIn('>luis<', html)

    def test_sin_horario(self, _ahora):
        HorarioAtencion.objects.all().delete()
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'Este especialista todavía no publica su horario.')
        self.assertNotContains(respuesta, 'class="boton-hora"')
        self.assertNotContains(respuesta, 'js/calendario.js')


@mock.patch('usuarios.agenda.ahora_local', return_value=AHORA)
class AgendarCitaTests(TestCase):
    """Página "Agendar cita": pública, solo verificados, y Regresar va al perfil."""

    def setUp(self):
        self.luis = crear_especialista(
            'luis', 'Luis', 'Pérez', especialidad='Fisioterapia deportiva',
            precio_min=600, precio_max=900, municipio='Zapopan')
        agregar_horario(self.luis, LUNES, '09:00', '13:00')
        self.url = reverse('agendar_cita', args=[self.luis.pk])
        self.url_perfil = reverse('perfil_especialista', args=[self.luis.pk])

    def regresar(self, respuesta):
        return re.search(r'class="boton-regresar" href="([^"]*)"',
                         respuesta.content.decode()).group(1)

    def test_ruta(self, _ahora):
        self.assertEqual(self.url, f'/especialistas/{self.luis.pk}/agendar/')

    def test_es_publica_sin_sesion(self, _ahora):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'usuarios/agendar_cita.html')
        self.assertTemplateUsed(respuesta, 'base.html')  # trae el aviso de sesión
        self.assertContains(respuesta, '<h1>Calendario disponible</h1>')

    def test_resumen_del_especialista(self, _ahora):
        respuesta = self.client.get(self.url)
        for texto in ('LP', 'Luis Pérez', 'Fisioterapia deportiva', 'Zapopan, Guadalajara, Jalisco',
                      'Precio aproximado: $600 – $900 por sesión'):
            self.assertContains(respuesta, texto)

    def test_tiene_el_calendario(self, _ahora):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'id="calendario"')
        self.assertContains(respuesta, 'data-calendario-dias')
        self.assertContains(respuesta, 'class="boton-hora"')
        self.assertContains(respuesta, 'js/calendario.js')

    def test_regresar_va_al_perfil_sin_tomarlo_de_la_url(self, _ahora):
        self.assertEqual(self.regresar(self.client.get(self.url)), self.url_perfil)
        for valor in ('https://malo.example.com', '//malo.example.com', '/mi-cuenta/'):
            with self.subTest(valor=valor):
                respuesta = self.client.get(
                    self.url, {'next': valor, 'desde': valor, 'regresar': valor, 'perfil': valor})
                self.assertEqual(self.regresar(respuesta), self.url_perfil)

    def test_no_verificados_o_inexistentes_dan_404(self, _ahora):
        for estado in (PerfilEspecialista.Verificacion.PENDIENTE,
                       PerfilEspecialista.Verificacion.RECHAZADO):
            with self.subTest(estado=estado):
                PerfilEspecialista.objects.update(estado_verificacion=estado)
                self.assertEqual(self.client.get(self.url).status_code, 404)
                # Con sesión también
                paciente, _ = Usuario.objects.get_or_create(
                    username='ana', defaults={'email': 'ana@example.com'})
                self.client.force_login(paciente)
                self.assertEqual(self.client.get(self.url).status_code, 404)
                self.client.logout()
        url = reverse('agendar_cita', args=[self.luis.pk + 99])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_cuenta_desactivada_da_404(self, _ahora):
        Usuario.objects.filter(pk=self.luis.usuario.pk).update(is_active=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_no_muestra_correo_ni_usuario_ni_telefono(self, _ahora):
        html = self.client.get(self.url).content.decode()
        self.assertNotIn('luis@correo-privado.example', html)
        self.assertNotIn('>luis<', html)
        self.assertNotIn('55 9876 5432', html)

    def test_el_perfil_enlaza_a_esta_pagina(self, _ahora):
        respuesta = self.client.get(self.url_perfil)
        self.assertContains(respuesta, f'href="{self.url}">Ver más horarios</a>')

    def test_horas_en_24_horas_sin_cero_al_inicio(self, _ahora):
        agregar_horario(self.luis, MARTES, '15:00', '19:00')
        html = self.client.get(self.url).content.decode()
        horas = re.findall(r'class="boton-hora"[^>]*>([^<]+)</a>', html)
        # Lunes 23 (hoy, 10:30): 11:00 y 12:00; martes 24: de 15:00 a 18:00
        self.assertEqual(horas[:6], ['11:00', '12:00', '15:00', '16:00', '17:00', '18:00'])
        self.assertIn('9:00', horas)
        self.assertNotIn('09:00', horas)
        self.assertFalse(any(hora.endswith(('am', 'pm', 'a.m.', 'p.m.')) for hora in horas))
        # Ningún texto visible con cero al inicio (en la URL sí va hora=09:00: es interno)
        self.assertNotRegex(html, r'[>\s]0\d:\d\d')


@mock.patch('usuarios.agenda.ahora_local', return_value=AHORA)
class SolicitarCitaTests(TestCase):
    """solicitar_cita recibe ?perfil=&fecha=&hora= y revisa que sea un horario libre real."""

    url = reverse('solicitar_cita')

    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        agregar_horario(self.luis, LUNES, '09:00', '13:00')
        self.paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.url_agendar = reverse('agendar_cita', args=[self.luis.pk])

    def pedir(self, perfil=None, fecha='2026-11-30', hora='09:00'):
        datos = {'perfil': self.luis.pk if perfil is None else perfil, 'fecha': fecha, 'hora': hora}
        return self.client.get(self.url, datos)

    def test_horario_valido_muestra_confirmar_cita_sin_guardar(self, _ahora):
        self.client.force_login(self.paciente)
        respuesta = self.pedir()
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'usuarios/confirmar_cita.html')
        self.assertContains(respuesta, '<h1>Confirmar cita</h1>')
        self.assertNotContains(respuesta, 'Próximamente')
        self.assertContains(respuesta, 'lunes 30 de noviembre')
        self.assertContains(respuesta, '<dd>9:00 (dura una hora)</dd>')
        self.assertContains(respuesta, 'Luis Pérez')
        # Cancelar vuelve a Agendar cita de este especialista
        self.assertContains(respuesta, f'href="{self.url_agendar}">Cancelar</a>')
        # Solo mostrar el resumen no guarda nada
        self.assertFalse(Cita.objects.exists())

    def test_hoy_una_hora_que_no_ha_pasado_es_valida(self, _ahora):
        self.client.force_login(self.paciente)
        self.assertEqual(self.pedir(fecha='2026-11-23', hora='11:00').status_code, 200)

    def test_con_sesion_y_horario_valido_muestra_la_hora_elegida(self, _ahora):
        """La misma dirección del error reportado: ?perfil=&fecha=2026-11-30&hora=11:00."""
        self.client.force_login(self.paciente)
        respuesta = self.client.get(
            f'{self.url}?perfil={self.luis.pk}&fecha=2026-11-30&hora=11:00')
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'usuarios/confirmar_cita.html')
        self.assertContains(respuesta, 'lunes 30 de noviembre')
        self.assertContains(respuesta, '<dd>11:00 (dura una hora)</dd>')

    def test_parametros_falsos_o_fuera_de_rango_se_rechazan(self, _ahora):
        self.client.force_login(self.paciente)
        casos = {
            'hora que ya pasó hoy': ('2026-11-23', '10:00'),
            'fecha pasada': ('2026-11-16', '09:00'),
            'día 29 (fuera de los 28)': ('2026-12-21', '09:00'),
            'muy en el futuro': ('2027-11-29', '09:00'),
            'hora fuera de su rango': ('2026-11-30', '13:00'),
            'hora que no es en punto': ('2026-11-30', '09:30'),
            'día que no atiende': ('2026-12-01', '09:00'),
            'fecha inventada': ('2026-02-30', '09:00'),
            'fecha con otro formato': ('30/11/2026', '09:00'),
            'hora con segundos': ('2026-11-30', '09:00:00'),
            'hora sin cero': ('2026-11-30', '9:00'),
            'hora imposible': ('2026-11-30', '25:00'),
            'texto': ('hola', '<script>'),
            'vacíos': ('', ''),
        }
        for caso, (fecha, hora) in casos.items():
            with self.subTest(caso=caso):
                respuesta = self.pedir(fecha=fecha, hora=hora)
                self.assertRedirects(respuesta, self.url_agendar,
                                     fetch_redirect_response=False)
        respuesta = self.client.get(self.url_agendar)
        self.assertContains(respuesta, 'Ese horario no está disponible')

    def test_sin_fecha_ni_hora_se_rechaza(self, _ahora):
        self.client.force_login(self.paciente)
        respuesta = self.client.get(self.url, {'perfil': self.luis.pk})
        self.assertRedirects(respuesta, self.url_agendar,
                             fetch_redirect_response=False)

    def test_horario_de_otro_especialista_se_rechaza(self, _ahora):
        """La hora existe en el calendario de Marta, pero no en el de Luis."""
        marta = crear_especialista('marta', 'Marta', 'Ruiz')
        agregar_horario(marta, MARTES, '09:00', '13:00')
        self.client.force_login(self.paciente)
        respuesta = self.pedir(fecha='2026-11-24', hora='09:00')
        self.assertRedirects(respuesta, self.url_agendar,
                             fetch_redirect_response=False)
        self.assertEqual(self.pedir(perfil=marta.pk, fecha='2026-11-24').status_code, 200)

    def test_perfil_falso_o_no_verificado_da_404(self, _ahora):
        self.client.force_login(self.paciente)
        for valor in ('hola', '-1', '²', '9' * 30, str(self.luis.pk + 99), ''):
            with self.subTest(perfil=valor):
                self.assertEqual(self.pedir(perfil=valor).status_code, 404)
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.assertEqual(self.pedir().status_code, 404)

    def test_el_especialista_no_se_cita_consigo(self, _ahora):
        self.client.force_login(self.luis.usuario)
        respuesta = self.pedir()
        self.assertRedirects(respuesta, self.url_agendar,
                             fetch_redirect_response=False)

    def test_sin_sesion_pide_entrar_y_regresa_al_mismo_horario(self, _ahora):
        siguiente = f'{self.url}?perfil={self.luis.pk}&fecha=2026-11-30&hora=09:00'
        # 1. Sin sesión: a Entrar, con el horario completo dentro de next
        respuesta = self.client.get(siguiente)
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(respuesta.url.startswith(f"{reverse('entrar')}?next="))
        self.assertEqual(parse_qs(urlparse(respuesta.url).query)['next'], [siguiente])
        # 2. Al entrar, regresa a ese mismo horario
        respuesta = self.client.post(respuesta.url, {
            'username': 'ana', 'password': CONTRASENA, 'next': siguiente})
        self.assertRedirects(respuesta, siguiente, fetch_redirect_response=False)
        # 3. Y el horario se valida y se muestra
        respuesta = self.client.get(siguiente)
        self.assertContains(respuesta, 'lunes 30 de noviembre')
        self.assertContains(respuesta, '<dd>9:00 (dura una hora)</dd>')


class DatosEjemploHorariosTests(TestCase):
    """datos_ejemplo: horarios variados solo para los especialistas verificados."""

    @override_settings(DEBUG=True)
    def test_horarios_de_ejemplo(self):
        from io import StringIO
        from django.core.management import call_command
        for _ in range(2):  # correrlo dos veces no duplica
            call_command('datos_ejemplo', stdout=StringIO())

        Verificacion = PerfilEspecialista.Verificacion
        for perfil in PerfilEspecialista.objects.select_related('usuario'):
            rangos = HorarioAtencion.objects.filter(especialista=perfil.usuario)
            with self.subTest(usuario=perfil.usuario.username):
                if perfil.estado_verificacion == Verificacion.VERIFICADO:
                    self.assertTrue(rangos.exists())
                    for rango in rangos:
                        rango.full_clean()  # válidos y sin encimarse
                else:
                    self.assertFalse(rangos.exists())

        # Variados: alguien solo en la mañana, alguien solo en la tarde y alguien con sábado
        por_especialista = {}
        for rango in HorarioAtencion.objects.all():
            por_especialista.setdefault(rango.especialista_id, []).append(rango)
        self.assertTrue(any(all(r.hora_fin <= h('13:00') for r in rs)
                            for rs in por_especialista.values()))
        self.assertTrue(any(all(r.hora_inicio >= h('14:00') for r in rs)
                            for rs in por_especialista.values()))
        self.assertTrue(HorarioAtencion.objects.filter(dia_semana=SABADO).exists())
        self.assertTrue(HorarioAtencion.objects.filter(dia_semana=LUNES)
                        .values('especialista').annotate(n=Count('pk')).filter(n=2).exists())


# ===== Citas (RF-08, RF-15, CU-09, CU-10, CU-17) =====

def en_mexico(texto):
    """'2026-11-30 09:00' -> fecha y hora con zona horaria de México."""
    return datetime.fromisoformat(texto).replace(tzinfo=MEXICO)


def crear_cita(paciente, perfil, cuando, estado=Cita.Estado.SOLICITADA):
    return Cita.objects.create(paciente=paciente, especialista=perfil.usuario,
                               fecha_hora=en_mexico(cuando), estado=estado)


class CitasBase(TestCase):
    """Luis atiende los lunes de 9:00 a 13:00. "Ahora" es el lunes 23 de nov. a las 10:30."""

    def setUp(self):
        parche = mock.patch('usuarios.agenda.ahora_local', return_value=AHORA)
        parche.start()
        self.addCleanup(parche.stop)
        self.luis = crear_especialista('luis', 'Luis', 'Pérez',
                                       especialidad='Fisioterapia deportiva',
                                       precio_min=600, precio_max=900, municipio='Zapopan')
        agregar_horario(self.luis, LUNES, '09:00', '13:00')
        self.ana = Usuario.objects.create_user(
            'ana', 'ana@correo-privado.example', CONTRASENA, first_name='Ana',
            last_name='López', telefono='55 1111 2222')
        self.beto = Usuario.objects.create_user(
            'beto', 'beto@correo-privado.example', CONTRASENA, first_name='Beto',
            last_name='Ríos')
        self.url = reverse('solicitar_cita')
        self.url_agendar = reverse('agendar_cita', args=[self.luis.pk])

    def confirmar(self, fecha='2026-11-30', hora='09:00', perfil=None):
        """Botón "Confirmar cita" (POST)."""
        return self.client.post(self.url, {
            'perfil': self.luis.pk if perfil is None else perfil.pk,
            'fecha': fecha, 'hora': hora})

    def ver_resumen(self, fecha='2026-11-30', hora='09:00'):
        """Pantalla "Confirmar cita" (GET)."""
        return self.client.get(self.url, {'perfil': self.luis.pk, 'fecha': fecha, 'hora': hora})

    def horas_libres(self, fecha=date(2026, 11, 30)):
        return dict(horarios_libres(self.luis.usuario)).get(fecha, [])


class ConfirmarCitaTests(CitasBase):
    """Pantalla "Confirmar cita" y guardado de la cita (RF-08, CU-09)."""

    def test_resumen_completo(self):
        self.client.force_login(self.ana)
        respuesta = self.ver_resumen()
        self.assertTemplateUsed(respuesta, 'base.html')  # menú normal y aviso de sesión
        for texto in ('Luis Pérez', 'Fisioterapia deportiva', 'lunes 30 de noviembre',
                      '<dd>9:00 (dura una hora)</dd>', 'Calle 1, Zapopan, Guadalajara, Jalisco',
                      'Precio aproximado: $600 – $900 por sesión',
                      '>Confirmar cita</button>'):
            self.assertContains(respuesta, texto)
        self.assertNotContains(respuesta, 'luis@correo-privado.example')
        self.assertNotContains(respuesta, '55 9876 5432')

    def test_el_formulario_es_post_con_csrf_y_campos_ocultos(self):
        self.client.force_login(self.ana)
        html = self.ver_resumen().content.decode()
        formulario = re.search(r'<form method="post" action="/citas/solicitar/">.*?</form>',
                               html, re.S).group(0)
        self.assertIn('name="csrfmiddlewaretoken"', formulario)
        self.assertIn(f'name="perfil" value="{self.luis.pk}"', formulario)
        self.assertIn('name="fecha" value="2026-11-30"', formulario)
        self.assertIn('name="hora" value="09:00"', formulario)

    def test_agendar_bien_guarda_solicitada_y_lleva_a_mis_citas(self):
        self.client.force_login(self.ana)
        respuesta = self.confirmar()
        self.assertRedirects(respuesta, reverse('mis_citas'), fetch_redirect_response=False)
        cita = Cita.objects.get()
        self.assertEqual(cita.paciente, self.ana)
        self.assertEqual(cita.especialista, self.luis.usuario)
        self.assertEqual(cita.estado, Cita.Estado.SOLICITADA)
        self.assertIsNone(cita.codigo)
        self.assertIsNotNone(cita.fecha_creacion)
        respuesta = self.client.get(reverse('mis_citas'))
        self.assertContains(respuesta, 'Solicitud enviada. Te avisaremos cuando el '
                                       'especialista la confirme.')

    def test_guarda_la_fecha_con_zona_horaria(self):
        self.client.force_login(self.ana)
        self.confirmar()
        cita = Cita.objects.get()
        self.assertTrue(timezone.is_aware(cita.fecha_hora))
        self.assertEqual(cita.fecha_hora, en_mexico('2026-11-30 09:00'))
        # En la base va en UTC: las 9:00 de México son las 15:00 UTC
        self.assertEqual(cita.fecha_hora.astimezone(ZoneInfo('UTC')).hour, 15)
        self.assertEqual(cita.fecha_hora_local.hour, 9)

    def test_sin_token_csrf_no_guarda(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.ana)
        respuesta = cliente.post(self.url, {'perfil': self.luis.pk, 'fecha': '2026-11-30',
                                            'hora': '09:00'})
        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(Cita.objects.exists())

    def test_hora_ocupada_se_rechaza(self):
        crear_cita(self.beto, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)
        self.client.force_login(self.ana)
        respuesta = self.confirmar()
        self.assertRedirects(respuesta, self.url_agendar, fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url_agendar),
                            'Ese horario ya no está disponible, elige otro.')
        self.assertEqual(Cita.objects.count(), 1)

    def test_fuera_de_28_dias_pasada_o_inventada_se_rechaza(self):
        self.client.force_login(self.ana)
        for fecha, hora in (('2026-12-21', '09:00'),   # día 29
                            ('2026-11-23', '10:00'),   # hoy, ya empezó
                            ('2026-11-16', '09:00'),   # pasada
                            ('2026-11-30', '13:00'),   # fuera de su horario
                            ('2026-11-30', '9:00'), ('hola', '<b>'), ('', '')):
            with self.subTest(fecha=fecha, hora=hora):
                respuesta = self.confirmar(fecha=fecha, hora=hora)
                self.assertRedirects(respuesta, self.url_agendar,
                                     fetch_redirect_response=False)
        self.assertFalse(Cita.objects.exists())

    def test_perfil_falso_o_no_verificado_da_404(self):
        self.client.force_login(self.ana)
        for valor in ('hola', '-1', str(self.luis.pk + 99), ''):
            with self.subTest(perfil=valor):
                respuesta = self.client.post(self.url, {'perfil': valor, 'fecha': '2026-11-30',
                                                        'hora': '09:00'})
                self.assertEqual(respuesta.status_code, 404)
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.assertEqual(self.confirmar().status_code, 404)
        self.assertFalse(Cita.objects.exists())

    def test_dos_solicitudes_a_la_misma_hora_la_segunda_falla(self):
        self.client.force_login(self.ana)
        self.assertRedirects(self.confirmar(), reverse('mis_citas'),
                             fetch_redirect_response=False)
        self.client.force_login(self.beto)
        self.assertRedirects(self.confirmar(), self.url_agendar, fetch_redirect_response=False)
        self.assertEqual(Cita.objects.get().paciente, self.ana)

    def test_si_dos_confirman_al_mismo_tiempo_la_base_rechaza_la_segunda(self):
        """Simula la carrera: la revisión de Beto "no vio" la cita de Ana porque las dos
        revisaron al mismo tiempo. La restricción de la base de datos lo detiene."""
        crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.client.force_login(self.beto)
        with mock.patch('usuarios.citas.agenda.es_horario_libre', return_value=True):
            respuesta = self.confirmar()
        self.assertRedirects(respuesta, self.url_agendar, fetch_redirect_response=False)
        self.assertEqual(Cita.objects.count(), 1)

    def test_paciente_no_tiene_dos_citas_a_la_misma_hora(self):
        marta = crear_especialista('marta', 'Marta', 'Ruiz')
        agregar_horario(marta, LUNES, '09:00', '13:00')
        crear_cita(self.ana, marta, '2026-11-30 09:00')
        self.client.force_login(self.ana)
        # Ni al ver el resumen ni al confirmar
        self.assertRedirects(self.ver_resumen(), self.url_agendar, fetch_redirect_response=False)
        self.assertRedirects(self.confirmar(), self.url_agendar, fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url_agendar), 'Ya tienes otra cita a esa hora.')
        self.assertEqual(Cita.objects.count(), 1)
        # A otra hora sí puede
        self.assertRedirects(self.confirmar(hora='10:00'), reverse('mis_citas'),
                             fetch_redirect_response=False)

    def test_una_cita_rechazada_o_cancelada_no_ocupa_la_hora(self):
        crear_cita(self.beto, self.luis, '2026-11-30 09:00', Cita.Estado.RECHAZADA)
        crear_cita(self.beto, self.luis, '2026-11-30 09:00', Cita.Estado.CANCELADA)
        self.client.force_login(self.ana)
        self.assertRedirects(self.confirmar(), reverse('mis_citas'),
                             fetch_redirect_response=False)
        self.assertEqual(Cita.objects.filter(estado=Cita.Estado.SOLICITADA).count(), 1)

    def test_solo_pacientes_agendan(self):
        marta = crear_especialista('marta', 'Marta', 'Ruiz')
        otros = [marta.usuario, self.luis.usuario]
        for rol in (Usuario.Rol.SOPORTE, Usuario.Rol.ADMIN):
            otros.append(Usuario.objects.create_user(f'u_{rol}', f'{rol}@example.com',
                                                     CONTRASENA, rol=rol))
        for usuario in otros:
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                self.assertRedirects(self.ver_resumen(), self.url_agendar,
                                     fetch_redirect_response=False)
                self.assertRedirects(self.confirmar(), self.url_agendar,
                                     fetch_redirect_response=False)
                self.assertContains(self.client.get(self.url_agendar),
                                    'Solo los pacientes pueden agendar citas.')
        self.assertFalse(Cita.objects.exists())

    def test_post_sin_sesion_pide_entrar_y_regresa_al_horario(self):
        respuesta = self.confirmar()
        self.assertEqual(respuesta.status_code, 302)
        siguiente = parse_qs(urlparse(respuesta.url).query)['next'][0]
        self.assertEqual(siguiente,
                         f'{self.url}?perfil={self.luis.pk}&fecha=2026-11-30&hora=09:00')
        self.assertFalse(Cita.objects.exists())


class LimiteDeCitasTests(CitasBase):
    """Límites por paciente: 1 cita futura con el mismo especialista y 3 pendientes."""

    AVISO_ESPECIALISTA = 'Ya tienes una cita con este especialista.'
    AVISO_PENDIENTES = ('Tienes 3 solicitudes pendientes; espera a que te respondan '
                        'o cancela alguna.')

    def setUp(self):
        super().setUp()
        self.otros = [crear_especialista(u, n, 'Ruiz') for u, n in
                      (('marta', 'Marta'), ('sofia', 'Sofía'), ('diego', 'Diego'))]
        self.client.force_login(self.ana)

    def tres_con_otros(self, estado=Cita.Estado.SOLICITADA):
        for perfil, cuando in zip(self.otros, ('2026-11-30 11:00', '2026-12-07 09:00',
                                               '2026-12-14 09:00')):
            crear_cita(self.ana, perfil, cuando, estado)

    def rechazado_con(self, aviso):
        """Ni el resumen (GET) ni el botón Confirmar (POST) dejan pasar, con el aviso."""
        antes = Cita.objects.count()
        self.assertRedirects(self.ver_resumen(), self.url_agendar,
                             fetch_redirect_response=False)
        self.assertRedirects(self.confirmar(), self.url_agendar, fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url_agendar), aviso)
        self.assertEqual(Cita.objects.count(), antes)

    def test_una_cita_futura_con_el_mismo_especialista(self):
        for estado in Cita.ESTADOS_QUE_OCUPAN:
            with self.subTest(estado=estado):
                Cita.objects.all().delete()
                crear_cita(self.ana, self.luis, '2026-12-07 10:00', estado)
                self.rechazado_con(self.AVISO_ESPECIALISTA)

    def test_rechazadas_canceladas_y_pasadas_con_el_especialista_no_cuentan(self):
        crear_cita(self.ana, self.luis, '2026-12-07 10:00', Cita.Estado.RECHAZADA)
        crear_cita(self.ana, self.luis, '2026-12-07 11:00', Cita.Estado.CANCELADA)
        crear_cita(self.ana, self.luis, '2026-11-16 09:00', Cita.Estado.CONFIRMADA)  # pasada
        crear_cita(self.ana, self.luis, '2026-11-23 09:00')  # solicitada que ya pasó
        self.assertRedirects(self.confirmar(), reverse('mis_citas'),
                             fetch_redirect_response=False)

    def test_tres_solicitudes_pendientes_en_total(self):
        self.tres_con_otros()
        self.rechazado_con(self.AVISO_PENDIENTES)

    def test_con_dos_pendientes_si_puede(self):
        self.tres_con_otros()
        Cita.objects.filter(especialista=self.otros[0].usuario).update(
            estado=Cita.Estado.CANCELADA)
        self.assertRedirects(self.confirmar(), reverse('mis_citas'),
                             fetch_redirect_response=False)
        # Ya son 3 pendientes: la cuarta no (con otro especialista nuevo)
        nuevo = crear_especialista('pepe', 'Pepe', 'Mora')
        agregar_horario(nuevo, LUNES, '15:00', '17:00')
        respuesta = self.confirmar(perfil=nuevo, hora='15:00')
        self.assertRedirects(respuesta, reverse('agendar_cita', args=[nuevo.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(Cita.objects.filter(estado=Cita.Estado.SOLICITADA).count(), 3)

    def test_las_confirmadas_y_pasadas_no_son_pendientes(self):
        self.tres_con_otros(Cita.Estado.CONFIRMADA)
        crear_cita(self.ana, self.otros[0], '2026-11-16 09:00')  # solicitada pasada
        self.assertRedirects(self.confirmar(), reverse('mis_citas'),
                             fetch_redirect_response=False)

    def test_las_citas_de_otro_paciente_no_cuentan(self):
        crear_cita(self.beto, self.luis, '2026-12-07 10:00')
        for perfil, cuando in zip(self.otros, ('2026-11-30 11:00', '2026-12-07 09:00',
                                               '2026-12-14 09:00')):
            crear_cita(self.beto, perfil, cuando)
        self.assertRedirects(self.confirmar(), reverse('mis_citas'),
                             fetch_redirect_response=False)

    def test_se_revisa_dentro_de_la_transaccion(self):
        """agendar() revisa los límites con la cuenta del paciente apartada: aunque el
        resumen (GET) se haya saltado, al guardar se detiene."""
        from django.db import connection
        from .citas import LimiteDeCitas, agendar, revisar_limites
        crear_cita(self.ana, self.luis, '2026-12-07 10:00')
        afuera = len(connection.atomic_blocks)
        profundidad = []

        def revisar(*args):
            profundidad.append(len(connection.atomic_blocks))
            return revisar_limites(*args)

        with mock.patch('usuarios.citas.revisar_limites', side_effect=revisar):
            with self.assertRaises(LimiteDeCitas):
                agendar(self.ana, self.luis, date(2026, 11, 30), h('09:00'))
        self.assertEqual(len(profundidad), 1)
        self.assertGreater(profundidad[0], afuera)  # se llamó dentro de transaction.atomic
        self.assertEqual(Cita.objects.count(), 1)


class CitaRestriccionesTests(CitasBase):
    """La base de datos no deja guardar citas dobles (segunda protección)."""

    def test_mismo_especialista_y_hora(self):
        from django.db import IntegrityError, transaction
        crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        for estado in Cita.ESTADOS_QUE_OCUPAN:
            with self.subTest(estado=estado):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    crear_cita(self.beto, self.luis, '2026-11-30 09:00', estado)

    def test_mismo_paciente_y_hora_con_otro_especialista(self):
        from django.db import IntegrityError, transaction
        marta = crear_especialista('marta', 'Marta', 'Ruiz')
        crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        with self.assertRaises(IntegrityError), transaction.atomic():
            crear_cita(self.ana, marta, '2026-11-30 09:00')

    def test_las_que_no_ocupan_si_se_repiten(self):
        crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.RECHAZADA)
        crear_cita(self.beto, self.luis, '2026-11-30 09:00', Cita.Estado.CANCELADA)
        crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CANCELADA)
        crear_cita(self.beto, self.luis, '2026-11-30 09:00', Cita.Estado.SOLICITADA)
        self.assertEqual(Cita.objects.count(), 4)

    def test_la_base_calcula_ocupa_horario(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        cita.refresh_from_db()
        self.assertTrue(cita.ocupa_horario)
        cita.estado = Cita.Estado.CANCELADA
        cita.save()
        cita.refresh_from_db()
        self.assertIsNone(cita.ocupa_horario)


class CalendarioConCitasTests(CitasBase):
    """El calendario oculta las horas ocupadas y las vuelve a mostrar al liberarse."""

    def test_solicitadas_y_confirmadas_se_ocultan(self):
        crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.SOLICITADA)
        crear_cita(self.beto, self.luis, '2026-11-30 10:00', Cita.Estado.CONFIRMADA)
        crear_cita(self.ana, self.luis, '2026-11-30 11:00', Cita.Estado.RECHAZADA)
        crear_cita(self.beto, self.luis, '2026-11-30 12:00', Cita.Estado.CANCELADA)
        self.assertEqual(self.horas_libres(), [h('11:00'), h('12:00')])

    def test_la_pagina_deja_de_mostrar_la_hora_sin_datos_del_paciente(self):
        crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.client.force_login(self.beto)  # otro paciente mira el calendario
        html = self.client.get(self.url_agendar).content.decode()
        self.assertNotIn('fecha=2026-11-30&amp;hora=09:00', html)
        self.assertIn('fecha=2026-11-30&amp;hora=10:00', html)
        for dato in ('Ana', 'López', 'ana@correo-privado.example'):
            self.assertNotIn(dato, html)

    def test_cita_de_otro_especialista_no_ocupa(self):
        marta = crear_especialista('marta', 'Marta', 'Ruiz')
        crear_cita(self.ana, marta, '2026-11-30 09:00')
        self.assertIn(h('09:00'), self.horas_libres())

    def test_una_cita_encimada_tapa_las_horas_que_toca(self):
        """Si el horario cambió y quedó una cita a las 9:30, tapa las 9:00 y las 10:00."""
        crear_cita(self.ana, self.luis, '2026-11-30 09:30')
        self.assertEqual(self.horas_libres(), [h('11:00'), h('12:00')])

    def test_vuelve_a_aparecer_al_rechazar(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.assertNotIn(h('09:00'), self.horas_libres())
        self.client.force_login(self.luis.usuario)
        self.client.post(reverse('responder_cita', args=[cita.pk, 'rechazar']))
        self.assertIn(h('09:00'), self.horas_libres())

    def test_vuelve_a_aparecer_al_cancelar(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)
        self.assertNotIn(h('09:00'), self.horas_libres())
        self.client.force_login(self.ana)
        self.client.post(reverse('cancelar_cita', args=[cita.pk]))
        self.assertIn(h('09:00'), self.horas_libres())
        # Y otra persona ya puede agendarla
        self.client.force_login(self.beto)
        self.assertRedirects(self.confirmar(), reverse('mis_citas'),
                             fetch_redirect_response=False)


class MisCitasTests(CitasBase):
    """Mis citas del paciente (RF-08, CU-10): solo las suyas."""

    def setUp(self):
        super().setUp()
        self.marta = crear_especialista('marta', 'Marta', 'Ruiz')
        self.solicitada = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.confirmada = crear_cita(self.ana, self.luis, '2026-12-07 10:00',
                                     Cita.Estado.CONFIRMADA)
        self.rechazada = crear_cita(self.ana, self.luis, '2026-12-14 11:00',
                                    Cita.Estado.RECHAZADA)
        self.cancelada = crear_cita(self.ana, self.luis, '2026-12-14 12:00',
                                    Cita.Estado.CANCELADA)
        self.pasada = crear_cita(self.ana, self.luis, '2026-11-16 09:00', Cita.Estado.CONFIRMADA)
        self.de_beto = crear_cita(self.beto, self.marta, '2026-12-01 09:00')
        self.url_mis_citas = reverse('mis_citas')

    def seccion(self, html, titulo):
        """Solo el HTML de la sección "Próximas" o "Anteriores"."""
        despues = html.split(f'<h2 class="subtitulo">{titulo}</h2>')[1]
        return despues.split('<h2 class="subtitulo">')[0]

    def test_sin_sesion_pide_entrar_y_otros_roles_403(self):
        respuesta = self.client.get(self.url_mis_citas)
        self.assertRedirects(respuesta, f"{reverse('entrar')}?next={self.url_mis_citas}",
                             fetch_redirect_response=False)
        self.client.force_login(self.luis.usuario)
        self.assertEqual(self.client.get(self.url_mis_citas).status_code, 403)

    def ids(self, html):
        return re.findall(r'id="cita-(\d+)"', html)

    def test_tres_secciones_en_orden(self):
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url_mis_citas)
        self.assertTemplateUsed(respuesta, 'base.html')
        html = respuesta.content.decode()
        titulos = re.findall(r'<h2 class="subtitulo">([^<]+)</h2>', html)
        self.assertEqual(titulos, ['Próximas', 'Canceladas y rechazadas', 'Anteriores'])

    def test_proximas_solo_solicitadas_y_confirmadas_futuras(self):
        self.client.force_login(self.ana)
        proximas = self.seccion(self.client.get(self.url_mis_citas).content.decode(),
                                'Próximas')
        # De la más cercana a la más lejana
        self.assertEqual(self.ids(proximas),
                         [str(self.solicitada.pk), str(self.confirmada.pk)])
        self.assertIn('lunes 30 de noviembre, 9:00', proximas)
        self.assertIn('Luis Pérez', proximas)
        self.assertIn('<span aria-hidden="true">●</span> Solicitada', proximas)
        self.assertIn('<span aria-hidden="true">✓</span> Confirmada', proximas)
        self.assertNotIn('Rechazada', proximas)
        self.assertNotIn('Cancelada', proximas)

    def test_canceladas_y_rechazadas_futuras(self):
        self.client.force_login(self.ana)
        seccion = self.seccion(self.client.get(self.url_mis_citas).content.decode(),
                               'Canceladas y rechazadas')
        self.assertEqual(self.ids(seccion), [str(self.rechazada.pk), str(self.cancelada.pk)])
        self.assertIn('<span aria-hidden="true">✗</span> Rechazada', seccion)
        self.assertIn('estado-cancelada">Cancelada</span>', seccion)

    def test_anteriores_son_las_que_ya_pasaron(self):
        rechazada_pasada = crear_cita(self.ana, self.luis, '2026-11-09 09:00',
                                      Cita.Estado.RECHAZADA)
        self.client.force_login(self.ana)
        html = self.client.get(self.url_mis_citas).content.decode()
        # De la más reciente a la más vieja
        self.assertEqual(self.ids(self.seccion(html, 'Anteriores')),
                         [str(self.pasada.pk), str(rechazada_pasada.pk)])
        self.assertNotIn(f'id="cita-{rechazada_pasada.pk}"',
                         self.seccion(html, 'Canceladas y rechazadas'))

    def test_secciones_vacias(self):
        Cita.objects.filter(paciente=self.ana).delete()
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url_mis_citas)
        for texto in ('No tienes citas próximas.', 'No tienes citas canceladas ni rechazadas.',
                      'Todavía no tienes citas anteriores.'):
            self.assertContains(respuesta, texto)

    def test_elegir_otro_horario_solo_en_rechazadas(self):
        self.client.force_login(self.ana)
        html = self.client.get(self.url_mis_citas).content.decode()
        self.assertEqual(html.count('>Elegir otro horario</a>'), 1)
        tarjeta = html.split(f'id="cita-{self.rechazada.pk}"')[1].split('</li>')[0]
        self.assertIn(f'<a href="{self.url_agendar}">Elegir otro horario</a>', tarjeta)
        for cita in (self.solicitada, self.confirmada, self.cancelada, self.pasada):
            with self.subTest(estado=cita.estado):
                otra = html.split(f'id="cita-{cita.pk}"')[1].split('</li>')[0]
                self.assertNotIn('Elegir otro horario', otra)

    def test_elegir_otro_horario_no_se_toma_de_la_url(self):
        self.client.force_login(self.ana)
        html = self.client.get(self.url_mis_citas, {
            'next': 'https://malo.example.com', 'perfil': '999',
            'regresar': '//malo.example.com'}).content.decode()
        enlaces = re.findall(r'<a href="([^"]*)">Elegir otro horario</a>', html)
        self.assertEqual(enlaces, [self.url_agendar])

    def test_sin_enlace_si_el_especialista_ya_no_es_publico(self):
        PerfilEspecialista.objects.filter(pk=self.luis.pk).update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(self.ana)
        respuesta = self.client.get(self.url_mis_citas)
        self.assertNotContains(respuesta, 'Elegir otro horario')
        self.assertContains(respuesta, f'id="cita-{self.rechazada.pk}"')  # la cita sí se ve

    def test_cancelar_solo_en_solicitadas_o_confirmadas_futuras(self):
        self.client.force_login(self.ana)
        html = self.client.get(self.url_mis_citas).content.decode()
        for cita, tiene in ((self.solicitada, True), (self.confirmada, True),
                            (self.rechazada, False), (self.cancelada, False),
                            (self.pasada, False)):
            with self.subTest(estado=cita.estado, fecha=cita.fecha_hora):
                accion = f'action="{reverse("cancelar_cita", args=[cita.pk])}"'
                self.assertEqual(accion in html, tiene)
        # Pide confirmar antes de cancelar
        self.assertIn('<summary class="boton-chico">Cancelar cita</summary>', html)
        self.assertIn('>Sí, cancelar</button>', html)

    def test_solo_ve_las_suyas_sin_datos_privados(self):
        self.client.force_login(self.ana)
        html = self.client.get(self.url_mis_citas).content.decode()
        self.assertNotIn(f'id="cita-{self.de_beto.pk}"', html)
        self.assertNotIn('Marta', html)
        for dato in ('luis@correo-privado.example', '55 9876 5432', '>luis<'):
            self.assertNotIn(dato, html)

    def test_cancelar_su_cita(self):
        self.client.force_login(self.ana)
        respuesta = self.client.post(reverse('cancelar_cita', args=[self.confirmada.pk]))
        self.assertRedirects(respuesta, self.url_mis_citas, fetch_redirect_response=False)
        self.confirmada.refresh_from_db()
        self.assertEqual(self.confirmada.estado, Cita.Estado.CANCELADA)
        self.assertContains(self.client.get(self.url_mis_citas),
                            'Cancelaste tu cita del lunes 7 de diciembre a las 10:00.')

    def test_no_cancela_rechazadas_canceladas_ni_pasadas(self):
        self.client.force_login(self.ana)
        for cita in (self.rechazada, self.cancelada, self.pasada):
            with self.subTest(estado=cita.estado):
                antes = cita.estado
                self.client.post(reverse('cancelar_cita', args=[cita.pk]))
                cita.refresh_from_db()
                self.assertEqual(cita.estado, antes)

    def test_la_cita_de_otro_da_404(self):
        self.client.force_login(self.ana)
        respuesta = self.client.post(reverse('cancelar_cita', args=[self.de_beto.pk]))
        self.assertEqual(respuesta.status_code, 404)
        self.assertEqual(self.client.post(reverse('cancelar_cita', args=[99999])).status_code,
                         404)
        self.de_beto.refresh_from_db()
        self.assertEqual(self.de_beto.estado, Cita.Estado.SOLICITADA)

    def test_cancelar_solo_por_post_con_sesion_y_rol_paciente(self):
        url = reverse('cancelar_cita', args=[self.solicitada.pk])
        self.assertRedirects(self.client.post(url),
                             f"{reverse('entrar')}?next={self.url_mis_citas}",
                             fetch_redirect_response=False)
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.force_login(self.luis.usuario)  # el especialista usa Mi agenda
        self.assertEqual(self.client.post(url).status_code, 403)
        self.solicitada.refresh_from_db()
        self.assertEqual(self.solicitada.estado, Cita.Estado.SOLICITADA)

    def test_cancelar_sin_token_csrf_no_cambia_nada(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.ana)
        respuesta = cliente.post(reverse('cancelar_cita', args=[self.solicitada.pk]))
        self.assertEqual(respuesta.status_code, 403)
        self.solicitada.refresh_from_db()
        self.assertEqual(self.solicitada.estado, Cita.Estado.SOLICITADA)


class CitasDelEspecialistaTests(CitasBase):
    """Pestaña "Citas" del especialista (RF-15, CU-17): confirmar, rechazar y cancelar."""

    def setUp(self):
        super().setUp()
        self.marta = crear_especialista('marta', 'Marta', 'Ruiz')
        self.solicitada = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.confirmada = crear_cita(self.beto, self.luis, '2026-12-07 10:00',
                                     Cita.Estado.CONFIRMADA)
        self.de_marta = crear_cita(self.beto, self.marta, '2026-11-30 09:00')
        self.url_agenda = reverse('citas_especialista')
        self.client.force_login(self.luis.usuario)

    def accion(self, cita, accion):
        return self.client.post(reverse('responder_cita', args=[cita.pk, accion]))

    def menu_citas(self, html):
        """El texto del enlace "Citas" del menú del especialista."""
        return re.search(rf'href="{self.url_agenda}"[^>]*>([^<]*)</a>', html).group(1)

    def test_ruta_y_pagina(self):
        self.assertEqual(self.url_agenda, '/citas/')
        respuesta = self.client.get(self.url_agenda)
        self.assertTemplateUsed(respuesta, 'usuarios/citas_especialista.html')
        self.assertTemplateUsed(respuesta, 'base.html')
        self.assertContains(respuesta, '<h1>Citas</h1>')
        self.assertContains(respuesta, f'href="{self.url_agenda}" aria-current="page"')

    def test_solo_especialistas(self):
        for rol in (Usuario.Rol.SOPORTE, Usuario.Rol.ADMIN):
            Usuario.objects.create_user(f'u_{rol}', f'{rol}@example.com', CONTRASENA, rol=rol)
        for usuario in (self.ana, *Usuario.objects.filter(username__startswith='u_')):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.url_agenda).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.client.get(self.url_agenda),
                             f"{reverse('entrar')}?next={self.url_agenda}",
                             fetch_redirect_response=False)

    def test_el_menu_muestra_las_solicitudes_pendientes(self):
        crear_cita(self.beto, self.luis, '2026-12-14 09:00')  # otra pendiente
        crear_cita(self.ana, self.luis, '2026-11-23 09:00')   # pasada: no cuenta
        crear_cita(self.ana, self.luis, '2026-12-14 10:00', Cita.Estado.RECHAZADA)
        crear_cita(self.ana, self.marta, '2026-12-14 11:00')  # de otro especialista
        for ruta in ('mi_perfil', 'mi_agenda', 'citas_especialista', 'mi_cuenta'):
            with self.subTest(ruta=ruta):
                html = self.client.get(reverse(ruta)).content.decode()
                self.assertEqual(self.menu_citas(html), 'Citas (2)')

    def test_sin_pendientes_el_menu_dice_solo_citas(self):
        self.accion(self.solicitada, 'confirmar')
        html = self.client.get(reverse('mi_perfil')).content.decode()
        self.assertEqual(self.menu_citas(html), 'Citas')

    def test_mi_agenda_ya_no_tiene_las_citas(self):
        respuesta = self.client.get(reverse('mi_agenda'))
        self.assertNotContains(respuesta, f'id="cita-{self.solicitada.pk}"')
        self.assertNotContains(respuesta, 'responder_cita')
        self.assertNotContains(respuesta, '/confirmar/')
        self.assertContains(respuesta, f'href="{self.url_agenda}">Ver mis citas</a>')

    def test_muestra_solicitudes_y_confirmadas_con_botones(self):
        html = self.client.get(self.url_agenda).content.decode()
        citas = html.split('<h1>Citas</h1>')[1]
        self.assertIn('<h2 class="subtitulo">Solicitudes pendientes</h2>', citas)
        pendientes, confirmadas = citas.split('<h2 class="subtitulo">Próximas confirmadas</h2>')
        self.assertIn('Ana López', pendientes)
        self.assertIn('lunes 30 de noviembre, 9:00', pendientes)
        for accion in ('confirmar', 'rechazar'):
            url = reverse('responder_cita', args=[self.solicitada.pk, accion])
            self.assertIn(f'action="{url}"', pendientes)
        self.assertIn('Beto Ríos', confirmadas)
        url = reverse('responder_cita', args=[self.confirmada.pk, 'cancelar'])
        self.assertIn(f'action="{url}"', confirmadas)
        self.assertNotIn('/confirmar/', confirmadas)
        self.assertEqual(citas.count('name="csrfmiddlewaretoken"'), 3)

    def test_del_paciente_solo_el_nombre(self):
        html = self.client.get(self.url_agenda).content.decode()
        for dato in ('ana@correo-privado.example', '55 1111 2222', '>ana<',
                     'beto@correo-privado.example'):
            self.assertNotIn(dato, html)

    def test_solo_ve_las_suyas(self):
        html = self.client.get(self.url_agenda).content.decode()
        self.assertNotIn(f'id="cita-{self.de_marta.pk}"', html)

    def test_no_muestra_citas_pasadas_ni_rechazadas(self):
        pasada = crear_cita(self.ana, self.luis, '2026-11-23 09:00')
        rechazada = crear_cita(self.ana, self.luis, '2026-12-14 09:00', Cita.Estado.RECHAZADA)
        html = self.client.get(self.url_agenda).content.decode()
        self.assertNotIn(f'id="cita-{pasada.pk}"', html)
        self.assertNotIn(f'id="cita-{rechazada.pk}"', html)

    def test_confirmar(self):
        respuesta = self.accion(self.solicitada, 'confirmar')
        self.assertRedirects(respuesta, self.url_agenda, fetch_redirect_response=False)
        self.solicitada.refresh_from_db()
        self.assertEqual(self.solicitada.estado, Cita.Estado.CONFIRMADA)
        self.assertContains(
            self.client.get(self.url_agenda),
            'Confirmaste la cita con Ana López del lunes 30 de noviembre a las 9:00.')

    def test_rechazar(self):
        respuesta = self.accion(self.solicitada, 'rechazar')
        self.assertRedirects(respuesta, self.url_agenda, fetch_redirect_response=False)
        self.solicitada.refresh_from_db()
        self.assertEqual(self.solicitada.estado, Cita.Estado.RECHAZADA)

    def test_cancelar_una_confirmada(self):
        respuesta = self.accion(self.confirmada, 'cancelar')
        self.assertRedirects(respuesta, self.url_agenda, fetch_redirect_response=False)
        self.confirmada.refresh_from_db()
        self.assertEqual(self.confirmada.estado, Cita.Estado.CANCELADA)

    def test_no_confirma_una_cita_pasada(self):
        pasada = crear_cita(self.ana, self.luis, '2026-11-23 09:00')  # hoy a las 9:00 (ya pasó)
        for accion in ('confirmar', 'rechazar', 'cancelar'):
            with self.subTest(accion=accion):
                self.accion(pasada, accion)
                pasada.refresh_from_db()
                self.assertEqual(pasada.estado, Cita.Estado.SOLICITADA)
        self.assertContains(self.client.get(self.url_agenda), 'Esta cita ya no se puede')

    def test_no_confirma_ni_rechaza_si_ya_no_esta_solicitada(self):
        cancelada = crear_cita(self.ana, self.luis, '2026-12-14 09:00', Cita.Estado.CANCELADA)
        for cita, antes in ((self.confirmada, Cita.Estado.CONFIRMADA),
                            (cancelada, Cita.Estado.CANCELADA)):
            for accion in ('confirmar', 'rechazar'):
                with self.subTest(estado=antes, accion=accion):
                    self.accion(cita, accion)
                    cita.refresh_from_db()
                    self.assertEqual(cita.estado, antes)
        # Una cancelada tampoco se "vuelve a cancelar"
        self.accion(cancelada, 'cancelar')
        self.assertContains(self.client.get(self.url_agenda), 'Esta cita ya no se puede cancelar.')

    def test_la_cita_de_otro_especialista_da_404(self):
        for accion in ('confirmar', 'rechazar', 'cancelar'):
            with self.subTest(accion=accion):
                self.assertEqual(self.accion(self.de_marta, accion).status_code, 404)
        self.de_marta.refresh_from_db()
        self.assertEqual(self.de_marta.estado, Cita.Estado.SOLICITADA)

    def test_accion_desconocida_da_404(self):
        for accion in ('completada', 'borrar', 'CONFIRMAR'):
            with self.subTest(accion=accion):
                self.assertEqual(self.accion(self.solicitada, accion).status_code, 404)
        self.solicitada.refresh_from_db()
        self.assertEqual(self.solicitada.estado, Cita.Estado.SOLICITADA)

    def test_solo_el_especialista_por_post_y_con_sesion(self):
        url = reverse('responder_cita', args=[self.solicitada.pk, 'confirmar'])
        self.assertEqual(self.client.get(url).status_code, 405)
        # El paciente dueño de la cita no puede confirmarla él mismo
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.client.post(url), f"{reverse('entrar')}?next={self.url_agenda}",
                             fetch_redirect_response=False)
        self.solicitada.refresh_from_db()
        self.assertEqual(self.solicitada.estado, Cita.Estado.SOLICITADA)

    def test_sin_token_csrf_no_cambia_nada(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.luis.usuario)
        url = reverse('responder_cita', args=[self.solicitada.pk, 'confirmar'])
        self.assertEqual(cliente.post(url).status_code, 403)
        self.solicitada.refresh_from_db()
        self.assertEqual(self.solicitada.estado, Cita.Estado.SOLICITADA)

    def test_el_paciente_ve_el_cambio_en_mis_citas(self):
        self.accion(self.solicitada, 'confirmar')
        self.client.force_login(self.ana)
        self.assertContains(self.client.get(reverse('mis_citas')),
                            '<span aria-hidden="true">✓</span> Confirmada')


class CitaAdminTests(CitasBase):
    """En el panel de administración las citas son de solo lectura."""

    def setUp(self):
        super().setUp()
        self.cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.client.force_login(
            Usuario.objects.create_superuser('jefe', 'j@example.com', CONTRASENA))

    def test_lista_y_detalle_en_modo_lectura(self):
        self.assertEqual(self.client.get(reverse('admin:usuarios_cita_changelist')).status_code,
                         200)
        detalle = reverse('admin:usuarios_cita_change', args=[self.cita.pk])
        respuesta = self.client.get(detalle)
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'name="_save"')
        self.assertNotContains(respuesta, 'name="estado"')
        self.client.post(detalle, {'estado': Cita.Estado.CONFIRMADA})
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.estado, Cita.Estado.SOLICITADA)

    def test_no_se_agregan_ni_se_borran_desde_el_panel(self):
        self.assertEqual(self.client.get(reverse('admin:usuarios_cita_add')).status_code, 403)
        borrar = reverse('admin:usuarios_cita_delete', args=[self.cita.pk])
        self.assertEqual(self.client.post(borrar, {'post': 'yes'}).status_code, 403)
        self.assertTrue(Cita.objects.filter(pk=self.cita.pk).exists())

    def test_eliminar_la_cuenta_borra_sus_citas(self):
        borrar = reverse('admin:usuarios_usuario_delete', args=[self.ana.pk])
        self.client.post(borrar, {'post': 'yes'})
        self.assertFalse(Usuario.objects.filter(pk=self.ana.pk).exists())
        self.assertFalse(Cita.objects.exists())


class DatosEjemploCitasTests(TestCase):
    """datos_ejemplo: citas de ejemplo_ana con estados variados: 4 futuras y 2 de
    ayer o antier (una confirmada y una completada)."""

    @override_settings(DEBUG=True)
    def test_citas_de_ana(self):
        from io import StringIO
        from django.core.management import call_command
        for _ in range(2):  # correrlo dos veces no duplica
            call_command('datos_ejemplo', stdout=StringIO())
        citas = Cita.objects.filter(paciente__username='ejemplo_ana')
        ahora = timezone.now()
        futuras = citas.filter(fecha_hora__gt=ahora)
        pasadas = citas.filter(fecha_hora__lte=ahora)
        self.assertEqual(sorted(futuras.values_list('estado', flat=True)),
                         sorted([Cita.Estado.SOLICITADA, Cita.Estado.CONFIRMADA,
                                 Cita.Estado.RECHAZADA, Cita.Estado.CANCELADA]))
        self.assertEqual(sorted(pasadas.values_list('estado', flat=True)),
                         sorted([Cita.Estado.CONFIRMADA, Cita.Estado.COMPLETADA]))
        hoy = timezone.localdate()
        for cita in pasadas:
            with self.subTest(estado=cita.estado):
                dia = timezone.localtime(cita.fecha_hora).date()
                self.assertIn(dia, (hoy - timedelta(days=1), hoy - timedelta(days=2)))
        for cita in citas:
            with self.subTest(estado=cita.estado, fecha=cita.fecha_hora):
                self.assertEqual(cita.especialista.rol, Usuario.Rol.DOCTOR)
        # La confirmada de ayer o antier aparece en "Por marcar como completadas"
        confirmada = pasadas.get(estado=Cita.Estado.CONFIRMADA)
        self.client.force_login(confirmada.especialista)
        self.assertContains(self.client.get(reverse('citas_especialista')),
                            f'id="cita-{confirmada.pk}"')


# ===== Reprogramar y completar citas (RF-08, CU-10) =====

AVISO_NO_DISPONIBLE = 'Ese horario ya no está disponible, elige otro.'
AVISO_MISMA_HORA = 'Esa ya es la hora de la cita. Elige otra.'
AVISO_NO_REPROGRAMABLE = 'Esta cita ya no se puede reprogramar'


def seccion_de(html, titulo):
    """Solo el HTML de una sección (entre su <h2> y el siguiente)."""
    despues = html.split(f'<h2 class="subtitulo">{titulo}</h2>')[1]
    return despues.split('<h2 class="subtitulo">')[0]


class ReprogramarBase(CitasBase):
    """Además de lo de CitasBase: Marta también atiende los lunes de 9:00 a 13:00."""

    ruta_calendario = ''
    ruta_confirmar = ''

    def setUp(self):
        super().setUp()
        self.marta = crear_especialista('marta', 'Marta', 'Ruiz')
        agregar_horario(self.marta, LUNES, '09:00', '13:00')

    def url_cal(self, cita):
        return reverse(self.ruta_calendario, args=[cita.pk])

    def url_conf(self, cita):
        return reverse(self.ruta_confirmar, args=[cita.pk])

    def ver_cambio(self, cita, fecha='2026-12-07', hora='10:00'):
        """Pantalla "Antes / Ahora" (GET)."""
        return self.client.get(self.url_conf(cita), {'fecha': fecha, 'hora': hora})

    def cambiar(self, cita, fecha='2026-12-07', hora='10:00'):
        """Botón "Confirmar cambio" (POST)."""
        return self.client.post(self.url_conf(cita), {'fecha': fecha, 'hora': hora})

    def sin_cambios(self, cita, cuando, estado):
        cita.refresh_from_db()
        self.assertEqual(cita.fecha_hora, en_mexico(cuando))
        self.assertEqual(cita.estado, estado)
        self.assertIsNone(cita.fecha_hora_anterior)
        self.assertEqual(cita.reprogramada_por, '')


class ReprogramarPacienteTests(ReprogramarBase):
    """El paciente reprograma desde Mis citas: queda "solicitada"."""

    ruta_calendario = 'reprogramar_cita'
    ruta_confirmar = 'reprogramar_cita_confirmar'

    def setUp(self):
        super().setUp()
        self.cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)
        self.client.force_login(self.ana)

    def test_rutas(self):
        self.assertEqual(self.url_cal(self.cita), f'/mis-citas/{self.cita.pk}/reprogramar/')
        self.assertEqual(self.url_conf(self.cita),
                         f'/mis-citas/{self.cita.pk}/reprogramar/confirmar/')

    def test_boton_reprogramar_solo_en_futuras_solicitadas_o_confirmadas(self):
        solicitada = crear_cita(self.ana, self.marta, '2026-12-07 09:00')
        otras = [crear_cita(self.ana, self.luis, cuando, estado) for cuando, estado in (
            ('2026-12-14 09:00', Cita.Estado.RECHAZADA),
            ('2026-12-14 10:00', Cita.Estado.CANCELADA),
            ('2026-11-16 09:00', Cita.Estado.CONFIRMADA),   # pasada
            ('2026-11-09 09:00', Cita.Estado.COMPLETADA))]
        html = self.client.get(reverse('mis_citas')).content.decode()
        for cita in (self.cita, solicitada):
            self.assertIn(f'<a class="boton-chico" href="{self.url_cal(cita)}">Reprogramar</a>',
                          html)
        for cita in otras:
            with self.subTest(estado=cita.estado, fecha=cita.fecha_hora):
                self.assertNotIn(self.url_cal(cita), html)

    def test_reprogramar_y_cancelar_en_la_misma_fila(self):
        html = self.client.get(reverse('mis_citas')).content.decode()
        tarjeta = html.split(f'id="cita-{self.cita.pk}"')[1].split('</li>')[0]
        fila = tarjeta.split('<div class="cita-botones">')[1]
        self.assertIn('>Reprogramar</a>', fila)
        self.assertIn('<summary class="boton-chico">Cancelar cita</summary>', fila)
        self.assertLess(fila.index('>Reprogramar</a>'), fila.index('Cancelar cita'))

    def test_calendario_en_modo_reprogramar(self):
        respuesta = self.client.get(self.url_cal(self.cita))
        self.assertTemplateUsed(respuesta, 'usuarios/agendar_cita.html')
        self.assertTemplateUsed(respuesta, 'base.html')
        self.assertContains(respuesta, '<h1>Reprogramar cita</h1>')
        self.assertContains(respuesta, 'Tu cita es el <strong>lunes 30 de noviembre</strong>')
        self.assertContains(respuesta, 'a las <strong>9:00</strong>')
        self.assertContains(respuesta, 'Luis Pérez')  # el mismo especialista
        html = respuesta.content.decode()
        # Cada hora lleva a "Antes / Ahora" de ESTA cita
        self.assertIn(f'href="{self.url_conf(self.cita)}?fecha=2026-12-07&amp;hora=10:00"', html)
        # La hora que ya tiene no se ofrece; las demás de ese día sí
        self.assertNotIn('fecha=2026-11-30&amp;hora=09:00', html)
        self.assertIn('fecha=2026-11-30&amp;hora=10:00', html)
        # Regresar lleva a Mis citas
        self.assertIn(f'class="boton-regresar" href="{reverse("mis_citas")}"', html)

    def test_la_propia_cita_no_tapa_horas_para_si_misma(self):
        """Una cita encimada a las 9:30 tapa las 9:00 y las 10:00 para los demás,
        pero no para ella misma."""
        self.cita.fecha_hora = en_mexico('2026-11-30 09:30')
        self.cita.save()
        self.assertEqual(self.horas_libres(), [h('11:00'), h('12:00')])
        html = self.client.get(self.url_cal(self.cita)).content.decode()
        self.assertIn('fecha=2026-11-30&amp;hora=09:00', html)
        self.assertIn('fecha=2026-11-30&amp;hora=10:00', html)
        self.assertRedirects(self.cambiar(self.cita, '2026-11-30', '09:00'),
                             reverse('mis_citas'), fetch_redirect_response=False)
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.fecha_hora, en_mexico('2026-11-30 09:00'))

    def test_confirmacion_con_antes_y_ahora(self):
        respuesta = self.ver_cambio(self.cita)
        self.assertTemplateUsed(respuesta, 'usuarios/confirmar_reprogramar.html')
        self.assertTemplateUsed(respuesta, 'base.html')
        html = respuesta.content.decode()
        self.assertIn('<dt>Antes</dt><dd class="cita-dia">lunes 30 de noviembre, 9:00</dd>', html)
        self.assertIn('<dt>Ahora</dt><dd class="cita-dia">lunes 7 de diciembre, 10:00', html)
        self.assertIn(f'action="{self.url_conf(self.cita)}"', html)
        self.assertIn('name="csrfmiddlewaretoken"', html)
        self.assertIn('>Confirmar cambio</button>', html)
        self.assertIn(f'href="{reverse("mis_citas")}">Cancelar</a>', html)
        # Ver la confirmación no cambia nada
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_reprogramar_queda_solicitada(self):
        respuesta = self.cambiar(self.cita)
        self.assertRedirects(respuesta, reverse('mis_citas'), fetch_redirect_response=False)
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.fecha_hora, en_mexico('2026-12-07 10:00'))
        self.assertEqual(self.cita.estado, Cita.Estado.SOLICITADA)
        self.assertEqual(self.cita.fecha_hora_anterior, en_mexico('2026-11-30 09:00'))
        self.assertEqual(self.cita.reprogramada_por, Cita.ReprogramadaPor.PACIENTE)
        self.assertEqual(Cita.objects.count(), 1)  # la misma cita, no una nueva
        self.assertContains(self.client.get(reverse('mis_citas')),
                            'Cambiaste tu cita al lunes 7 de diciembre a las 10:00. Queda '
                            'solicitada hasta que el especialista la confirme.')

    def test_libera_la_hora_vieja(self):
        self.assertNotIn(h('09:00'), self.horas_libres())
        self.cambiar(self.cita)
        self.assertIn(h('09:00'), self.horas_libres())
        self.assertNotIn(h('10:00'), self.horas_libres(date(2026, 12, 7)))
        # Y otra persona ya puede pedir la hora vieja
        self.client.force_login(self.beto)
        self.assertRedirects(self.confirmar(), reverse('mis_citas'),
                             fetch_redirect_response=False)

    def test_la_cita_de_otro_da_404(self):
        de_beto = crear_cita(self.beto, self.luis, '2026-12-14 09:00')
        for respuesta in (self.client.get(self.url_cal(de_beto)), self.ver_cambio(de_beto),
                          self.cambiar(de_beto)):
            self.assertEqual(respuesta.status_code, 404)
        self.assertEqual(self.client.get(reverse('reprogramar_cita', args=[99999])).status_code,
                         404)
        self.sin_cambios(de_beto, '2026-12-14 09:00', Cita.Estado.SOLICITADA)

    def test_no_reprograma_pasadas_rechazadas_canceladas_ni_completadas(self):
        for cuando, estado in (('2026-11-23 09:00', Cita.Estado.CONFIRMADA),  # hoy, ya empezó
                               ('2026-11-16 09:00', Cita.Estado.SOLICITADA),
                               ('2026-12-14 09:00', Cita.Estado.RECHAZADA),
                               ('2026-12-14 10:00', Cita.Estado.CANCELADA),
                               ('2026-11-16 10:00', Cita.Estado.COMPLETADA)):
            with self.subTest(estado=estado, cuando=cuando):
                cita = crear_cita(self.ana, self.marta, cuando, estado)
                for respuesta in (self.client.get(self.url_cal(cita)), self.ver_cambio(cita),
                                  self.cambiar(cita)):
                    self.assertRedirects(respuesta, reverse('mis_citas'),
                                         fetch_redirect_response=False)
                self.sin_cambios(cita, cuando, estado)
        self.assertContains(self.client.get(reverse('mis_citas')), AVISO_NO_REPROGRAMABLE)

    def test_nueva_hora_ocupada(self):
        crear_cita(self.beto, self.luis, '2026-12-07 10:00')
        for respuesta in (self.ver_cambio(self.cita), self.cambiar(self.cita)):
            self.assertRedirects(respuesta, self.url_cal(self.cita),
                                 fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url_cal(self.cita)), AVISO_NO_DISPONIBLE)
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_nueva_hora_fuera_de_rango_o_mal_escrita(self):
        for fecha, hora in (('2027-01-04', '09:00'),   # después de los 28 días
                            ('2026-11-23', '09:00'),   # hoy, ya pasó
                            ('2026-11-16', '09:00'),   # día pasado
                            ('2026-12-07', '15:00'),   # no atiende a esa hora
                            ('2026-12-08', '09:00'),   # martes: no atiende
                            ('2026-12-07', '09:30'),   # no es un bloque del calendario
                            ('2026-12-7', '9:00'), ('', ''), ('2026-12-07', 'x')):
            with self.subTest(fecha=fecha, hora=hora):
                self.assertRedirects(self.cambiar(self.cita, fecha, hora),
                                     self.url_cal(self.cita), fetch_redirect_response=False)
                self.assertRedirects(self.ver_cambio(self.cita, fecha, hora),
                                     self.url_cal(self.cita), fetch_redirect_response=False)
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_la_misma_hora_no_es_un_cambio(self):
        self.assertRedirects(self.cambiar(self.cita, '2026-11-30', '09:00'),
                             self.url_cal(self.cita), fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url_cal(self.cita)), AVISO_MISMA_HORA)
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_no_queda_con_dos_citas_a_la_misma_hora(self):
        crear_cita(self.ana, self.marta, '2026-12-07 10:00')
        for respuesta in (self.ver_cambio(self.cita), self.cambiar(self.cita)):
            self.assertRedirects(respuesta, self.url_cal(self.cita),
                                 fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url_cal(self.cita)),
                            'Ya tienes otra cita a esa hora.')
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_limites_sin_contar_la_propia_cita(self):
        """Ya tiene UNA cita con Luis (esta misma) y, con ella, 3 pendientes: al
        reprogramarla siguen siendo 3, así que sí puede."""
        otros = [crear_especialista(u, n, 'Mora') for u, n in (('sofia', 'Sofía'),
                                                               ('diego', 'Diego'))]
        self.cita.estado = Cita.Estado.SOLICITADA
        self.cita.save()
        crear_cita(self.ana, otros[0], '2026-12-14 09:00')
        crear_cita(self.ana, otros[1], '2026-12-14 10:00')
        self.assertRedirects(self.cambiar(self.cita), reverse('mis_citas'),
                             fetch_redirect_response=False)
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.fecha_hora, en_mexico('2026-12-07 10:00'))

    def test_limite_de_pendientes_al_pasar_de_confirmada_a_solicitada(self):
        """Si ya tiene 3 pendientes con otros, su cita confirmada no puede volver a
        "solicitada" (serían 4)."""
        for usuario, nombre, cuando in (('sofia', 'Sofía', '2026-12-14 09:00'),
                                        ('diego', 'Diego', '2026-12-14 10:00'),
                                        ('pepe', 'Pepe', '2026-12-14 11:00')):
            crear_cita(self.ana, crear_especialista(usuario, nombre, 'Mora'), cuando)
        self.assertRedirects(self.cambiar(self.cita), self.url_cal(self.cita),
                             fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url_cal(self.cita)),
                            'Tienes 3 solicitudes pendientes')
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_limite_de_una_cita_con_el_especialista_sin_contar_la_propia(self):
        crear_cita(self.ana, self.luis, '2026-12-14 09:00')  # OTRA cita futura con Luis
        self.assertRedirects(self.cambiar(self.cita), self.url_cal(self.cita),
                             fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url_cal(self.cita)),
                            'Ya tienes una cita con este especialista.')
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_solo_el_paciente_con_sesion(self):
        self.client.logout()
        entrar = f"{reverse('entrar')}?next="
        url_cal = self.url_cal(self.cita)
        self.assertRedirects(self.client.get(url_cal), entrar + url_cal,
                             fetch_redirect_response=False)
        # Con POST, después de entrar regresa al calendario de la cita
        self.assertRedirects(self.cambiar(self.cita), entrar + url_cal,
                             fetch_redirect_response=False)
        # El especialista no usa estas pantallas (tiene las suyas)
        self.client.force_login(self.luis.usuario)
        for respuesta in (self.client.get(url_cal), self.ver_cambio(self.cita),
                          self.cambiar(self.cita)):
            self.assertEqual(respuesta.status_code, 403)
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_sin_token_csrf_no_cambia_nada(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.ana)
        respuesta = cliente.post(self.url_conf(self.cita), {'fecha': '2026-12-07',
                                                            'hora': '10:00'})
        self.assertEqual(respuesta.status_code, 403)
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_reprogramada_por_el_especialista_se_ve_y_se_puede_volver_a_cambiar(self):
        Cita.objects.filter(pk=self.cita.pk).update(
            fecha_hora_anterior=en_mexico('2026-11-23 12:00'),
            reprogramada_por=Cita.ReprogramadaPor.ESPECIALISTA)
        html = self.client.get(reverse('mis_citas')).content.decode()
        tarjeta = html.split(f'id="cita-{self.cita.pk}"')[1].split('</li>')[0]
        self.assertIn('Reprogramada por el especialista (antes: lunes 23 de noviembre, 12:00)',
                      tarjeta)
        self.assertIn(f'href="{self.url_cal(self.cita)}">Reprogramar</a>', tarjeta)
        self.assertIn(f'action="{reverse("cancelar_cita", args=[self.cita.pk])}"', tarjeta)

    def test_reprogramada_por_el_paciente_no_dice_por_el_especialista(self):
        self.cambiar(self.cita)
        self.assertNotContains(self.client.get(reverse('mis_citas')), 'Reprogramada por')

    def test_si_el_especialista_ya_no_es_publico(self):
        PerfilEspecialista.objects.filter(pk=self.luis.pk).update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.assertNotContains(self.client.get(reverse('mis_citas')), self.url_cal(self.cita))
        for respuesta in (self.client.get(self.url_cal(self.cita)), self.cambiar(self.cita)):
            self.assertRedirects(respuesta, reverse('mis_citas'), fetch_redirect_response=False)
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_se_revisa_dentro_de_la_transaccion(self):
        """Aunque el resumen (GET) diga que sí, al guardar se revisa otra vez, ya con
        las cuentas apartadas: si la hora se ocupó, no cambia nada."""
        from django.db import connection
        from .citas import HorarioNoDisponible, reprogramar, revisar_reprogramar
        afuera = len(connection.atomic_blocks)
        profundidad = []

        def revisar(*args):
            profundidad.append(len(connection.atomic_blocks))
            return revisar_reprogramar(*args)

        crear_cita(self.beto, self.luis, '2026-12-07 10:00')
        with mock.patch('usuarios.citas.revisar_reprogramar', side_effect=revisar):
            with self.assertRaises(HorarioNoDisponible):
                reprogramar(self.cita, date(2026, 12, 7), h('10:00'),
                            Cita.ReprogramadaPor.PACIENTE)
        self.assertGreater(profundidad[0], afuera)
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)

    def test_la_base_tampoco_deja_dos_citas_a_la_misma_hora(self):
        """Si la revisión se saltara, la restricción única de la tabla lo detiene."""
        from .citas import HorarioNoDisponible, reprogramar
        crear_cita(self.beto, self.luis, '2026-12-07 10:00')
        with mock.patch('usuarios.citas.revisar_reprogramar',
                        return_value=en_mexico('2026-12-07 10:00')):
            with self.assertRaises(HorarioNoDisponible):
                reprogramar(self.cita, date(2026, 12, 7), h('10:00'),
                            Cita.ReprogramadaPor.PACIENTE)
        self.sin_cambios(self.cita, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)


class ReprogramarEspecialistaTests(ReprogramarBase):
    """El especialista reprograma desde su pestaña Citas: queda "confirmada"."""

    ruta_calendario = 'reprogramar_cita_especialista'
    ruta_confirmar = 'reprogramar_cita_especialista_confirmar'

    def setUp(self):
        super().setUp()
        self.solicitada = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.confirmada = crear_cita(self.beto, self.luis, '2026-12-07 10:00',
                                     Cita.Estado.CONFIRMADA)
        self.de_marta = crear_cita(self.beto, self.marta, '2026-11-30 09:00')
        self.client.force_login(self.luis.usuario)

    def test_rutas(self):
        self.assertEqual(self.url_cal(self.solicitada),
                         f'/citas/{self.solicitada.pk}/reprogramar/')
        self.assertEqual(self.url_conf(self.solicitada),
                         f'/citas/{self.solicitada.pk}/reprogramar/confirmar/')

    def test_boton_en_pendientes_y_confirmadas(self):
        html = self.client.get(reverse('citas_especialista')).content.decode()
        pendientes = seccion_de(html, 'Solicitudes pendientes')
        confirmadas = seccion_de(html, 'Próximas confirmadas')
        self.assertIn(f'href="{self.url_cal(self.solicitada)}"', pendientes)
        self.assertIn(f'href="{self.url_cal(self.confirmada)}"', confirmadas)

    def test_calendario_de_su_propio_horario(self):
        respuesta = self.client.get(self.url_cal(self.solicitada))
        self.assertTemplateUsed(respuesta, 'usuarios/reprogramar_especialista.html')
        self.assertTemplateUsed(respuesta, 'base.html')
        html = respuesta.content.decode()
        self.assertIn('<h1>Reprogramar cita</h1>', html)
        self.assertIn('Cita de <strong>Ana López</strong>', html)
        self.assertIn('Ahora es el <strong>lunes 30 de noviembre</strong>', html)
        conf = self.url_conf(self.solicitada)
        self.assertIn(f'href="{conf}?fecha=2026-12-07&amp;hora=09:00"', html)
        self.assertNotIn('fecha=2026-11-30&amp;hora=09:00', html)  # la hora que ya tiene
        self.assertNotIn('fecha=2026-12-07&amp;hora=10:00', html)  # ocupada por Beto
        self.assertNotIn('fecha=2026-12-21', html)                 # fuera de los 28 días
        self.assertIn(f'class="boton-regresar" href="{reverse("citas_especialista")}"', html)
        for dato in ('ana@correo-privado.example', '55 1111 2222', 'Beto'):
            self.assertNotIn(dato, html)

    def test_confirmacion_con_antes_y_ahora(self):
        html = self.ver_cambio(self.solicitada, hora='09:00').content.decode()
        self.assertIn('<dt>Paciente</dt><dd>Ana López</dd>', html)
        self.assertIn('<dt>Antes</dt><dd class="cita-dia">lunes 30 de noviembre, 9:00</dd>', html)
        self.assertIn('<dt>Ahora</dt><dd class="cita-dia">lunes 7 de diciembre, 9:00', html)
        self.assertIn('>Confirmar cambio</button>', html)
        self.assertIn('name="csrfmiddlewaretoken"', html)
        self.assertIn(f'href="{reverse("citas_especialista")}">Cancelar</a>', html)

    def test_reprogramar_queda_confirmada(self):
        respuesta = self.cambiar(self.solicitada, hora='09:00')
        self.assertRedirects(respuesta, reverse('citas_especialista'),
                             fetch_redirect_response=False)
        self.solicitada.refresh_from_db()
        self.assertEqual(self.solicitada.fecha_hora, en_mexico('2026-12-07 09:00'))
        self.assertEqual(self.solicitada.estado, Cita.Estado.CONFIRMADA)
        self.assertEqual(self.solicitada.fecha_hora_anterior, en_mexico('2026-11-30 09:00'))
        self.assertEqual(self.solicitada.reprogramada_por, Cita.ReprogramadaPor.ESPECIALISTA)
        self.assertContains(self.client.get(reverse('citas_especialista')),
                            'Cambiaste la cita de Ana López al lunes 7 de diciembre a las 9:00.')
        # Libera la hora vieja
        self.assertIn(h('09:00'), self.horas_libres())

    def test_tambien_una_confirmada(self):
        self.cambiar(self.confirmada, '2026-12-14', '11:00')
        self.confirmada.refresh_from_db()
        self.assertEqual(self.confirmada.fecha_hora, en_mexico('2026-12-14 11:00'))
        self.assertEqual(self.confirmada.estado, Cita.Estado.CONFIRMADA)
        self.assertIn(h('10:00'), self.horas_libres(date(2026, 12, 7)))

    def test_el_paciente_lo_ve_en_mis_citas(self):
        self.cambiar(self.solicitada, hora='09:00')
        self.client.force_login(self.ana)
        html = self.client.get(reverse('mis_citas')).content.decode()
        tarjeta = html.split(f'id="cita-{self.solicitada.pk}"')[1].split('</li>')[0]
        self.assertIn('Reprogramada por el especialista (antes: lunes 30 de noviembre, 9:00)',
                      tarjeta)
        self.assertIn('<span aria-hidden="true">✓</span> Confirmada', tarjeta)
        self.assertIn('>Reprogramar</a>', tarjeta)
        self.assertIn('Cancelar cita', tarjeta)

    def test_reprogramada_por_el_paciente_se_ve_en_pendientes(self):
        self.client.force_login(self.ana)
        self.client.post(reverse('reprogramar_cita_confirmar', args=[self.solicitada.pk]),
                         {'fecha': '2026-12-14', 'hora': '09:00'})
        self.client.force_login(self.luis.usuario)
        html = self.client.get(reverse('citas_especialista')).content.decode()
        pendientes = seccion_de(html, 'Solicitudes pendientes')
        self.assertIn('Reprogramada por el paciente (antes: lunes 30 de noviembre, 9:00)',
                      pendientes)
        self.assertIn('lunes 14 de diciembre, 9:00', pendientes)

    def test_la_cita_de_otro_especialista_da_404(self):
        for respuesta in (self.client.get(self.url_cal(self.de_marta)),
                          self.ver_cambio(self.de_marta, hora='09:00'),
                          self.cambiar(self.de_marta, hora='09:00')):
            self.assertEqual(respuesta.status_code, 404)
        self.sin_cambios(self.de_marta, '2026-11-30 09:00', Cita.Estado.SOLICITADA)

    def test_no_reprograma_pasadas_rechazadas_canceladas_ni_completadas(self):
        for cuando, estado in (('2026-11-23 09:00', Cita.Estado.CONFIRMADA),
                               ('2026-12-14 09:00', Cita.Estado.RECHAZADA),
                               ('2026-12-14 10:00', Cita.Estado.CANCELADA),
                               ('2026-11-16 10:00', Cita.Estado.COMPLETADA)):
            with self.subTest(estado=estado, cuando=cuando):
                cita = crear_cita(self.ana, self.luis, cuando, estado)
                for respuesta in (self.client.get(self.url_cal(cita)),
                                  self.cambiar(cita, hora='09:00')):
                    self.assertRedirects(respuesta, reverse('citas_especialista'),
                                         fetch_redirect_response=False)
                self.sin_cambios(cita, cuando, estado)

    def test_nueva_hora_ocupada_o_fuera_de_rango(self):
        for fecha, hora in (('2026-12-07', '10:00'),   # cita de Beto
                            ('2027-01-04', '09:00'),   # después de los 28 días
                            ('2026-11-23', '09:00'),   # ya pasó
                            ('2026-12-07', '15:00')):  # no atiende
            with self.subTest(fecha=fecha, hora=hora):
                self.assertRedirects(self.cambiar(self.solicitada, fecha, hora),
                                     self.url_cal(self.solicitada),
                                     fetch_redirect_response=False)
        self.sin_cambios(self.solicitada, '2026-11-30 09:00', Cita.Estado.SOLICITADA)

    def test_el_paciente_no_queda_con_dos_citas_a_la_misma_hora(self):
        crear_cita(self.ana, self.marta, '2026-12-07 09:00')
        self.assertRedirects(self.cambiar(self.solicitada, hora='09:00'),
                             self.url_cal(self.solicitada), fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url_cal(self.solicitada)),
                            'El paciente ya tiene otra cita a esa hora.')
        self.sin_cambios(self.solicitada, '2026-11-30 09:00', Cita.Estado.SOLICITADA)

    def test_los_limites_del_paciente_no_aplican(self):
        # Ana ya tiene otra cita con Luis y 3 solicitudes pendientes más
        crear_cita(self.ana, self.luis, '2026-12-14 12:00')
        for usuario, nombre, cuando in (('sofia', 'Sofía', '2026-12-14 09:00'),
                                        ('diego', 'Diego', '2026-12-14 10:00'),
                                        ('pepe', 'Pepe', '2026-12-14 11:00')):
            crear_cita(self.ana, crear_especialista(usuario, nombre, 'Mora'), cuando)
        self.assertRedirects(self.cambiar(self.solicitada, hora='09:00'),
                             reverse('citas_especialista'), fetch_redirect_response=False)
        self.solicitada.refresh_from_db()
        self.assertEqual(self.solicitada.fecha_hora, en_mexico('2026-12-07 09:00'))

    def test_solo_el_especialista_con_sesion(self):
        url_cal = self.url_cal(self.solicitada)
        # La paciente dueña de la cita usa SUS pantallas, no estas
        self.client.force_login(self.ana)
        for respuesta in (self.client.get(url_cal), self.cambiar(self.solicitada, hora='09:00')):
            self.assertEqual(respuesta.status_code, 403)
        self.client.logout()
        entrar = f"{reverse('entrar')}?next={url_cal}"
        self.assertRedirects(self.client.get(url_cal), entrar, fetch_redirect_response=False)
        self.assertRedirects(self.cambiar(self.solicitada, hora='09:00'), entrar,
                             fetch_redirect_response=False)
        self.sin_cambios(self.solicitada, '2026-11-30 09:00', Cita.Estado.SOLICITADA)

    def test_sin_token_csrf_no_cambia_nada(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.luis.usuario)
        respuesta = cliente.post(self.url_conf(self.solicitada),
                                 {'fecha': '2026-12-07', 'hora': '09:00'})
        self.assertEqual(respuesta.status_code, 403)
        self.sin_cambios(self.solicitada, '2026-11-30 09:00', Cita.Estado.SOLICITADA)

    def test_la_ruta_no_choca_con_los_botones(self):
        """/citas/<n>/reprogramar/ es la pantalla del calendario, no una "acción" de
        responder_cita: con GET se ve la página (y no un error 405)."""
        self.assertEqual(self.client.get(self.url_cal(self.solicitada)).status_code, 200)


class CompletarCitaTests(CitasBase):
    """"Por marcar como completadas": confirmadas cuya hora ya terminó.
    "Ahora" es el lunes 23 de nov. a las 10:30."""

    def setUp(self):
        super().setUp()
        self.marta = crear_especialista('marta', 'Marta', 'Ruiz')
        self.pasada = crear_cita(self.ana, self.luis, '2026-11-16 09:00', Cita.Estado.CONFIRMADA)
        self.de_hoy = crear_cita(self.beto, self.luis, '2026-11-23 09:00',
                                 Cita.Estado.CONFIRMADA)  # 9:00 a 10:00: ya terminó
        self.en_curso = crear_cita(self.ana, self.luis, '2026-11-23 10:00',
                                   Cita.Estado.CONFIRMADA)  # 10:00 a 11:00: no ha terminado
        self.url_citas = reverse('citas_especialista')
        self.client.force_login(self.luis.usuario)

    def completar(self, cita):
        return self.client.post(reverse('responder_cita', args=[cita.pk, 'completar']))

    def test_seccion_por_marcar(self):
        html = self.client.get(self.url_citas).content.decode()
        titulos = re.findall(r'<h2 class="subtitulo">([^<]+)</h2>', html)
        self.assertEqual(titulos, ['Solicitudes pendientes', 'Próximas confirmadas',
                                   'Por marcar como completadas'])
        seccion = seccion_de(html, 'Por marcar como completadas')
        # De la más vieja a la más reciente; la que está en curso todavía no
        self.assertEqual(re.findall(r'id="cita-(\d+)"', seccion),
                         [str(self.pasada.pk), str(self.de_hoy.pk)])
        url = reverse('responder_cita', args=[self.pasada.pk, 'completar'])
        self.assertIn(f'action="{url}"', seccion)
        self.assertIn('Marcar como completada', seccion)
        self.assertEqual(seccion.count('name="csrfmiddlewaretoken"'), 2)

    def test_sin_citas_por_marcar(self):
        Cita.objects.all().delete()
        self.assertContains(self.client.get(self.url_citas),
                            'No tienes citas por marcar como completadas.')

    def test_marcar_como_completada(self):
        respuesta = self.completar(self.pasada)
        self.assertRedirects(respuesta, self.url_citas, fetch_redirect_response=False)
        self.pasada.refresh_from_db()
        self.assertEqual(self.pasada.estado, Cita.Estado.COMPLETADA)
        html = self.client.get(self.url_citas).content.decode()
        self.assertIn('Marcaste como completada la cita con Ana López del lunes 16 de '
                      'noviembre a las 9:00.', html)
        self.assertNotIn(f'id="cita-{self.pasada.pk}"', html)

    def test_solo_confirmadas_que_ya_terminaron(self):
        otras = [crear_cita(self.ana, self.luis, cuando, estado) for cuando, estado in (
            ('2026-11-16 10:00', Cita.Estado.SOLICITADA),
            ('2026-11-16 11:00', Cita.Estado.CANCELADA),
            ('2026-11-16 12:00', Cita.Estado.RECHAZADA),
            ('2026-11-09 09:00', Cita.Estado.COMPLETADA),
            ('2026-11-30 09:00', Cita.Estado.CONFIRMADA))]  # futura
        for cita in (self.en_curso, *otras):
            with self.subTest(estado=cita.estado, fecha=cita.fecha_hora):
                antes = cita.estado
                self.completar(cita)
                cita.refresh_from_db()
                self.assertEqual(cita.estado, antes)
        self.assertContains(self.client.get(self.url_citas),
                            'Solo se marcan como completadas las citas confirmadas que ya '
                            'terminaron.')

    def test_solo_el_especialista_dueno(self):
        de_marta = crear_cita(self.beto, self.marta, '2026-11-16 09:00', Cita.Estado.CONFIRMADA)
        self.assertEqual(self.completar(de_marta).status_code, 404)
        de_marta.refresh_from_db()
        self.assertEqual(de_marta.estado, Cita.Estado.CONFIRMADA)
        self.assertNotIn(f'id="cita-{de_marta.pk}"',
                         self.client.get(self.url_citas).content.decode())
        # La paciente no puede marcar su propia cita
        self.client.force_login(self.ana)
        self.assertEqual(self.completar(self.pasada).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.completar(self.pasada),
                             f"{reverse('entrar')}?next={self.url_citas}",
                             fetch_redirect_response=False)
        self.pasada.refresh_from_db()
        self.assertEqual(self.pasada.estado, Cita.Estado.CONFIRMADA)

    def test_solo_por_post_con_token(self):
        url = reverse('responder_cita', args=[self.pasada.pk, 'completar'])
        self.assertEqual(self.client.get(url).status_code, 405)
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.luis.usuario)
        self.assertEqual(cliente.post(url).status_code, 403)
        self.pasada.refresh_from_db()
        self.assertEqual(self.pasada.estado, Cita.Estado.CONFIRMADA)

    def test_el_paciente_la_ve_en_anteriores(self):
        self.completar(self.pasada)
        self.client.force_login(self.ana)
        html = self.client.get(reverse('mis_citas')).content.decode()
        anteriores = seccion_de(html, 'Anteriores')
        tarjeta = anteriores.split(f'id="cita-{self.pasada.pk}"')[1].split('</li>')[0]
        self.assertIn('<span aria-hidden="true">✓</span> Completada', tarjeta)
        self.assertIn('>Calificar</a>', tarjeta)  # completada y sin reseña (RF-10)
        self.assertNotIn('Reprogramar', tarjeta)

    def test_las_completadas_no_tapan_horas(self):
        crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.COMPLETADA)
        self.assertIn(h('09:00'), self.horas_libres())
        # Y la base deja guardar otra cita a esa hora
        crear_cita(self.beto, self.luis, '2026-11-30 09:00')
        self.assertEqual(Cita.objects.filter(fecha_hora=en_mexico('2026-11-30 09:00')).count(),
                         2)


# ===== Foto de perfil, vista previa y Mi horario (diseño del especialista) =====

def archivo_svg(nombre='foto.svg'):
    """Un SVG (con un script adentro): no es JPG ni PNG, no debe aceptarse."""
    contenido = (b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
                 b'<script>alert(1)</script></svg>')
    return SimpleUploadedFile(nombre, contenido, content_type='image/svg+xml')


def guardar_foto(perfil, formato='PNG', nombre='foto.png'):
    """Le pone una foto real al perfil (en la carpeta temporal de la prueba)."""
    perfil.foto.save(nombre, imagen_en_memoria(formato, nombre), save=True)
    return perfil


class FotoPerfilTests(CarpetaTemporalMixin, TestCase):
    """El especialista sube su foto desde Mi perfil: JPG o PNG real, máximo 5 MB."""

    def setUp(self):
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')
        self.client.force_login(self.perfil.usuario)
        self.url = reverse('subir_foto')

    def subir(self, archivo):
        return self.client.post(self.url, {'foto': archivo})

    def test_rutas(self):
        self.assertEqual(self.url, '/mi-perfil/foto/')
        self.assertEqual(reverse('quitar_foto'), '/mi-perfil/foto/quitar/')
        self.assertEqual(reverse('foto_perfil', args=[7]), '/especialistas/7/foto/')

    def test_mi_perfil_tiene_el_formulario_de_foto(self):
        respuesta = self.client.get(reverse('mi_perfil'))
        self.assertContains(respuesta, f'action="{self.url}"')
        self.assertContains(respuesta, 'name="foto"')
        self.assertContains(respuesta, 'accept="image/jpeg,image/png"')
        self.assertContains(respuesta, 'enctype="multipart/form-data"')
        self.assertNotContains(respuesta, 'Quitar foto')  # todavía no tiene

    def test_sube_un_png_con_nombre_aleatorio_en_la_carpeta_privada(self):
        respuesta = self.subir(imagen_en_memoria('PNG', 'mi foto <b>rara</b>.png'))
        self.assertRedirects(respuesta, reverse('mi_perfil'))
        self.perfil.refresh_from_db()
        nombre = self.perfil.foto.name
        self.assertRegex(nombre, r'^fotos/[0-9a-f]{32}\.png$')
        self.assertNotIn('rara', nombre)
        archivos = self.archivos_guardados()
        self.assertEqual(len(archivos), 1)
        self.assertTrue(archivos[0].startswith(self.carpeta))  # no en una carpeta pública

    def test_sube_un_jpg(self):
        self.subir(imagen_en_memoria('JPEG', 'foto.jpg'))
        self.perfil.refresh_from_db()
        self.assertRegex(self.perfil.foto.name, r'^fotos/[0-9a-f]{32}\.jpg$')

    def test_rechaza_un_svg(self):
        for nombre in ('foto.svg', 'foto.jpg', 'foto.png'):  # también si lo disfrazan
            with self.subTest(nombre=nombre):
                respuesta = self.subir(archivo_svg(nombre))
                self.assertContains(respuesta, 'no es una imagen JPG o PNG válida', status_code=400)
        self.perfil.refresh_from_db()
        self.assertFalse(self.perfil.foto)
        self.assertEqual(self.archivos_guardados(), [])

    def test_rechaza_un_gif(self):
        respuesta = self.subir(imagen_en_memoria('GIF', 'foto.gif'))
        self.assertContains(respuesta, 'Solo se aceptan fotos JPG o PNG', status_code=400)
        self.perfil.refresh_from_db()
        self.assertFalse(self.perfil.foto)

    def test_rechaza_un_archivo_de_mas_de_5_mb(self):
        grande = SimpleUploadedFile('grande.jpg', b'0' * (5 * 1024 * 1024 + 1),
                                    content_type='image/jpeg')
        respuesta = self.subir(grande)
        self.assertContains(respuesta, 'pesa más de 5 MB', status_code=400)
        self.perfil.refresh_from_db()
        self.assertFalse(self.perfil.foto)
        self.assertEqual(self.archivos_guardados(), [])

    def test_exactamente_5_mb_no_se_rechaza_por_peso(self):
        """El límite es "más de 5 MB": un archivo de 5 MB justos pasa a la revisión de Pillow."""
        justo = SimpleUploadedFile('justo.jpg', b'0' * (5 * 1024 * 1024), content_type='image/jpeg')
        respuesta = self.subir(justo)
        self.assertNotContains(respuesta, 'pesa más de 5 MB', status_code=400)

    def test_sin_archivo_pide_elegir_una_foto(self):
        respuesta = self.client.post(self.url, {})
        self.assertContains(respuesta, 'Elige una foto.', status_code=400)

    def test_vuelve_a_guardar_la_imagen_sin_metadatos(self):
        self.subir(imagen_en_memoria('JPEG', 'foto.jpg', con_gps=True))
        self.perfil.refresh_from_db()
        with Image.open(self.perfil.foto.path) as imagen:
            self.assertEqual(len(imagen.getexif()), 0)

    def test_reduce_las_fotos_grandes_a_800_px(self):
        salida = io.BytesIO()
        Image.new('RGB', (2000, 1000), (52, 81, 117)).save(salida, 'PNG')
        self.subir(SimpleUploadedFile('ancha.png', salida.getvalue(), content_type='image/png'))
        self.perfil.refresh_from_db()
        with Image.open(self.perfil.foto.path) as imagen:
            self.assertEqual(imagen.size, (800, 400))

    def test_una_foto_nueva_reemplaza_y_borra_la_anterior(self):
        self.subir(imagen_en_memoria('PNG', 'uno.png'))
        self.perfil.refresh_from_db()
        primera = self.perfil.foto.name
        self.subir(imagen_en_memoria('PNG', 'dos.png'))
        self.perfil.refresh_from_db()
        self.assertNotEqual(self.perfil.foto.name, primera)
        self.assertEqual(len(self.archivos_guardados()), 1)  # la anterior ya no está

    def test_quitar_foto(self):
        guardar_foto(self.perfil)
        self.assertContains(self.client.get(reverse('mi_perfil')), 'Quitar foto')
        respuesta = self.client.post(reverse('quitar_foto'))
        self.assertRedirects(respuesta, reverse('mi_perfil'))
        self.perfil.refresh_from_db()
        self.assertFalse(self.perfil.foto)
        self.assertEqual(self.archivos_guardados(), [])

    def test_quitar_sin_foto_no_falla_y_solo_por_post(self):
        self.assertRedirects(self.client.post(reverse('quitar_foto')), reverse('mi_perfil'))
        self.assertEqual(self.client.get(reverse('quitar_foto')).status_code, 405)

    def test_get_en_subir_foto_regresa_a_mi_perfil(self):
        self.assertRedirects(self.client.get(self.url), reverse('mi_perfil'))

    def test_solo_el_especialista_puede_subir(self):
        self.client.logout()
        # Sin sesión: a Entrar
        self.assertEqual(self.subir(imagen_en_memoria('PNG')).status_code, 302)
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(paciente)
        self.assertEqual(self.subir(imagen_en_memoria('PNG')).status_code, 403)
        self.assertEqual(self.client.post(reverse('quitar_foto')).status_code, 403)
        self.assertEqual(self.archivos_guardados(), [])

    def test_el_perfil_que_cambia_es_siempre_el_de_la_sesion(self):
        """Aunque manden otro número de perfil, la foto es del usuario con sesión."""
        otro = crear_especialista('marta', 'Marta', 'Ruiz')
        self.client.post(self.url, {'foto': imagen_en_memoria('PNG'), 'perfil': otro.pk,
                                    'usuario': otro.usuario.pk})
        otro.refresh_from_db()
        self.perfil.refresh_from_db()
        self.assertFalse(otro.foto)
        self.assertTrue(self.perfil.foto)

    def test_exige_token_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.perfil.usuario)
        for url in (self.url, reverse('quitar_foto')):
            with self.subTest(url=url):
                self.assertEqual(cliente.post(url, {'foto': imagen_en_memoria('PNG')}).status_code, 403)
        self.assertEqual(self.archivos_guardados(), [])

    def test_al_borrar_la_cuenta_se_borra_la_foto(self):
        guardar_foto(self.perfil)
        self.assertEqual(len(self.archivos_guardados()), 1)
        with self.captureOnCommitCallbacks(execute=True):
            self.perfil.usuario.delete()
        self.assertEqual(self.archivos_guardados(), [])


class VerFotoDePerfilTests(CarpetaTemporalMixin, TestCase):
    """La foto está en la carpeta privada: solo sale por la vista, que revisa permisos."""

    def setUp(self):
        self.perfil = guardar_foto(crear_especialista('luis', 'Luis', 'Pérez'))
        self.url = reverse('foto_perfil', args=[self.perfil.pk])

    def estado_de(self, verificacion):
        PerfilEspecialista.objects.filter(pk=self.perfil.pk).update(estado_verificacion=verificacion)

    def test_perfil_verificado_la_ve_cualquiera_sin_sesion(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta['Content-Type'], 'image/png')
        self.assertEqual(respuesta['X-Content-Type-Options'], 'nosniff')
        self.assertIn('no-cache', respuesta['Cache-Control'])
        self.assertEqual(respuesta['Content-Disposition'], 'inline')  # sin el nombre del disco
        self.assertTrue(b''.join(respuesta.streaming_content).startswith(b'\x89PNG'))

    def test_sin_verificar_otros_reciben_404(self):
        for verificacion in (PerfilEspecialista.Verificacion.PENDIENTE,
                             PerfilEspecialista.Verificacion.RECHAZADO):
            self.estado_de(verificacion)
            with self.subTest(verificacion=verificacion):
                # Sin sesión
                self.assertEqual(self.client.get(self.url).status_code, 404)
                # Un paciente y otro especialista
                for usuario in (Usuario.objects.create_user(f'p{verificacion}', f'{verificacion}@x.com', CONTRASENA),
                                crear_especialista(f'e{verificacion}', 'Otra', 'Persona').usuario):
                    self.client.force_login(usuario)
                    self.assertEqual(self.client.get(self.url).status_code, 404)
                self.client.logout()

    def test_sin_verificar_el_dueno_si_la_ve(self):
        self.estado_de(PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(self.perfil.usuario)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_sin_verificar_un_administrador_con_permiso_la_ve(self):
        self.estado_de(PerfilEspecialista.Verificacion.PENDIENTE)
        admin = Usuario.objects.create_user('jefe', 'jefe@example.com', CONTRASENA, is_staff=True)
        self.client.force_login(admin)
        self.assertEqual(self.client.get(self.url).status_code, 404)  # staff sin permiso
        admin.user_permissions.add(Permission.objects.get(codename='view_perfilespecialista'))
        admin = Usuario.objects.get(pk=admin.pk)  # el permiso se guarda en caché
        self.client.force_login(admin)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_cuenta_desactivada_da_404(self):
        Usuario.objects.filter(pk=self.perfil.usuario.pk).update(is_active=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_sin_foto_o_perfil_inexistente_da_404(self):
        sin_foto = crear_especialista('marta', 'Marta', 'Ruiz')
        self.assertEqual(self.client.get(reverse('foto_perfil', args=[sin_foto.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('foto_perfil', args=[self.perfil.pk + 99])).status_code, 404)

    def test_la_carpeta_privada_no_se_sirve_directo(self):
        nombre = self.perfil.foto.name
        self.assertEqual(self.client.get(f'/media/{nombre}').status_code, 404)
        self.assertEqual(self.client.get(f'/static/{nombre}').status_code, 404)
        with self.assertRaises(NotImplementedError):
            self.perfil.foto.url

    def test_el_perfil_publico_y_la_busqueda_muestran_la_foto(self):
        for url in (reverse('perfil_especialista', args=[self.perfil.pk]), reverse('inicio'),
                    reverse('buscar_especialistas')):
            with self.subTest(url=url):
                html = self.client.get(url).content.decode()
                self.assertIn(f'src="{self.url}"', html)
                self.assertIn('alt="Foto de Luis Pérez"', html)
                self.assertNotIn('>LP<', html.replace(' ', '').replace('\n', ''))

    def test_sin_foto_se_quedan_las_iniciales(self):
        PerfilEspecialista.objects.filter(pk=self.perfil.pk).update(foto='')
        for url in (reverse('perfil_especialista', args=[self.perfil.pk]), reverse('inicio')):
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertContains(respuesta, 'LP')
                self.assertNotContains(respuesta, '/foto/')

    def test_agendar_cita_muestra_la_foto(self):
        self.assertContains(self.client.get(reverse('agendar_cita', args=[self.perfil.pk])),
                            f'src="{self.url}"')

    def test_la_foto_no_revela_correo_ni_usuario(self):
        html = self.client.get(reverse('perfil_especialista', args=[self.perfil.pk])).content.decode()
        self.assertNotIn('luis@correo-privado.example', html)
        self.assertNotIn('>luis<', html)


class VistaPreviaPerfilTests(CarpetaTemporalMixin, TestCase):
    """"Ver cómo me ven los pacientes": su perfil público aunque no esté verificado."""

    def setUp(self):
        self.perfil = crear_especialista(
            'luis', 'Luis', 'Pérez', verificacion=PerfilEspecialista.Verificacion.PENDIENTE,
            credenciales='Licenciado en Fisioterapia')
        self.url = reverse('vista_previa_perfil')

    def test_ruta_sin_numero_de_perfil(self):
        self.assertEqual(self.url, '/mi-perfil/vista-previa/')

    def test_mi_perfil_tiene_el_boton(self):
        self.client.force_login(self.perfil.usuario)
        self.assertContains(self.client.get(reverse('mi_perfil')),
                            f'href="{self.url}">Ver cómo me ven los pacientes</a>')

    def test_sin_verificar_ve_su_perfil_con_el_aviso(self):
        self.client.force_login(self.perfil.usuario)
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'usuarios/perfil_especialista.html')
        for texto in ('Esto es una vista previa', 'Todavía no aparece en el buscador',
                      'Luis Pérez', 'Licenciado en Fisioterapia', 'Fisioterapia geriátrica'):
            self.assertContains(respuesta, texto)
        # Mientras tanto, el perfil público de verdad sigue sin existir para los demás
        publico = reverse('perfil_especialista', args=[self.perfil.pk])
        self.assertEqual(Client().get(publico).status_code, 404)

    def test_verificado_dice_que_ya_aparece(self):
        PerfilEspecialista.objects.update(estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)
        self.client.force_login(self.perfil.usuario)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'Ya aparece en el buscador')
        self.assertNotContains(respuesta, 'Todavía no aparece en el buscador')

    def test_los_botones_no_funcionan_en_la_vista_previa(self):
        self.client.force_login(self.perfil.usuario)
        html = self.client.get(self.url).content.decode()
        self.assertIn('aria-disabled="true">¡Escríbeme!</span>', html)
        self.assertNotIn('/citas/solicitar/', html)
        self.assertNotIn(f'/especialistas/{self.perfil.pk}/agendar/', html)
        self.assertNotIn(f'/chat/?perfil={self.perfil.pk}', html)  # el del menú no cuenta

    def test_regresar_lleva_a_mi_perfil(self):
        self.client.force_login(self.perfil.usuario)
        self.assertContains(self.client.get(self.url),
                            f'class="boton-regresar" href="{reverse("mi_perfil")}"')

    def test_muestra_su_foto_aunque_no_este_verificado(self):
        guardar_foto(self.perfil)
        self.client.force_login(self.perfil.usuario)
        foto = reverse('foto_perfil', args=[self.perfil.pk])
        self.assertContains(self.client.get(self.url), f'src="{foto}"')
        self.assertEqual(self.client.get(foto).status_code, 200)

    def test_sin_sesion_va_a_entrar(self):
        self.assertRedirects(self.client.get(self.url), f'{reverse("entrar")}?next={self.url}')

    def test_un_paciente_no_puede_verla(self):
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(paciente)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_soporte_y_administrador_tampoco(self):
        for rol in (Usuario.Rol.SOPORTE, Usuario.Rol.ADMIN):
            with self.subTest(rol=rol):
                usuario = Usuario.objects.create_user(f'u_{rol}', f'{rol}@example.com', CONTRASENA, rol=rol)
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_otro_especialista_solo_ve_su_propia_vista_previa(self):
        """La ruta no lleva número: nadie puede pedir la vista previa de otra persona."""
        marta = crear_especialista('marta', 'Marta', 'Ruiz')
        self.client.force_login(marta.usuario)
        respuesta = self.client.get(self.url, {'pk': self.perfil.pk, 'perfil': self.perfil.pk})
        self.assertContains(respuesta, 'Marta Ruiz')
        self.assertNotContains(respuesta, 'Luis Pérez')
        self.assertNotContains(respuesta, 'Licenciado en Fisioterapia')

    def test_no_muestra_correo_ni_usuario(self):
        self.client.force_login(self.perfil.usuario)
        html = self.client.get(self.url).content.decode()
        self.assertNotIn('luis@correo-privado.example', html)
        self.assertNotIn('>luis<', html)


class MiPerfilFormularioCompactoTests(TestCase):
    """El formulario de Mi perfil gasta menos espacio."""

    def setUp(self):
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')
        self.client.force_login(self.perfil.usuario)

    def test_precios_en_una_sola_fila_y_formulario_compacto(self):
        html = self.client.get(reverse('mi_perfil')).content.decode()
        self.assertIn('formulario formulario-compacto', html)
        fila = html[html.index('class="fila-campos"'):]
        fila = fila[:fila.index('Ubicación del consultorio')]
        self.assertIn('name="precio_min"', fila)
        self.assertIn('name="precio_max"', fila)

    def test_los_campos_y_el_guardado_siguen_igual(self):
        respuesta = self.client.post(reverse('mi_perfil'), {
            'especialidad': 'Fisioterapia deportiva', 'estado': 'Jalisco', 'ciudad': 'Guadalajara',
            'municipio': 'Zapopan', 'direccion': 'Calle 2', 'precio_min': '500', 'precio_max': '800'})
        self.assertRedirects(respuesta, reverse('mi_perfil'))
        self.perfil.refresh_from_db()
        self.assertEqual((self.perfil.precio_min, self.perfil.precio_max), (500, 800))


class MiHorarioDiasAbiertosTests(TestCase):
    """Mi agenda según el diseño "Mi horario": el día que se edita va resaltado, los demás cerrados."""

    url = reverse('mi_agenda')

    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        agregar_horario(self.luis, LUNES, '10:00', '14:00')
        agregar_horario(self.luis, LUNES, '16:00', '19:00')
        agregar_horario(self.luis, MARTES, '10:00', '14:00')
        self.client.force_login(self.luis.usuario)

    def ver(self, **parametros):
        return self.client.get(self.url, parametros).content.decode()

    def abiertas(self, html):
        return html.count('<li class="agenda-dia" id="dia-') and len(
            re.findall(r'<li class="agenda-dia" id="dia-\d" data-abierto', html))

    def test_por_defecto_todas_cerradas_con_su_resumen(self):
        html = self.ver()
        self.assertEqual(self.abiertas(html), 0)
        self.assertNotIn('Editando', html)
        self.assertIn('10:00 a 14:00 · 16:00 a 19:00', tarjeta_de_dia(html, LUNES))
        self.assertIn('10:00 a 14:00', tarjeta_de_dia(html, MARTES))
        self.assertIn('No atiende', tarjeta_de_dia(html, MIERCOLES))

    def test_tocar_un_dia_lo_abre_resaltado_y_cierra_los_demas(self):
        html = self.ver(dia=LUNES)
        self.assertEqual(self.abiertas(html), 1)
        self.assertIn('<li class="agenda-dia" id="dia-0" data-abierto>', html)
        self.assertEqual(html.count('Editando'), 1)
        self.assertIn('Editando', tarjeta_de_dia(html, LUNES))
        # Los demás siguen cerrados, con su resumen
        self.assertIn('10:00 a 14:00', tarjeta_de_dia(html, MARTES))
        self.assertNotIn('Editando', tarjeta_de_dia(html, MARTES))

    def test_editar_o_agregar_abre_solo_esa_tarjeta(self):
        rango = HorarioAtencion.objects.filter(especialista=self.luis.usuario, dia_semana=MARTES).get()
        for parametros, dia in (({'editar': rango.pk}, MARTES), ({'agregar': JUEVES}, JUEVES)):
            with self.subTest(parametros=parametros):
                html = self.ver(**parametros)
                self.assertEqual(self.abiertas(html), 1)
                self.assertIn('Editando', tarjeta_de_dia(html, dia))

    def test_con_error_la_tarjeta_queda_abierta(self):
        respuesta = self.client.post(reverse('agregar_horario', args=[LUNES]),
                                     {'hora_inicio': '11:00', 'hora_fin': '13:00'})
        self.assertEqual(respuesta.status_code, 400)
        html = respuesta.content.decode()
        self.assertIn('Editando', tarjeta_de_dia(html, LUNES))
        self.assertEqual(self.abiertas(html), 1)

    def test_parametro_dia_invalido_se_ignora(self):
        for valor in ('7', '9', '-1', 'hola', '²', '0' * 20, ''):
            with self.subTest(valor=valor):
                self.assertEqual(self.abiertas(self.ver(dia=valor)), 0)

    def test_dia_abierto_tiene_cerrar_y_las_cerradas_no(self):
        html = self.ver(dia=LUNES)
        self.assertIn(f'href="{self.url}#dia-{LUNES}"', tarjeta_de_dia(html, LUNES))
        self.assertIn('Cerrar', tarjeta_de_dia(html, LUNES))
        self.assertNotIn('Cerrar', tarjeta_de_dia(html, MARTES))

    def test_abrir_un_dia_no_cambia_nada_en_la_base(self):
        antes = HorarioAtencion.objects.count()
        self.ver(dia=LUNES)
        self.assertEqual(HorarioAtencion.objects.count(), antes)

    def test_nota_de_citas_confirmadas_y_texto_del_diseno(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'Toca un día para editarlo')
        self.assertContains(respuesta, 'las citas ya confirmadas se conservan')

    def test_sin_emojis(self):
        for parametros in ({}, {'dia': MIERCOLES}, {'dia': LUNES}):
            with self.subTest(parametros=parametros):
                self.assertIsNone(re.search('[\U0001F300-\U0001FAFF☀-➿⭐]',
                                            self.ver(**parametros)))

    def test_otro_especialista_no_ve_estos_horarios(self):
        marta = crear_especialista('marta', 'Marta', 'Ruiz')
        self.client.force_login(marta.usuario)
        html = self.ver(dia=LUNES)
        self.assertNotIn('10:00 a 14:00', html)
        self.assertIn('No atiende', tarjeta_de_dia(html, LUNES))

    def test_citas_tiene_el_atajo_editar_mi_horario(self):
        self.assertContains(self.client.get(reverse('citas_especialista')),
                            f'href="{self.url}">Editar mi horario</a>')


class CalendarioCuatroEstadosTests(CitasBase):
    """Agendar cita muestra todos los horarios con sus cuatro estados (diseño "Calendario completo").

    Luis atiende los lunes de 9:00 a 13:00. Hoy es lunes 23 de noviembre, 10:30.
    """

    def setUp(self):
        super().setUp()
        crear_cita(self.ana, self.luis, '2026-11-30 10:00')   # lunes 30, 10:00: reservada
        self.html = self.client.get(self.url_agendar).content.decode()

    def seccion(self, dia):
        """El HTML de la sección de un día (por ejemplo 'dia-2026-11-30')."""
        inicio = self.html.index(f'id="{dia}"')
        fin = self.html.find('</section>', inicio)
        return self.html[inicio:fin]

    def test_libre_es_un_enlace_a_confirmar_cita(self):
        lunes = self.seccion('dia-2026-11-30')
        self.assertIn('data-etiqueta="lunes 30 de noviembre · 9:00">9:00</a>', lunes)
        self.assertIn('class="boton-hora" href="/entrar/?next=/citas/solicitar/', lunes)  # sin sesión
        for hora in ('11:00', '12:00'):
            self.assertIn(f'>{hora}</a>', lunes)

    def test_reservado_no_es_enlace_y_dice_la_palabra(self):
        lunes = self.seccion('dia-2026-11-30')
        self.assertIn('<span class="hora-reservada" aria-disabled="true">'
                      '<span>10:00</span><span>Reservado</span></span>', lunes)
        self.assertNotIn('hora=10:00', lunes)
        self.assertNotIn('>10:00</a>', lunes)

    def test_reservado_no_revela_quien_la_tiene(self):
        for dato in ('Ana', 'López', 'ana@correo-privado.example', '55 1111 2222'):
            self.assertNotIn(dato, self.html)

    def test_dia_sin_horario_dice_no_atiende(self):
        martes = self.seccion('dia-2026-11-24')
        self.assertIn('<p class="dia-no-atiende">No atiende</p>', martes)
        self.assertNotIn('boton-hora', martes)
        # En la fila de días va con diagonales y el aviso para lectores de pantalla
        self.assertRegex(self.html,
                         r'class="calendario-dia dia-sin-atencion"\s+href="#dia-2026-11-24"')

    def test_estan_los_28_dias_y_los_dias_con_horario_no_dicen_no_atiende(self):
        self.assertEqual(self.html.count('class="calendario-seccion"'), 28)
        self.assertEqual(self.html.count('<p class="dia-no-atiende">'), 24)  # 4 lunes atienden
        self.assertNotIn('dia-no-atiende', self.seccion('dia-2026-11-30'))

    def test_hoy_solo_las_horas_que_no_han_empezado(self):
        hoy = self.seccion('dia-2026-11-23')  # son las 10:30
        self.assertNotIn('>9:00<', hoy)
        self.assertNotIn('>10:00<', hoy)
        self.assertIn('>11:00</a>', hoy)

    def test_dia_con_todo_reservado_muestra_solo_reservados(self):
        for hora in ('09:00', '11:00', '12:00'):
            crear_cita(self.beto, self.luis, f'2026-11-30 {hora}')
        self.html = self.client.get(self.url_agendar).content.decode()
        lunes = self.seccion('dia-2026-11-30')
        self.assertEqual(lunes.count('Reservado'), 4)
        self.assertNotIn('boton-hora', lunes)

    def test_leyenda_con_los_cuatro_estados(self):
        self.assertEqual(self.html.count('class="leyenda"'), 1)
        for estado in ('leyenda-libre', 'leyenda-elegido', 'leyenda-reservado',
                       'leyenda-no-atiende'):
            self.assertIn(estado, self.html)

    def test_tarjeta_con_agendar_cita(self):
        # Más detalle en usuarios/tests_calendario.py
        self.assertIn('data-barra-cita', self.html)
        self.assertIn('>Agendar cita</a>', self.html)
        self.assertNotIn('Solicitar cita', self.html)
        self.assertIn('Cada cita dura una hora', self.html)

    def test_sin_emojis_en_la_pagina(self):
        self.assertIsNone(re.search('[\U0001F300-\U0001FAFF☀-➿⭐]', self.html))

    def test_el_pie_con_enlaces_va_en_el_inicio(self):
        self.assertContains(self.client.get(reverse('inicio')), 'Política de privacidad')


@mock.patch('usuarios.agenda.ahora_local', return_value=AHORA)
class CalendarioCompletoFuncionTests(TestCase):
    """usuarios.agenda.calendario_completo: todos los horarios con su estado."""

    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        self.ana = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        agregar_horario(self.luis, LUNES, '09:00', '13:00')

    def dias(self):
        from .agenda import calendario_completo
        return {fecha: (atiende, horas)
                for fecha, atiende, horas in calendario_completo(self.luis.usuario)}

    def test_sin_horario_regresa_lista_vacia(self, _ahora):
        HorarioAtencion.objects.all().delete()
        from .agenda import calendario_completo
        self.assertEqual(calendario_completo(self.luis.usuario), [])

    def test_28_dias_con_atiende_y_estados(self, _ahora):
        crear_cita(self.ana, self.luis, '2026-11-30 10:00', Cita.Estado.CONFIRMADA)
        dias = self.dias()
        self.assertEqual(len(dias), 28)
        self.assertEqual(dias[date(2026, 11, 24)], (False, []))          # martes
        atiende, horas = dias[date(2026, 11, 30)]
        self.assertTrue(atiende)
        self.assertEqual(horas, [(h('09:00'), 'libre'), (h('10:00'), 'reservado'),
                                 (h('11:00'), 'libre'), (h('12:00'), 'libre')])

    def test_las_canceladas_y_rechazadas_dejan_la_hora_libre(self, _ahora):
        crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CANCELADA)
        crear_cita(self.ana, self.luis, '2026-11-30 10:00', Cita.Estado.RECHAZADA)
        estados = [estado for _hora, estado in self.dias()[date(2026, 11, 30)][1]]
        self.assertEqual(estados, ['libre'] * 4)

    def test_hoy_sin_horas_pendientes_atiende_pero_sin_horas(self, _ahora):
        with mock.patch('usuarios.agenda.ahora_local',
                        return_value=datetime(2026, 11, 23, 17, 30, tzinfo=MEXICO)):
            self.assertEqual(self.dias()[date(2026, 11, 23)], (True, []))


class ProximoHorarioEnLaBusquedaTests(TestCase):
    """Las tarjetas del inicio y de la búsqueda muestran el próximo horario libre."""

    def setUp(self):
        self.luis = crear_especialista('luis', 'Luis', 'Pérez')
        self.ana = crear_especialista('ana', 'Ana', 'García')  # sin horario
        agregar_horario(self.luis, LUNES, '09:00', '13:00')
        agregar_horario(self.luis, MARTES, '15:00', '18:00')

    def texto(self, ahora):
        with mock.patch('usuarios.agenda.ahora_local', return_value=ahora):
            return self.client.get(reverse('inicio')).content.decode()

    def test_hoy(self):
        self.assertIn('Próximo horario: Hoy 11:00', self.texto(AHORA))

    def test_manana(self):
        self.assertIn('Próximo horario: Mañana 15:00',
                      self.texto(datetime(2026, 11, 23, 14, 0, tzinfo=MEXICO)))

    def test_otro_dia(self):
        # El viernes 27 por la tarde: el siguiente horario es el lunes 30
        html = self.texto(datetime(2026, 11, 27, 18, 0, tzinfo=MEXICO))
        self.assertRegex(html, r'Próximo horario: lun 30 nov 9:00')

    def test_sin_horario_no_muestra_el_boton(self):
        html = self.texto(AHORA)
        self.assertEqual(html.count('Próximo horario'), 1)  # solo Luis; Ana no tiene

    def test_el_boton_lleva_al_calendario_sin_sesion(self):
        self.assertIn(f'href="/especialistas/{self.luis.pk}/agendar/">Próximo horario',
                      self.texto(AHORA))
