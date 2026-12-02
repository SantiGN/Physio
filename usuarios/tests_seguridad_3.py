"""Seguridad 3 (chore/seguridad-3): prueba de ataque con el cliente de pruebas.

Antes de la demo, el profesor va a intentar tumbar la app. Aquí se simula lo mismo:
  - Túnel de Cloudflare: ajustes con y sin DETRAS_DE_CLOUDFLARE, IP real y falsificada.
  - Muchas peticiones seguidas desde una IP (límite general, 429).
  - Fuerza bruta al login desde muchas IP simuladas.
  - Archivos falsos: código disfrazado de foto, bombas de descompresión, datos escondidos,
    metadatos con GPS.
  - Textos enormes en chat, buscador, reseñas e incidencias.
  - Inyección (SQL y HTML) en el buscador y en la dirección.
  - Abuso de Restablecer contraseña (llenar de correos, Host falso, enlaces viejos).
  - Límites anti-spam por cuenta.
  - Acceso a datos de otros usuarios (404).
Cada prueba dice qué ataque simula y qué debe pasar.
"""
import io
import re
import smtplib
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from PIL import Image

from config.cloudflare import TunelMalConfigurado, ajustes_cloudflare, limpiar_dominio

from . import chat, limites
from .almacen import limpiar_imagen
from .models import (
    Cita, ComentarioResena, Conversacion, Incidencia, Mensaje, PerfilEspecialista, Resena,
    SolicitudVerificacion, Usuario,
)
from .tests import (
    CONTRASENA, CarpetaTemporalMixin, CitasBase, crear_cita, crear_especialista,
    imagen_en_memoria, limites_fijos,
)


def en_sesion(cliente):
    """True si el cliente quedó con sesión iniciada."""
    return '_auth_user_id' in cliente.session


# ===== 3. Detrás del túnel de Cloudflare =====

class AjustesCloudflareTests(SimpleTestCase):
    """config/cloudflare.py: lo que cambia en settings con y sin el túnel."""

    def ajustes(self, activo, dominio='algo.trycloudflare.com'):
        return ajustes_cloudflare(
            activo=activo, dominio=dominio, allowed_hosts=['127.0.0.1', 'localhost'],
            csrf_trusted_origins=[], session_cookie_secure=False, csrf_cookie_secure=False,
            sitio_url='http://127.0.0.1:8000')

    def test_sin_la_variable_no_cambia_nada(self):
        ajustes = self.ajustes(False)
        self.assertIsNone(ajustes['SECURE_PROXY_SSL_HEADER'])
        self.assertEqual(ajustes['ALLOWED_HOSTS'], ['127.0.0.1', 'localhost'])
        self.assertEqual(ajustes['CSRF_TRUSTED_ORIGINS'], [])
        self.assertFalse(ajustes['SESSION_COOKIE_SECURE'])
        self.assertFalse(ajustes['CSRF_COOKIE_SECURE'])
        self.assertEqual(ajustes['SITIO_URL'], 'http://127.0.0.1:8000')

    def test_con_la_variable_configura_el_tunel(self):
        ajustes = self.ajustes(True)
        self.assertEqual(ajustes['SECURE_PROXY_SSL_HEADER'], ('HTTP_X_FORWARDED_PROTO', 'https'))
        self.assertIn('algo.trycloudflare.com', ajustes['ALLOWED_HOSTS'])
        self.assertEqual(ajustes['CSRF_TRUSTED_ORIGINS'], ['https://algo.trycloudflare.com'])
        self.assertTrue(ajustes['SESSION_COOKIE_SECURE'])
        self.assertTrue(ajustes['CSRF_COOKIE_SECURE'])
        self.assertEqual(ajustes['SITIO_URL'], 'https://algo.trycloudflare.com')

    def test_nunca_acepta_todo_trycloudflare(self):
        """Un comodín dejaría que cualquier otro túnel se hiciera pasar por Physio."""
        for malo in ('.trycloudflare.com', '*.trycloudflare.com', 'algo.com/ruta',
                     'algo.trycloudflare.com:8000', 'a b.com'):
            with self.subTest(dominio=malo), self.assertRaises(TunelMalConfigurado):
                limpiar_dominio(malo)
        self.assertEqual(limpiar_dominio('https://Algo.TryCloudflare.com/'),
                         'algo.trycloudflare.com')

    def test_settings_actual_sin_tunel(self):
        """En las pruebas (sin la variable) no se confía en el encabezado del proxy."""
        self.assertFalse(settings.DETRAS_DE_CLOUDFLARE)
        self.assertIsNone(settings.SECURE_PROXY_SSL_HEADER)


class IpRealEnAxesTests(TestCase):
    """axes, los límites por IP y el registro usan la IP de obtener_ip()."""

    def setUp(self):
        cache.clear()
        self.ana = Usuario.objects.create_user('ana', 'ana@correo-privado.example', CONTRASENA)

    def entrar(self, contrasena, ip_cf):
        return self.client.post(reverse('entrar'), {'username': 'ana', 'password': contrasena},
                                HTTP_CF_CONNECTING_IP=ip_cf)

    @override_settings(DETRAS_DE_CLOUDFLARE=False)
    def test_sin_tunel_inventar_la_ip_no_salta_el_bloqueo(self):
        """Ataque: cambiar CF-Connecting-IP en cada intento para que axes no bloquee."""
        for numero in range(5):
            self.entrar('mala-contrasena', f'203.0.113.{numero}')
        self.entrar(CONTRASENA, '203.0.113.99')
        self.assertFalse(en_sesion(self.client))  # bloqueado: el encabezado no sirvió

    @override_settings(DETRAS_DE_CLOUDFLARE=True)
    def test_con_tunel_cada_visitante_tiene_su_ip(self):
        """Con el túnel, el bloqueo de un atacante no afecta a otra persona."""
        for _ in range(5):
            self.entrar('mala-contrasena', '203.0.113.1')
        self.entrar(CONTRASENA, '198.51.100.7')  # la dueña, desde su casa
        self.assertTrue(en_sesion(self.client))

    @override_settings(DETRAS_DE_CLOUDFLARE=True)
    def test_con_tunel_el_registro_anota_la_ip_real(self):
        with self.assertLogs('seguridad', 'WARNING') as registro:
            self.entrar('mala-contrasena', '203.0.113.50')
        self.assertIn('ip=203.0.113.50', '\n'.join(registro.output))


# ===== 9. Muchas peticiones seguidas =====

@limites_fijos
@override_settings(LIMITE_GENERAL_ACTIVO=True)
class InundacionTests(TestCase):
    def setUp(self):
        cache.clear()

    @override_settings(LIMITE_PETICIONES_POR_MINUTO=20)
    def test_una_ip_que_inunda_recibe_429_y_las_demas_siguen(self):
        respuestas = [self.client.get(reverse('ayuda')).status_code for _ in range(25)]
        self.assertEqual(respuestas[:20], [200] * 20)
        self.assertEqual(set(respuestas[20:]), {429})
        bloqueada = self.client.get(reverse('ayuda'))
        self.assertEqual(bloqueada['Retry-After'], '60')
        self.assertContains(bloqueada, 'Vas demasiado rápido', status_code=429)
        # Otra persona (otra IP) no se ve afectada
        self.assertEqual(self.client.get(reverse('ayuda'), REMOTE_ADDR='198.51.100.9')
                         .status_code, 200)

    @override_settings(LIMITE_PETICIONES_POR_MINUTO=5)
    def test_el_429_no_toca_la_base_de_datos(self):
        for _ in range(5):
            self.client.get(reverse('ayuda'))
        with self.assertNumQueries(0):
            self.assertEqual(self.client.get(reverse('inicio')).status_code, 429)

    @override_settings(LIMITE_PETICIONES_POR_MINUTO=5)
    def test_los_archivos_estaticos_no_cuentan(self):
        """Cada página pide varios CSS y JS: no deben gastar el límite de nadie."""
        for _ in range(30):
            self.assertNotEqual(self.client.get('/static/css/estilos.css').status_code, 429)
            self.assertNotEqual(self.client.get('/static/no-existe.js').status_code, 429)
        self.assertEqual(self.client.get(reverse('ayuda')).status_code, 200)

    @override_settings(LIMITE_PETICIONES_POR_MINUTO=500)
    def test_el_limite_sale_de_settings(self):
        """Con un salón detrás de la misma IP, se sube desde el .env y ya no estorba."""
        for _ in range(300):
            self.assertEqual(self.client.get(reverse('ayuda')).status_code, 200)

    def test_navegar_normal_no_llega_al_limite(self):
        for _ in range(60):  # un minuto con el chat abierto son unas 45 consultas
            self.assertEqual(self.client.get(reverse('ayuda')).status_code, 200)


@limites_fijos
class LimitesDesdeElEnvTests(TestCase):
    """LIMITE_PETICIONES_POR_MINUTO, REGISTRO_MAX_POR_HORA, ENTRAR_MAX_POR_IP y
    RECUPERAR_MAX_POR_HORA se leen del .env, con los valores de siempre por defecto."""

    def setUp(self):
        cache.clear()

    def test_settings_los_lee_del_env_con_sus_valores_por_defecto(self):
        from pathlib import Path
        codigo = Path(settings.BASE_DIR, 'config', 'settings.py').read_text('utf-8')
        for nombre, defecto in (('LIMITE_PETICIONES_POR_MINUTO', 240),
                                ('REGISTRO_MAX_POR_HORA', 10), ('ENTRAR_MAX_POR_IP', 20),
                                ('RECUPERAR_MAX_POR_HORA', 5), ('AYUDA_MAX_POR_HORA', 5)):
            with self.subTest(nombre=nombre):
                self.assertIn(f"{nombre} = config('{nombre}', default={defecto}, cast=int)",
                              codigo)

    @override_settings(ENTRAR_MAX_POR_IP=2)
    def test_entrar_usa_el_valor_de_settings(self):
        for _ in range(2):
            self.client.post(reverse('entrar'), {'username': 'x', 'password': 'y'})
        respuesta = self.client.post(reverse('entrar'), {'username': 'x', 'password': 'y'})
        self.assertEqual(respuesta.status_code, 429)

    @override_settings(REGISTRO_MAX_POR_HORA=1)
    def test_registro_usa_el_valor_de_settings(self):
        self.client.post(reverse('registro_paciente'), {})
        self.assertEqual(self.client.post(reverse('registro_paciente'), {}).status_code, 429)

    @override_settings(REGISTRO_MAX_POR_HORA=50)
    def test_registro_con_valor_alto_deja_pasar_a_un_salon(self):
        for _ in range(40):
            self.assertNotEqual(self.client.post(reverse('registro_paciente'), {})
                                .status_code, 429)

    # feature/pendientes-demo: los formularios de Ayuda también se ajustan desde el .env
    @override_settings(AYUDA_MAX_POR_HORA=2)
    def test_ayuda_usa_el_valor_de_settings(self):
        for nombre, url in (('incidencia', reverse('reportar_incidencia', args=['otro'])),
                            ('olvide_usuario', reverse('olvide_usuario')),
                            ('seguimiento', reverse('seguimiento_reporte'))):
            with self.subTest(formulario=nombre):
                for _ in range(2):
                    self.assertNotEqual(self.client.post(url, {}).status_code, 429)
                self.assertEqual(self.client.post(url, {}).status_code, 429)

    @override_settings(AYUDA_MAX_POR_HORA=100)
    def test_ayuda_con_valor_alto_deja_pasar_a_un_salon(self):
        url = reverse('olvide_usuario')
        for _ in range(40):
            self.assertNotEqual(self.client.post(url, {}).status_code, 429)


# ===== 1 y 9. Fuerza bruta al login desde muchas IP: espera creciente =====

def fallos_de(usuario, cuantos, hace_segundos=0):
    """Simula `cuantos` fallos de axes contra `usuario` desde otra IP."""
    from axes.models import AccessAttempt
    intento = AccessAttempt.objects.create(
        username=usuario, ip_address=f'203.0.113.{AccessAttempt.objects.count() + 1}',
        user_agent='atacante', failures_since_start=cuantos, get_data='', post_data='',
        http_accept='', path_info='/entrar/')
    AccessAttempt.objects.filter(pk=intento.pk).update(
        attempt_time=timezone.now() - timedelta(seconds=hace_segundos))
    return intento


@override_settings(DETRAS_DE_CLOUDFLARE=True)
@limites_fijos
class EsperaCrecienteTests(TestCase):
    """Ataque: probar contraseñas contra UNA cuenta cambiando de IP (así axes, que bloquea
    usuario + IP tras 5 fallos, nunca bloquea). Defensa: espera creciente por usuario,
    sin dejar fuera nunca al dueño."""

    def setUp(self):
        cache.clear()
        self.ana = Usuario.objects.create_user('ana', 'ana@correo-privado.example', CONTRASENA)

    def intento(self, contrasena, ip='198.51.100.1', usuario='ana', cliente=None):
        return (cliente or self.client).post(
            reverse('entrar'), {'username': usuario, 'password': contrasena},
            HTTP_CF_CONNECTING_IP=ip)

    def total_fallos(self):
        from axes.models import AccessAttempt
        return sum(AccessAttempt.objects.values_list('failures_since_start', flat=True))

    def test_la_espera_crece_y_tiene_tope(self):
        from .espera_login import ESPERA_MAXIMA, segundos_por_fallos
        self.assertEqual([segundos_por_fallos(n) for n in range(17)],
                         [0] * 10 + [1, 2, 4, 8, 16, 32, ESPERA_MAXIMA])
        self.assertEqual(segundos_por_fallos(500), ESPERA_MAXIMA)
        self.assertEqual(ESPERA_MAXIMA, 60)

    def test_un_solo_atacante_no_hace_esperar_a_la_duena(self):
        """Desde UNA IP, axes lo bloquea a los 5 fallos; la dueña entra sin esperar."""
        for _ in range(5):
            self.intento('mala', '203.0.113.1')
        self.intento(CONTRASENA, '198.51.100.7')
        self.assertTrue(en_sesion(self.client))

    def test_fallos_desde_muchas_ip_hacen_esperar(self):
        for numero in range(10):  # diez IP distintas: axes no bloquea ninguna
            self.intento('mala', f'203.0.113.{numero}')
        self.assertEqual(self.total_fallos(), 10)
        respuesta = self.intento('otra-mala', '203.0.113.99')
        self.assertContains(respuesta, 'Espera 1 segundo e', status_code=429)

    def test_mientras_espera_no_se_revisa_ni_cuenta(self):
        fallos_de('ana', 14)  # espera de 16 segundos
        for numero in range(10):
            respuesta = self.intento(f'intento-{numero}', f'203.0.113.{numero}')
            self.assertEqual(respuesta.status_code, 429)
        self.assertEqual(self.total_fallos(), 14)  # los rechazados no alargan la espera
        # Ni la contraseña correcta se revisa desde un navegador desconocido
        self.assertEqual(self.intento(CONTRASENA).status_code, 429)
        self.assertFalse(en_sesion(self.client))

    def test_el_dueno_en_un_navegador_nuevo_espera_como_mucho_un_minuto(self):
        fallos_de('ana', 300, hace_segundos=61)
        self.intento(CONTRASENA)
        self.assertTrue(en_sesion(self.client))

    def test_el_dueno_en_su_navegador_conocido_entra_aunque_lo_ataquen(self):
        self.intento(CONTRASENA)  # entra una vez: el navegador queda como conocido
        self.assertIn('physio_dispositivo', self.client.cookies)
        self.client.post(reverse('salir'))
        fallos_de('ana', 300)  # el ataque sigue: espera máxima para todos los demás
        atacante = self.client_class()
        self.assertEqual(self.intento(CONTRASENA, cliente=atacante).status_code, 429)
        self.intento(CONTRASENA)
        self.assertTrue(en_sesion(self.client))

    def test_el_navegador_conocido_igual_necesita_la_contrasena(self):
        self.intento(CONTRASENA)
        self.client.post(reverse('salir'))
        fallos_de('ana', 300)
        self.intento('mala')
        self.assertFalse(en_sesion(self.client))

    def test_la_cookie_no_se_puede_inventar_ni_sirve_la_de_otra_cuenta(self):
        Usuario.objects.create_user('beto', 'beto@correo-privado.example', CONTRASENA)
        self.intento(CONTRASENA, usuario='beto')  # el atacante entra con SU cuenta
        self.client.post(reverse('salir'))
        fallos_de('ana', 300)
        self.assertEqual(self.intento(CONTRASENA).status_code, 429)  # su cookie no vale
        self.client.cookies['physio_dispositivo'] = 'inventada:abc'
        self.assertEqual(self.intento(CONTRASENA).status_code, 429)

    def test_la_cookie_es_segura(self):
        respuesta = self.intento(CONTRASENA)
        cookie = respuesta.cookies['physio_dispositivo']
        self.assertTrue(cookie['httponly'])
        self.assertEqual(cookie['samesite'], 'Lax')
        self.assertNotIn('ana', cookie.value)

    def test_el_aviso_no_revela_si_el_usuario_existe(self):
        fallos_de('ana', 14)
        fallos_de('no-existe', 14)
        a = self.intento('mala', usuario='ana')
        b = self.intento('mala', usuario='no-existe')
        self.assertEqual(a.status_code, b.status_code)
        self.assertEqual(a.status_code, 429)

    def test_otro_usuario_no_se_ve_afectado(self):
        beto = Usuario.objects.create_user('beto', 'beto@correo-privado.example', CONTRASENA)
        fallos_de('ana', 300)
        self.intento(CONTRASENA, usuario='beto')
        self.assertEqual(int(self.client.session['_auth_user_id']), beto.pk)

    def test_desbloquear_con_el_comando_de_axes(self):
        from django.core.management import call_command
        fallos_de('ana', 300)
        self.assertEqual(self.intento(CONTRASENA).status_code, 429)
        call_command('axes_reset_username', 'ana', stdout=io.StringIO())
        self.intento(CONTRASENA)
        self.assertTrue(en_sesion(self.client))

    def test_desbloquear_desde_el_panel(self):
        admin = Usuario.objects.create_superuser('jefa', 'jefa@x.example', CONTRASENA)
        fallos_de('ana', 300)
        panel = self.client_class()
        panel.force_login(admin)
        respuesta = panel.post(reverse('admin:usuarios_usuario_changelist'), {
            'action': 'quitar_espera_login', '_selected_action': [self.ana.pk]}, follow=True)
        self.assertContains(respuesta, 'Se quitó la espera de inicio de sesión de 1 cuenta')
        self.intento(CONTRASENA)
        self.assertTrue(en_sesion(self.client))


@override_settings(DETRAS_DE_CLOUDFLARE=True)
@limites_fijos
class EsperaEnElPanelTests(TestCase):
    """El inicio de sesión del panel interno tiene la misma espera, y el doble factor
    se sigue pidiendo aunque el navegador sea conocido."""

    def setUp(self):
        cache.clear()
        self.admin = Usuario.objects.create_superuser('jefa', 'jefa@x.example', CONTRASENA)
        self.url = reverse('admin:login')

    def entrar(self, contrasena=CONTRASENA):
        return self.client.post(self.url, {'username': 'jefa', 'password': contrasena,
                                           'next': reverse('admin:index')},
                                HTTP_CF_CONNECTING_IP='198.51.100.1')

    def test_atacado_hace_esperar_sin_revisar(self):
        fallos_de('jefa', 300)
        respuesta = self.entrar()
        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(en_sesion(self.client))
        self.assertContains(self.client.get(respuesta['Location']), 'Espera 60 segundos')

    @override_settings(DOBLE_FACTOR_ADMIN=True)
    def test_navegador_conocido_entra_pero_igual_pide_el_doble_factor(self):
        self.entrar()
        self.assertIn('physio_dispositivo', self.client.cookies)
        self.client.post(reverse('admin:logout'))
        fallos_de('jefa', 300)
        self.entrar()
        self.assertTrue(en_sesion(self.client))
        panel = self.client.get(reverse('admin:index'))
        self.assertEqual(panel.status_code, 302)
        self.assertIn('/doble-factor/', panel['Location'])

# ===== 5 y 9. Archivos falsos =====

def png(ancho, alto, modo='RGB', **opciones):
    salida = io.BytesIO()
    Image.new(modo, (ancho, alto), 'white').save(salida, 'PNG', **opciones)
    return salida.getvalue()


def subido(datos, nombre='foto.png', tipo='image/png'):
    return SimpleUploadedFile(nombre, datos, content_type=tipo)


class ArchivosFalsosTests(SimpleTestCase):
    """limpiar_imagen(): solo imágenes de verdad, de medidas razonables y sin nada escondido."""

    def rechazada(self, archivo):
        with self.assertRaises(ValidationError):
            limpiar_imagen(archivo)

    def test_codigo_disfrazado_de_foto(self):
        for datos, nombre in ((b'<?php system($_GET["c"]); ?>', 'foto.jpg'),
                              (b'MZ\x90\x00 programa de windows', 'foto.png'),
                              (b'<svg onload="alert(1)"/>', 'foto.png'),
                              (b'%PDF-1.4 falso', 'foto.jpg'),
                              (b'', 'foto.jpg')):
            with self.subTest(nombre=nombre, inicio=datos[:5]):
                self.rechazada(subido(datos, nombre, 'image/jpeg'))

    def test_extension_de_png_pero_es_jpg_se_acepta_por_su_contenido(self):
        """Lo que manda es el contenido, no el nombre: un JPG llamado .png se guarda como JPG."""
        resultado = limpiar_imagen(imagen_en_memoria('JPEG', 'foto.png'))
        self.assertTrue(resultado.name.endswith('.jpg'))

    def test_bomba_de_descompresion_y_medidas_absurdas(self):
        for ancho, alto in ((12_000, 100), (100, 12_000), (9_000, 9_000)):
            with self.subTest(medidas=(ancho, alto)):
                self.rechazada(subido(png(ancho, alto, '1')))

    def test_imagen_diminuta(self):
        self.rechazada(subido(png(1, 1)))

    def test_imagen_grande_se_reduce(self):
        resultado = limpiar_imagen(subido(png(4000, 3200)))
        with Image.open(resultado) as imagen:
            self.assertLessEqual(max(imagen.size), 3000)

    def test_datos_escondidos_al_final_se_eliminan(self):
        """Un ZIP o un script pegado detrás de una foto real (archivo "políglota")."""
        escondido = b'PK\x03\x04<script>alert(1)</script>SECRETO'
        resultado = limpiar_imagen(subido(png(40, 40) + escondido))
        self.assertNotIn(b'SECRETO', resultado.read())

    def test_jpg_sin_gps_ni_marca_del_celular(self):
        resultado = limpiar_imagen(imagen_en_memoria(con_gps=True))
        datos = resultado.read()
        self.assertNotIn(b'CelularDePrueba', datos)
        with Image.open(io.BytesIO(datos)) as imagen:
            self.assertFalse(imagen.getexif())
            self.assertNotIn('exif', imagen.info)

    def test_png_sin_textos_ni_perfil_de_color(self):
        from PIL.PngImagePlugin import PngInfo
        info = PngInfo()
        info.add_text('Comment', 'ubicacion: 19.43,-99.13')
        datos = png(40, 40, pnginfo=info, icc_profile=b'perfil-falso')
        resultado = limpiar_imagen(subido(datos)).read()
        self.assertNotIn(b'19.43', resultado)
        with Image.open(io.BytesIO(resultado)) as imagen:
            self.assertNotIn('icc_profile', imagen.info)
            self.assertNotIn('Comment', imagen.info)


class SubirArchivosFalsosTests(CarpetaTemporalMixin, TestCase):
    """Lo mismo, pero por la página: nada se guarda en el disco."""

    def setUp(self):
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')
        self.client.force_login(self.perfil.usuario)

    def test_foto_de_perfil_falsa_no_se_guarda(self):
        for archivo in (subido(b'<?php echo 1; ?>', 'foto.jpg', 'image/jpeg'),
                        subido(png(12_000, 10, '1'))):
            with self.subTest(archivo=archivo.name):
                respuesta = self.client.post(reverse('subir_foto'), {'foto': archivo})
                self.assertEqual(respuesta.status_code, 400)
        self.perfil.refresh_from_db()
        self.assertFalse(self.perfil.foto)
        self.assertEqual(self.archivos_guardados(), [])


# ===== 9. Textos enormes e inyección =====

class TextosEnormesEInyeccionTests(CitasBase):
    def setUp(self):
        super().setUp()
        cache.clear()

    def test_mensaje_de_chat_enorme_no_se_guarda(self):
        self.client.force_login(self.ana)
        respuesta = self.client.post(reverse('chat_especialista', args=[self.luis.pk]),
                                     {'texto': 'a' * 100_000})
        self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Mensaje.objects.exists())

    def test_busqueda_enorme_se_recorta(self):
        respuesta = self.client.get(reverse('inicio'), {'q': 'a ' * 5000})
        self.assertEqual(respuesta.status_code, 200)
        self.assertLessEqual(len(respuesta.context['q']), 100)

    def test_busqueda_larga_se_recorta(self):
        respuesta = self.client.get(reverse('buscar_especialistas'), {'q': 'luis ' * 60})
        self.assertEqual(respuesta.status_code, 200)
        self.assertLessEqual(len(respuesta.context['q']), 100)

    def test_inyeccion_sql_y_html_en_el_buscador(self):
        for texto in ("' OR 1=1 --", '"; DROP TABLE usuarios_usuario; --',
                      '%', '_', "luis' UNION SELECT password FROM usuarios_usuario --",
                      '<script>alert(1)</script>', '{{ settings.SECRET_KEY }}'):
            with self.subTest(texto=texto):
                respuesta = self.client.get(reverse('buscar_especialistas'), {'q': texto})
                self.assertEqual(respuesta.status_code, 200)
                html = respuesta.content.decode()
                self.assertNotIn('<script>alert(1)</script>', html)
                self.assertNotIn('pbkdf2', html)
                self.assertNotIn(settings.SECRET_KEY, html)
                # Ningún especialista "aparece" por la inyección (el texto es solo texto;
                # % y _ no son comodines)
                self.assertEqual(respuesta.context['pagina'].paginator.count, 0)
        self.assertTrue(Usuario.objects.filter(username='ana').exists())  # la tabla sigue

    def test_inyeccion_en_la_direccion(self):
        for ruta in ("/especialistas/1'%20OR%201=1/", '/especialistas/99999999999999999999999/',
                     '/especialistas/-1/', '/chat/1%3BDROP/', '/documentos/1/../../.env',
                     '/mis-citas/0/cancelar/', '/%00/', '/ayuda/reportar/..%2F..%2Fadmin/'):
            with self.subTest(ruta=ruta):
                self.assertIn(self.client.get(ruta).status_code, (301, 302, 400, 404, 405))

    def test_parametros_raros_no_rompen_nada(self):
        for parametros in ({'pagina': '-1'}, {'pagina': '99999999'}, {'pagina': 'abc'},
                           {'estado': 'x' * 300}, {'especialidad': "' OR '1'='1"},
                           {'desde': 'javascript:alert(1)'}):
            with self.subTest(parametros=parametros):
                self.assertEqual(self.client.get(reverse('buscar_especialistas'), parametros)
                                 .status_code, 200)
        perfil = self.client.get(reverse('perfil_especialista', args=[self.luis.pk]),
                                 {'desde': 'javascript:alert(1)'})
        self.assertNotIn('javascript:alert', perfil.content.decode())


# ===== 8 y 9. Restablecer contraseña =====

ENLACE = re.compile(r'(https?://[^\s"<]+/recuperar-contrasena/[^\s"<]+/[^\s"<]+/)')


@override_settings(SITIO_URL='https://physio.example')
@limites_fijos
class RecuperarContrasenaTests(TestCase):
    def setUp(self):
        cache.clear()
        self.ana = Usuario.objects.create_user(
            'ana', 'ana@correo-privado.example', CONTRASENA, first_name='Ana')
        self.url = reverse('recuperar_contrasena')

    def pedir(self, correo='ana@correo-privado.example', **extra):
        return self.client.post(self.url, {'email': correo}, **extra)

    def test_correo_en_espanol_con_html_texto_y_physio(self):
        self.assertRedirects(self.pedir(), reverse('recuperar_enviado'))
        self.assertEqual(len(mail.outbox), 1)
        correo = mail.outbox[0]
        self.assertEqual(correo.to, ['ana@correo-privado.example'])
        self.assertIn('Physio', correo.subject)
        self.assertIn('restablece tu contraseña', correo.subject)
        self.assertIn('Physio', correo.from_email)
        self.assertIn('Hola Ana', correo.body)
        self.assertIn('caduca en 60 minutos y solo sirve una vez', correo.body)
        html, tipo = correo.alternatives[0]
        self.assertEqual(tipo, 'text/html')
        self.assertIn('lang="es-MX"', html)
        self.assertIn('Elegir contraseña nueva', html)
        self.assertNotIn('<script', html)
        # El mismo enlace en las dos versiones, con el dominio correcto
        enlace = ENLACE.search(correo.body).group(1)
        self.assertTrue(enlace.startswith('https://physio.example/recuperar-contrasena/'))
        self.assertIn(enlace, html)

    @override_settings(ALLOWED_HOSTS=['testserver', 'otro.example'])
    def test_el_host_de_la_peticion_no_cambia_el_enlace(self):
        """Ataque: mandar Host: otro.example para que el enlace apunte a otro sitio."""
        self.pedir(HTTP_HOST='otro.example')
        self.assertNotIn('otro.example', mail.outbox[0].body)
        self.assertIn('https://physio.example/', mail.outbox[0].body)

    def test_host_falso_se_rechaza(self):
        self.assertEqual(self.pedir(HTTP_HOST='atacante.example').status_code, 400)
        self.assertEqual(mail.outbox, [])

    def test_misma_pantalla_exista_o_no_el_correo(self):
        existe = self.pedir()
        cache.clear()
        no_existe = self.pedir('nadie@correo-privado.example')
        self.assertEqual(existe.status_code, no_existe.status_code)
        self.assertEqual(existe['Location'], no_existe['Location'])
        self.assertEqual(len(mail.outbox), 1)  # solo a la cuenta que existe

    def test_no_se_puede_llenar_de_correos_a_alguien(self):
        """Ataque: pedir el enlace una y otra vez (desde distintas IP) para el mismo correo."""
        for numero in range(10):
            respuesta = self.pedir(REMOTE_ADDR=f'198.51.100.{numero}')
            self.assertRedirects(respuesta, reverse('recuperar_enviado'),
                                 fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), limites.RECUPERAR_POR_CORREO_POR_HORA)

    def test_limite_por_ip(self):
        for numero in range(settings.RECUPERAR_MAX_POR_HORA):
            self.pedir(f'persona{numero}@correo-privado.example')
        self.assertEqual(self.pedir('otra@correo-privado.example').status_code, 429)

    def test_el_enlace_caduca_en_una_hora(self):
        self.assertEqual(settings.PASSWORD_RESET_TIMEOUT, 3600)
        token = default_token_generator.make_token(self.ana)
        despues = timezone.now().replace(tzinfo=None) + timedelta(minutes=61)
        with mock.patch.object(type(default_token_generator), '_now', return_value=despues):
            self.assertFalse(default_token_generator.check_token(self.ana, token))
        self.assertTrue(default_token_generator.check_token(self.ana, token))

    def test_el_enlace_sirve_una_sola_vez(self):
        self.pedir()
        ruta = ENLACE.search(mail.outbox[0].body).group(1).replace('https://physio.example', '')
        formulario = self.client.get(ruta, follow=True)
        self.assertTrue(formulario.context['validlink'])
        nueva = 'Otra-Contrasena-2026'
        self.client.post(formulario.redirect_chain[-1][0],
                         {'new_password1': nueva, 'new_password2': nueva})
        self.ana.refresh_from_db()
        self.assertTrue(self.ana.check_password(nueva))
        otra_vez = self.client.get(ruta, follow=True)
        self.assertFalse(otra_vez.context['validlink'])

    def test_token_inventado_no_sirve(self):
        uid = urlsafe_base64_encode(force_bytes(self.ana.pk))
        respuesta = self.client.get(
            reverse('recuperar_confirmar', args=[uid, 'abc-123456']), follow=True)
        self.assertFalse(respuesta.context['validlink'])

    def test_si_el_envio_falla_la_pagina_no_se_cae_y_se_registra(self):
        falla = smtplib.SMTPAuthenticationError(535, b'ana@correo-privado.example rechazada')
        with mock.patch('usuarios.correo.EmailMultiAlternatives.send', side_effect=falla), \
                self.assertLogs('seguridad', 'ERROR') as registro:
            respuesta = self.pedir()
        self.assertRedirects(respuesta, reverse('recuperar_enviado'))
        linea = '\n'.join(registro.output)
        self.assertIn('correo_fallido', linea)
        self.assertIn('tipo=recuperar_contrasena', linea)
        self.assertIn('SMTPAuthenticationError', linea)
        self.assertNotIn('ana@', linea)  # nunca la dirección

    @override_settings(CORREO_EN_SEGUNDO_PLANO=True)
    def test_el_envio_va_en_otro_hilo(self):
        """Así la respuesta tarda lo mismo exista o no la cuenta."""
        with mock.patch('usuarios.correo.threading.Thread') as hilo:
            self.pedir()
        hilo.assert_called_once()
        self.assertTrue(hilo.call_args.kwargs['daemon'])
        hilo.return_value.start.assert_called_once()

    def test_en_pruebas_el_correo_va_a_memoria(self):
        self.assertEqual(settings.MAILERS['default']['BACKEND'],
                         'django.core.mail.backends.locmem.EmailBackend')


# ===== 4. Límites anti-spam por cuenta =====

class LimitesPorCuentaTests(CitasBase):
    def setUp(self):
        super().setUp()
        cache.clear()

    def completadas(self, paciente, cuantas, dia=16):
        return [crear_cita(paciente, self.luis, f'2026-11-{dia:02d} {9 + n:02d}:00',
                           Cita.Estado.COMPLETADA) for n in range(cuantas)]

    def test_mensajes_por_dia(self):
        conversacion = Conversacion.objects.create(paciente=self.ana,
                                                   especialista=self.luis.usuario)
        Mensaje.objects.bulk_create(
            Mensaje(conversacion=conversacion, remitente=self.ana, texto='hola')
            for _ in range(limites.MENSAJES_POR_DIA))
        # Fueron hace dos horas: el límite por minuto ya no aplica, el del día sí
        Mensaje.objects.update(fecha_hora=timezone.now() - timedelta(hours=2))
        self.client.force_login(self.ana)
        respuesta = self.client.post(reverse('chat_conversacion', args=[conversacion.pk]),
                                     {'texto': 'uno más'})
        self.assertContains(respuesta, 'máximo de mensajes por hoy', status_code=429)
        self.assertEqual(Mensaje.objects.count(), limites.MENSAJES_POR_DIA)

    def test_resenas_por_dia(self):
        citas = self.completadas(self.ana, limites.RESENAS_POR_DIA + 1)
        for cita in citas[:-1]:
            Resena.objects.create(cita=cita, calificacion=5)
        self.client.force_login(self.ana)
        respuesta = self.client.post(reverse('calificar_cita', args=[citas[-1].pk]),
                                     {'calificacion': 4, 'comentario': 'Bien'})
        self.assertContains(respuesta, 'Ya publicaste varias reseñas hoy', status_code=429)
        self.assertFalse(Resena.objects.filter(cita=citas[-1]).exists())

    def test_comentarios_por_hora(self):
        resenas = [Resena.objects.create(cita=cita, calificacion=5)
                   for cita in self.completadas(self.ana, limites.COMENTARIOS_POR_HORA + 1)]
        self.completadas(self.beto, 1, dia=17)
        for resena in resenas[:-1]:
            ComentarioResena.objects.create(resena=resena, paciente=self.beto, comentario='Sí')
        self.client.force_login(self.beto)
        respuesta = self.client.post(reverse('comentar_resena', args=[resenas[-1].pk]),
                                     {'comentario': 'Otro'}, follow=True)
        self.assertContains(respuesta, 'muchos comentarios en poco tiempo')
        self.assertFalse(ComentarioResena.objects.filter(resena=resenas[-1]).exists())

    @mock.patch('usuarios.limites.INCIDENCIAS_POR_DIA', 0)
    def test_incidencias_por_cuenta(self):
        self.client.force_login(self.ana)
        respuesta = self.client.post(
            reverse('reportar_incidencia', args=['fallo']),
            {'descripcion': 'Algo falló al abrir la página', 'correo_contacto': 'ana@x.example'})
        self.assertContains(respuesta, 'Ya nos enviaste varios reportes hoy', status_code=429)
        self.assertFalse(Incidencia.objects.exists())

    @mock.patch('usuarios.limites.SOLICITUDES_VERIFICACION_POR_DIA', 0)
    def test_solicitudes_de_verificacion(self):
        perfil = crear_especialista('nuevo', 'Nuevo', 'Pérez',
                                    verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(perfil.usuario)
        respuesta = self.client.post(reverse('enviar_documentos'), {
            'numero_cedula': '1234567', 'ruta_titulo': imagen_en_memoria(),
            'ruta_cedula': imagen_en_memoria()}, follow=True)
        self.assertContains(respuesta, 'Ya enviaste tus documentos varias veces hoy')
        self.assertFalse(SolicitudVerificacion.objects.filter(
            especialista=perfil.usuario).exists())

    def test_los_numeros_viven_en_limites(self):
        self.assertEqual(chat.MAX_MENSAJES_POR_MINUTO, limites.MENSAJES_POR_MINUTO)
        from . import reportes
        self.assertEqual(reportes.MAX_REPORTES_POR_DIA, limites.REPORTES_POR_DIA)


# ===== 6. Consultas pesadas =====

class ConsultasPesadasTests(CitasBase):
    def test_la_lista_del_chat_tiene_tope(self):
        self.assertLessEqual(chat.CONVERSACIONES_EN_LISTA, 100)
        especialistas = [crear_especialista(f'esp{n}', 'Esp', f'N{n}').usuario for n in range(3)]
        for especialista in especialistas:
            Conversacion.objects.create(paciente=self.ana, especialista=especialista)
        self.client.force_login(self.ana)
        with mock.patch('usuarios.chat.CONVERSACIONES_EN_LISTA', 2):
            respuesta = self.client.get(reverse('chat'))
        self.assertEqual(len(respuesta.context['conversaciones']), 2)

    def test_consulta_del_panel_tambien_tiene_tope(self):
        """La búsqueda del panel de Django no tiene largo máximo propio: el tope de la
        dirección (CONSULTA_MAX_CARACTERES) la corta antes de llegar a la base."""
        admin = Usuario.objects.create_superuser('admin', 'admin@x.example', CONTRASENA)
        self.client.force_login(admin)
        url = reverse('admin:usuarios_usuario_changelist')
        self.assertEqual(self.client.get(url, {'q': 'x ' * 1500}).status_code, 400)
        self.assertEqual(self.client.get(url, {'q': 'ana'}).status_code, 200)


# ===== 9. Acceso a datos de otros usuarios =====

class DatosDeOtrosTests(CitasBase):
    """Ataque: cambiar el número de la dirección para ver o cambiar lo de otra persona."""

    def test_otro_paciente_recibe_404(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)
        completada = crear_cita(self.ana, self.luis, '2026-11-16 09:00', Cita.Estado.COMPLETADA)
        conversacion = Conversacion.objects.create(paciente=self.ana,
                                                   especialista=self.luis.usuario)
        self.client.force_login(self.beto)
        for metodo, url in (
                ('get', reverse('chat_conversacion', args=[conversacion.pk])),
                ('get', reverse('chat_nuevos', args=[conversacion.pk]) + '?despues=0'),
                ('post', reverse('chat_conversacion', args=[conversacion.pk])),
                ('get', reverse('reprogramar_cita', args=[cita.pk])),
                ('post', reverse('cancelar_cita', args=[cita.pk])),
                ('get', reverse('calificar_cita', args=[completada.pk])),
                ('post', reverse('calificar_cita', args=[completada.pk])),
                ('get', reverse('reportar_chat', args=[conversacion.pk]))):
            with self.subTest(url=url, metodo=metodo):
                datos = {'texto': 'hola', 'calificacion': 1} if metodo == 'post' else None
                respuesta = getattr(self.client, metodo)(url, datos)
                self.assertEqual(respuesta.status_code, 404)
        cita.refresh_from_db()
        self.assertEqual(cita.estado, Cita.Estado.CONFIRMADA)
        self.assertFalse(Mensaje.objects.exists())
        self.assertFalse(Resena.objects.exists())

    def test_otro_especialista_recibe_404(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        marta = crear_especialista('marta', 'Marta', 'Ruiz')
        self.client.force_login(marta.usuario)
        for accion in ('confirmar', 'rechazar', 'cancelar'):
            with self.subTest(accion=accion):
                self.assertEqual(self.client.post(
                    reverse('responder_cita', args=[cita.pk, accion])).status_code, 404)
        cita.refresh_from_db()
        self.assertEqual(cita.estado, Cita.Estado.SOLICITADA)

    def test_ninguna_ruta_publica_devuelve_usuarios_en_json(self):
        for url in (reverse('inicio'), reverse('buscar_especialistas'),
                    reverse('perfil_especialista', args=[self.luis.pk])):
            with self.subTest(url=url):
                html = self.client.get(url).content.decode()
                self.assertNotIn('luis@correo-privado.example', html)
                self.assertNotIn('ana@correo-privado.example', html)
