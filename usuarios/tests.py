import re
from datetime import date
from unittest import mock

from django.core import mail

from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import include, path, reverse
from django.views.defaults import permission_denied

from .models import PerfilEspecialista, Usuario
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
        ciudad='Guadalajara', estado='Jalisco', direccion='Av. Vallarta 123',
        telefono='33 1234 5678',
    )
    datos.update(cambios)
    return datos


class RegistroEspecialistaTests(TestCase):
    url = reverse('registro_especialista')

    def test_registro_correcto_crea_doctor_y_perfil_pendiente(self):
        respuesta = self.client.post(self.url, datos_especialista())

        self.assertRedirects(respuesta, reverse('inicio'))
        usuario = Usuario.objects.get(username='luis_perez')
        self.assertEqual(usuario.rol, Usuario.Rol.DOCTOR)
        self.assertIsNotNone(usuario.terminos_aceptados_en)
        self.assertEqual(usuario.telefono, '33 1234 5678')
        self.assertFalse(usuario.mostrar_telefono)
        self.assertFalse(usuario.is_staff)
        perfil = usuario.perfil_especialista
        self.assertEqual(perfil.especialidad, 'Fisioterapia deportiva')
        self.assertEqual(perfil.ciudad, 'Guadalajara')
        self.assertEqual(perfil.estado, 'Jalisco')
        self.assertEqual(perfil.direccion, 'Av. Vallarta 123')
        self.assertEqual(perfil.estado_verificacion, PerfilEspecialista.Verificacion.PENDIENTE)
        # Quedó con la sesión iniciada
        self.assertEqual(int(self.client.session['_auth_user_id']), usuario.pk)

    def test_inicio_muestra_aviso_de_cuenta_pendiente(self):
        self.client.post(self.url, datos_especialista())
        respuesta = self.client.get(reverse('inicio'))
        self.assertContains(respuesta, 'Tu cuenta está pendiente de verificación')

    def test_aviso_no_aparece_si_esta_verificado_ni_a_pacientes(self):
        self.client.post(self.url, datos_especialista())
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)
        self.assertNotContains(self.client.get(reverse('inicio')), 'pendiente de verificación')

        self.client.logout()
        self.client.post(reverse('registro_paciente'), datos_registro())
        self.assertNotContains(self.client.get(reverse('inicio')), 'pendiente de verificación')

    def test_sin_terminos_no_crea_nada(self):
        datos = datos_especialista()
        del datos['terminos']
        self.client.post(self.url, datos)
        self.assertFalse(Usuario.objects.exists())
        self.assertFalse(PerfilEspecialista.objects.exists())

    def test_campos_profesionales_y_telefono_obligatorios(self):
        campos = ['especialidad', 'ciudad', 'estado', 'direccion', 'telefono']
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
            'email', 'first_name', 'last_name', 'especialidad', 'ciudad', 'estado',
            'direccion', 'username', 'password', 'telefono', 'terminos',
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
    def test_regresa_a_la_pantalla_de_origen(self):
        for origen in ['registro_paciente', 'registro_especialista']:
            for ruta in ['terminos', 'privacidad']:
                with self.subTest(origen=origen, ruta=ruta):
                    respuesta = self.client.get(reverse(ruta), {'desde': origen})
                    self.assertContains(
                        respuesta, f'class="boton-regresar" href="{reverse(origen)}"')
                    # Las pestañas conservan el origen
                    self.assertContains(respuesta, f'?desde={origen}"', count=2)

    def test_origen_desconocido_vuelve_al_registro_de_paciente(self):
        respuesta = self.client.get(reverse('terminos'), {'desde': 'https://malo.example'})
        self.assertContains(
            respuesta, f'class="boton-regresar" href="{reverse("registro_paciente")}"')

    def test_pantallas_de_registro_enlazan_con_su_origen(self):
        for origen in ['registro_paciente', 'registro_especialista']:
            with self.subTest(origen=origen):
                respuesta = self.client.get(reverse(origen))
                self.assertContains(respuesta, f'{reverse("terminos")}?desde={origen}')
                self.assertContains(respuesta, f'{reverse("privacidad")}?desde={origen}')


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
        'terminos': ('registro_paciente', False),
        'privacidad': ('registro_paciente', False),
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

    def setUp(self):
        self.paciente = Usuario.objects.create_user(
            'ana', 'ana@example.com', CONTRASENA, first_name='Ana', last_name='López')
        self.doctor = Usuario.objects.create_user(
            'luis', 'luis@example.com', CONTRASENA, first_name='Luis', last_name='Pérez',
            rol=Usuario.Rol.DOCTOR, telefono='33 1234 5678')
        self.perfil = PerfilEspecialista.objects.create(
            usuario=self.doctor, especialidad='Deportiva', ciudad='Guadalajara',
            estado='Jalisco', direccion='Av. 1',
            estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)

    def datos_paciente(self, **cambios):
        datos = {'email': 'ana@example.com', 'first_name': 'Ana',
                 'last_name': 'López', 'telefono': ''}
        datos.update(cambios)
        return datos

    def datos_doctor(self, **cambios):
        datos = {'email': 'luis@example.com', 'first_name': 'Luis', 'last_name': 'Pérez',
                 'telefono': '33 1234 5678', 'especialidad': 'Deportiva',
                 'ciudad': 'Guadalajara', 'estado': 'Jalisco', 'direccion': 'Av. 1'}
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
        self.assertIsNone(respuesta.context['perfil_form'])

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
        respuesta = self.client.post(
            self.url, self.datos_doctor(ciudad='Zapopan', mostrar_telefono='on'))
        self.assertRedirects(respuesta, self.url)
        self.perfil.refresh_from_db()
        self.doctor.refresh_from_db()
        self.assertEqual(self.perfil.ciudad, 'Zapopan')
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
        self.client.post(self.url, self.datos_doctor(estado_verificacion='verificado'))
        self.perfil.refresh_from_db()
        self.assertEqual(self.perfil.estado_verificacion,
                         PerfilEspecialista.Verificacion.PENDIENTE)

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

    # --- Campos del perfil público (RF-06) ---

    def test_especialista_guarda_datos_del_perfil_publico(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.post(self.url, self.datos_doctor(
            precio_min='500', precio_max='800', fecha_nacimiento='1990-05-10',
            credenciales='Licenciatura', trayectoria='5 años'))
        self.assertRedirects(respuesta, self.url)
        self.perfil.refresh_from_db()
        self.assertEqual((self.perfil.precio_min, self.perfil.precio_max), (500, 800))
        self.assertEqual(self.perfil.fecha_nacimiento, date(1990, 5, 10))
        self.assertEqual(self.perfil.trayectoria, '5 años')

    def test_rechaza_precio_minimo_mayor_que_maximo(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.post(
            self.url, self.datos_doctor(precio_min='900', precio_max='500'))
        self.assertEqual(respuesta.status_code, 200)  # no redirige: hay error
        self.assertFormError(respuesta.context['perfil_form'], 'precio_min',
                             'El precio mínimo no puede ser mayor que el máximo.')
        self.perfil.refresh_from_db()
        self.assertIsNone(self.perfil.precio_min)

    def test_fecha_con_selector_y_textos_largos(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'type="date"')
        self.assertContains(respuesta, '<textarea name="credenciales"')
        self.assertContains(respuesta, '<textarea name="trayectoria"')

    def test_verificado_ve_boton_de_perfil_publico(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, 'Ver mi perfil público')
        self.assertContains(
            respuesta, reverse('perfil_especialista', args=[self.perfil.pk]))

    def test_pendiente_ve_aviso_en_lugar_del_boton(self):
        PerfilEspecialista.objects.update(
            estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(self.doctor)
        respuesta = self.client.get(self.url)
        self.assertNotContains(respuesta, 'Ver mi perfil público')
        self.assertContains(respuesta, 'Tu perfil será público cuando se verifique tu cuenta.')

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
        self.assertContains(respuesta, f'href="{entrar}?next=/citas/solicitar/%3Fperfil%3D{pk}"')
        self.assertContains(respuesta, '¡Escríbeme!')
        self.assertContains(respuesta, 'Solicitar cita')

    def test_botones_con_sesion_llevan_a_proximamente(self):
        paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        self.client.force_login(paciente)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, f'href="/chat/?perfil={self.perfil.pk}"')
        self.assertContains(respuesta, f'href="/citas/solicitar/?perfil={self.perfil.pk}"')
        self.assertContains(self.client.get(reverse('chat')), 'Próximamente')
        self.assertContains(self.client.get(reverse('solicitar_cita')), 'Próximamente')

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
    """"Regresar" en Chat y Solicitar cita vuelve al perfil de ?perfil=<número>."""

    def setUp(self):
        self.paciente = Usuario.objects.create_user('ana', 'ana@example.com', CONTRASENA)
        doctor = Usuario.objects.create_user(
            'luis', 'luis@example.com', CONTRASENA, first_name='Luis', last_name='Pérez',
            rol=Usuario.Rol.DOCTOR)
        self.perfil = PerfilEspecialista.objects.create(
            usuario=doctor, especialidad='Deportiva', ciudad='Guadalajara',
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
        for ruta in ('chat', 'solicitar_cita'):
            self.assertEqual(self.regresar(ruta, self.perfil.pk), self.url_perfil)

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
                self.assertEqual(self.regresar('solicitar_cita', valor), reverse('inicio'))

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
    def test_crea_especialistas_y_pacientes(self):
        self.correr()
        perfiles = PerfilEspecialista.objects.filter(usuario__username__startswith='ejemplo_')
        self.assertEqual(perfiles.count(), 5)
        self.assertEqual(perfiles.filter(
            estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO).count(), 4)
        self.assertEqual(Usuario.objects.filter(
            username__startswith='ejemplo_', rol=Usuario.Rol.PACIENTE).count(), 2)
        laura = Usuario.objects.get(username='ejemplo_laura')
        self.assertTrue(laura.check_password('Physio-Ejemplo-2026'))
        self.assertFalse(laura.is_staff)
        # Los 5 especialistas traen los datos del perfil público, y son válidos
        for perfil in perfiles:
            self.assertTrue(perfil.precio_min and perfil.precio_max)
            self.assertTrue(perfil.fecha_nacimiento)
            self.assertTrue(perfil.credenciales and perfil.trayectoria)
            perfil.clean()

    @override_settings(DEBUG=True)
    def test_correrlo_dos_veces_no_duplica(self):
        self.correr()
        self.correr()
        self.assertEqual(Usuario.objects.filter(username__startswith='ejemplo_').count(), 7)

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