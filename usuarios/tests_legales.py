"""Pruebas de los textos legales (Términos y Privacidad) y del consentimiento
para datos sensibles en el registro.

Correr solo estas: python manage.py test usuarios.tests_legales --noinput
"""
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from . import legal
from .admin import UsuarioAdmin
from .agenda import DIAS_CALENDARIO
from .citas import MAX_CITAS_CON_ESPECIALISTA, MAX_SOLICITUDES_PENDIENTES
from .models import PerfilEspecialista, Usuario

CONTRASENA = 'Fisio-2026-segura'
MARCADORES = [legal.RESPONSABLE, legal.DOMICILIO, legal.CORREO_PRIVACIDAD]


def texto_de(clausulas):
    """Todo el texto de una página legal en una sola cadena (para buscar frases)."""
    return ' '.join(' '.join((c.titulo,) + c.parrafos) for c in clausulas)


class PaginasLegalesTests(TestCase):
    def test_ya_no_hay_textos_provisionales(self):
        for ruta in ['terminos', 'privacidad']:
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(reverse(ruta))
                self.assertNotContains(respuesta, 'Texto legal por redactar')
                self.assertNotContains(respuesta, 'Fecha por definir')
                self.assertContains(respuesta, 'Última actualización: 27 de noviembre de 2026')

    def test_se_conservan_los_12_titulos_y_cada_uno_tiene_texto(self):
        for clausulas in (legal.CLAUSULAS_TERMINOS, legal.CLAUSULAS_PRIVACIDAD):
            self.assertEqual(len(clausulas), 12)
            for clausula in clausulas:
                with self.subTest(clausula=clausula.titulo):
                    self.assertTrue(clausula.parrafos)
                    self.assertTrue(all(p.strip() for p in clausula.parrafos))

    def test_cada_parrafo_se_muestra_en_la_pagina(self):
        for ruta, clausulas in [('terminos', legal.CLAUSULAS_TERMINOS),
                                ('privacidad', legal.CLAUSULAS_PRIVACIDAD)]:
            respuesta = self.client.get(reverse(ruta))
            for numero, clausula in enumerate(clausulas, start=1):
                with self.subTest(ruta=ruta, clausula=clausula.titulo):
                    self.assertContains(respuesta, f'<h2>{numero}. {clausula.titulo}</h2>',
                                        html=True)
                    for parrafo in clausula.parrafos:
                        self.assertContains(respuesta, f'<p>{parrafo}</p>', html=True)

    def test_marcadores_de_datos_pendientes_visibles(self):
        privacidad = self.client.get(reverse('privacidad'))
        terminos = self.client.get(reverse('terminos'))
        for marcador in MARCADORES:
            with self.subTest(marcador=marcador):
                self.assertContains(privacidad, marcador)
                self.assertContains(terminos, marcador)
        self.assertContains(terminos, legal.CIUDAD_JURISDICCION)

    def test_la_plantilla_no_usa_safe(self):
        # Los textos se escapan como cualquier dato: nunca |safe en la página legal
        plantilla = Path(settings.BASE_DIR, 'templates', 'paginas', 'legal.html').read_text(
            encoding='utf-8')
        self.assertNotIn('|safe', plantilla)
        self.assertNotIn('autoescape off', plantilla)


class TerminosDicenLoQueHaceLaAppTests(TestCase):
    """Los números del texto salen del código: si cambia la regla, cambia el texto."""

    texto = texto_de(legal.CLAUSULAS_TERMINOS)

    def test_reglas_de_citas(self):
        self.assertIn(f'próximos {DIAS_CALENDARIO} días', self.texto)
        self.assertIn(f'como máximo {MAX_CITAS_CON_ESPECIALISTA} cita futura', self.texto)
        self.assertIn(f'{MAX_SOLICITUDES_PENDIENTES} solicitudes pendientes', self.texto)
        for accion in ('Reprogramar:', 'Cancelar:', 'Completar:'):
            self.assertIn(accion, self.texto)

    def test_sesion_por_inactividad(self):
        self.assertIn(f'{settings.SESION_INACTIVIDAD_MINUTOS} minutos sin actividad', self.texto)

    def test_no_es_atencion_medica_no_cobra_y_no_es_para_emergencias(self):
        self.assertIn('no presta atención médica', self.texto)
        self.assertIn('no cobra', self.texto)
        self.assertIn('911', self.texto)

    def test_funciones_que_aun_no_existen_se_marcan_como_no_disponibles(self):
        # El chat ya existe (sus textos se prueban en tests_chat.py)
        for funcion in ('Códigos de descuento:',):
            with self.subTest(funcion=funcion):
                inicio = self.texto.index(funcion)
                self.assertIn('todavía no está disponible', self.texto[inicio:inicio + 120])

    def test_ley_aplicable_y_jurisdiccion(self):
        self.assertIn('Ley aplicable y jurisdicción', self.texto)
        self.assertIn('PROFECO', self.texto)


class PrivacidadDiceLoQueHaceLaAppTests(TestCase):
    texto = texto_de(legal.CLAUSULAS_PRIVACIDAD)

    def test_autoridad_y_plazos_arco(self):
        self.assertIn('Secretaría Anticorrupción y Buen Gobierno', self.texto)
        self.assertIn('20 días hábiles', self.texto)
        self.assertIn('15 días hábiles', self.texto)
        self.assertIn('una sola vez', self.texto)

    def test_accesos_por_rol(self):
        self.assertIn('Soporte no tiene acceso', self.texto)
        self.assertIn('no los chats ni los documentos de verificación', self.texto)
        self.assertIn('Marketing, solo tendrá acceso a los códigos de descuento', self.texto)

    def test_revocacion_y_eliminacion_inmediata(self):
        self.assertIn('revocar en cualquier momento', self.texto)
        self.assertIn('no tiene efectos retroactivos', self.texto)
        self.assertIn('Al eliminar tu cuenta se borran de inmediato', self.texto)

    def test_menciona_la_casilla_de_datos_sensibles(self):
        self.assertIn('Acepto el tratamiento de mis datos personales sensibles (de salud) '
                      'conforme al Aviso de privacidad', self.texto)


def href_regresar(respuesta):
    """La dirección del botón Regresar de la página legal."""
    return respuesta.context['regresar_url']


class RegresarDePaginasLegalesTests(TestCase):
    """Regresar vuelve a la página de origen, solo si es de nuestro sitio."""

    def regresar(self, ruta='terminos', referer=None, **parametros):
        extra = {'HTTP_REFERER': referer} if referer else {}
        respuesta = self.client.get(reverse(ruta), parametros, **extra)
        self.assertEqual(respuesta.status_code, 200)
        return respuesta

    def test_origen_valido_por_parametro_desde(self):
        for origen in ['/mi-agenda/', reverse('entrar'), reverse('registro_paciente'),
                       '/especialistas/?q=rodilla']:
            with self.subTest(origen=origen):
                respuesta = self.regresar(desde=origen)
                self.assertEqual(href_regresar(respuesta), origen)
                self.assertContains(respuesta, 'class="boton-regresar" href="')

    def test_origen_valido_por_referer_de_nuestro_sitio(self):
        respuesta = self.regresar(referer='http://testserver/mi-agenda/?dia=2')
        # Solo la ruta, sin el dominio
        self.assertEqual(href_regresar(respuesta), '/mi-agenda/?dia=2')

    def test_desde_tiene_prioridad_sobre_referer(self):
        respuesta = self.regresar(desde='/mi-agenda/', referer='http://testserver/entrar/')
        self.assertEqual(href_regresar(respuesta), '/mi-agenda/')

    def test_origen_de_otro_dominio_se_ignora(self):
        malos = ['https://malo.example/robar', '//malo.example/x', 'http:/\\malo.example',
                 '/\\malo.example', 'javascript:alert(1)', 'mi-agenda/', 'http://testserver.malo.example/']
        for malo in malos:
            for como in ('desde', 'referer'):
                with self.subTest(malo=malo, como=como):
                    if como == 'desde':
                        respuesta = self.regresar(desde=malo)
                    else:
                        respuesta = self.regresar(referer=malo)
                    self.assertEqual(href_regresar(respuesta), reverse('entrar'))
                    self.assertNotContains(respuesta, 'malo.example')
                    self.assertNotContains(respuesta, 'javascript:')

    def test_referer_de_otro_dominio_no_tapa_un_desde_valido(self):
        respuesta = self.regresar(desde='/mi-agenda/', referer='https://malo.example/')
        self.assertEqual(href_regresar(respuesta), '/mi-agenda/')

    def test_sin_origen_va_al_inicio_segun_el_rol(self):
        self.assertEqual(href_regresar(self.regresar()), reverse('entrar'))
        casos = [
            (Usuario.Rol.PACIENTE, 'inicio'),
            (Usuario.Rol.DOCTOR, 'mi_perfil'),
            (Usuario.Rol.SOPORTE, 'panel_soporte'),
            (Usuario.Rol.ADMIN, 'inicio'),
        ]
        for rol, destino in casos:
            with self.subTest(rol=rol):
                usuario = Usuario.objects.create_user(
                    f'u_{rol}', f'{rol}@example.com', CONTRASENA, rol=rol)
                self.client.force_login(usuario)
                self.assertEqual(href_regresar(self.regresar()), reverse(destino))
                self.client.logout()

    def test_si_el_origen_es_la_otra_pagina_legal_va_al_inicio(self):
        casos = [
            {'desde': reverse('privacidad')},
            {'desde': reverse('terminos') + '?desde=/mi-agenda/'},
            {'referer': 'http://testserver' + reverse('privacidad')},
        ]
        for caso in casos:
            with self.subTest(caso=caso):
                self.assertEqual(href_regresar(self.regresar(**caso)), reverse('entrar'))

    def test_cambio_de_pestana_conserva_el_origen(self):
        respuesta = self.regresar('terminos', desde='/mi-agenda/')
        for ruta in ['terminos', 'privacidad']:
            self.assertContains(respuesta, f'href="{reverse(ruta)}?desde=%2Fmi-agenda%2F"')

        # El navegador sigue la pestaña: el Referer ahora es la página legal,
        # pero ?desde= trae el origen y Regresar sigue volviendo a Mi agenda.
        otra = self.client.get(reverse('privacidad') + '?desde=%2Fmi-agenda%2F',
                               HTTP_REFERER='http://testserver/terminos/?desde=%2Fmi-agenda%2F')
        self.assertEqual(href_regresar(otra), '/mi-agenda/')
        self.assertContains(otra, f'href="{reverse("terminos")}?desde=%2Fmi-agenda%2F"')

    def test_origen_por_referer_tambien_se_pasa_a_las_pestanas(self):
        respuesta = self.regresar(referer='http://testserver/entrar/')
        self.assertContains(respuesta, f'href="{reverse("privacidad")}?desde=%2Fentrar%2F"')

    def test_sin_origen_las_pestanas_no_llevan_desde(self):
        respuesta = self.regresar()
        self.assertNotContains(respuesta, '?desde=')

    def test_enlaces_del_registro_se_abren_en_pestana_nueva(self):
        for ruta in ['registro_paciente', 'registro_especialista']:
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(reverse(ruta))
                contenido = respuesta.content.decode()
                for destino in ['terminos', 'privacidad']:
                    enlaces = [linea for linea in contenido.splitlines()
                               if f'href="{reverse(destino)}?' in linea]
                    self.assertTrue(enlaces)
                    for linea in enlaces:
                        self.assertIn('target="_blank"', linea)
                        self.assertIn('rel="noopener"', linea)


def datos_registro(**cambios):
    datos = {
        'email': 'ana@example.com', 'first_name': 'Ana', 'last_name': 'López',
        'username': 'ana_lopez', 'password': CONTRASENA,
        'terminos': 'on', 'datos_sensibles': 'on',
    }
    datos.update(cambios)
    return datos


def datos_especialista(**cambios):
    datos = datos_registro(
        email='luis@example.com', first_name='Luis', last_name='Pérez',
        username='luis_perez', especialidad='Fisioterapia deportiva',
        ciudad='Guadalajara', municipio='Zapopan', estado='Jalisco',
        direccion='Av. Vallarta 123', telefono='33 1234 5678',
    )
    datos.update(cambios)
    return datos


class ConsentimientoDatosSensiblesTests(TestCase):
    AVISO_ERROR = ('Debes aceptar el tratamiento de tus datos personales sensibles '
                   'para crear tu cuenta.')

    def test_paciente_con_las_dos_casillas_guarda_las_dos_fechas(self):
        respuesta = self.client.post(reverse('registro_paciente'), datos_registro())
        self.assertRedirects(respuesta, reverse('inicio'))
        usuario = Usuario.objects.get(username='ana_lopez')
        self.assertIsNotNone(usuario.terminos_aceptados_en)
        self.assertIsNotNone(usuario.datos_sensibles_aceptados_en)

    def test_paciente_sin_casilla_de_datos_sensibles_no_crea_cuenta(self):
        datos = datos_registro()
        del datos['datos_sensibles']
        respuesta = self.client.post(reverse('registro_paciente'), datos)
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Usuario.objects.exists())
        self.assertFormError(respuesta.context['form'], 'datos_sensibles', self.AVISO_ERROR)

    def test_aceptar_solo_datos_sensibles_no_basta(self):
        datos = datos_registro()
        del datos['terminos']
        self.client.post(reverse('registro_paciente'), datos)
        self.assertFalse(Usuario.objects.exists())

    def test_especialista_sin_casilla_de_datos_sensibles_no_crea_nada(self):
        datos = datos_especialista()
        del datos['datos_sensibles']
        respuesta = self.client.post(reverse('registro_especialista'), datos)
        self.assertFormError(respuesta.context['form'], 'datos_sensibles', self.AVISO_ERROR)
        self.assertFalse(Usuario.objects.exists())
        self.assertFalse(PerfilEspecialista.objects.exists())

    def test_especialista_con_las_dos_casillas_guarda_la_fecha(self):
        self.client.post(reverse('registro_especialista'), datos_especialista())
        usuario = Usuario.objects.get(username='luis_perez')
        self.assertIsNotNone(usuario.datos_sensibles_aceptados_en)

    def test_las_dos_casillas_se_muestran_separadas(self):
        for ruta in ['registro_paciente', 'registro_especialista']:
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(reverse(ruta))
                self.assertContains(respuesta, 'name="terminos"', count=1)
                self.assertContains(respuesta, 'name="datos_sensibles"', count=1)
                self.assertContains(
                    respuesta, 'Acepto el tratamiento de mis datos personales sensibles (de salud)')
                self.assertContains(
                    respuesta, f'{reverse("privacidad")}?desde={reverse(ruta)}', count=2)

    def test_el_administrador_no_puede_cambiar_las_fechas_de_aceptacion(self):
        self.assertIn('terminos_aceptados_en', UsuarioAdmin.readonly_fields)
        self.assertIn('datos_sensibles_aceptados_en', UsuarioAdmin.readonly_fields)
