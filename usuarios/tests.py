from django.test import RequestFactory, TestCase
from django.urls import reverse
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
