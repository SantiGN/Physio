from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.views.defaults import permission_denied

from .models import Usuario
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
