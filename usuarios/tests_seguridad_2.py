"""Segunda revisión de seguridad (rama chore/seguridad-2).

Correr solo estas: python manage.py test usuarios.tests_seguridad_2 --noinput

  CuentasTests            no revelar qué cuentas existen, sesión nueva al entrar, salir la
                          invalida, cookies y reglas de contraseña
  DobleFactorTests        código TOTP obligatorio para el panel (solo staff)
  EncabezadosTests        encabezados de seguridad con DEBUG=False
  AccesoAjenoExtraTests   IDOR: lo que faltaba en tests_seguridad.py
  CifradoIncidenciasTests imágenes de incidencias y evidencia cifradas, y el comando
  RegistroSeguridadTests  el logger "seguridad" anota lo que debe y nada sensible
  RespaldoTests           comando respaldar (sin correr mysqldump de verdad)
  RecordatoriosTests      el comando programado no manda duplicados
  AjustesTests            el doble factor sí está encendido fuera de las pruebas
"""
import io
import logging
import os
import shutil
import subprocess  # nosec B404 - solo para leer los ajustes con un Python nuevo
import sys
import tempfile
import time
import zipfile
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

import pyotp
from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.auth.hashers import make_password as make_password_real
from django.contrib.sessions.models import Session
from django.core import mail
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from . import agenda, doble_factor, legal
from .almacen import DocumentoNoDescifrable, almacen_cifrado, descifrar
from .forms import AVISO_CORREO_NO_DISPONIBLE
from .models import (
    Cita, CodigoRespaldo, Conversacion, DobleFactor, ImagenIncidencia, Incidencia,
    Notificacion, PerfilEspecialista, Resena, SolicitudVerificacion, Usuario,
)
from .registro_seguridad import limpiar, registrar
from .tests import (
    CONTRASENA, crear_especialista, datos_registro, imagen_en_memoria, limites_fijos)

CLAVE_A = Fernet.generate_key().decode()
CLAVE_B = Fernet.generate_key().decode()


def crear_usuario(usuario, rol=Usuario.Rol.PACIENTE, **datos):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=usuario.capitalize(), last_name='Prueba', rol=rol, **datos)


def crear_admin(usuario='jefa'):
    return crear_usuario(usuario, Usuario.Rol.ADMIN, is_staff=True, is_superuser=True)


class CarpetaPrivadaTemporal:
    """Carpeta privada temporal y clave A en cada prueba (nunca toca tus archivos)."""

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        self.carpeta = tempfile.mkdtemp(prefix='physio-seg2-')
        self.addCleanup(shutil.rmtree, self.carpeta, ignore_errors=True)
        for ajuste in (override_settings(DOCUMENTOS_PRIVADOS_ROOT=self.carpeta),
                       override_settings(DOCUMENTOS_CLAVE=CLAVE_A)):
            ajuste.enable()
            self.addCleanup(ajuste.disable)

    def en_disco(self, subcarpeta=''):
        base = Path(self.carpeta) / subcarpeta
        return sorted(p for p in base.rglob('*') if p.is_file()) if base.is_dir() else []


# ===================================================================
# 1. Cuentas y sesiones
# ===================================================================

class CuentasTests(TestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.ana = crear_usuario('ana')

    def entrar(self, usuario, contrasena):
        return self.client.post(reverse('entrar'), {'username': usuario, 'password': contrasena})

    def test_entrar_da_el_mismo_mensaje_si_el_usuario_no_existe(self):
        mala = self.entrar('ana', 'contrasena-mala')
        no_existe = self.entrar('nadie_aqui', 'contrasena-mala')
        self.assertEqual(mala.status_code, no_existe.status_code)
        self.assertEqual(mala.context['form'].non_field_errors(),
                         no_existe.context['form'].non_field_errors())
        self.assertContains(no_existe, 'Usuario o contraseña incorrectos.')

    def test_entrar_con_un_usuario_que_no_existe_tambien_cifra_una_contrasena(self):
        """Django cifra una contraseña de mentira cuando el usuario no existe: así tarda lo
        mismo que con uno que sí existe (el tiempo no delata nada)."""
        with mock.patch('django.contrib.auth.hashers.MD5PasswordHasher.encode',
                        autospec=True, side_effect=lambda *a, **k: 'md5$x$y') as cifrado:
            self.entrar('nadie_aqui', 'contrasena-mala')
        self.assertTrue(cifrado.called)

    def test_cuenta_desactivada_da_el_mismo_mensaje(self):
        self.ana.is_active = False
        self.ana.save()
        respuesta = self.entrar('ana', CONTRASENA)
        self.assertContains(respuesta, 'Usuario o contraseña incorrectos.')

    def test_recuperar_contrasena_responde_igual_exista_o_no_el_correo(self):
        existe = self.client.post(reverse('recuperar_contrasena'),
                                  {'email': 'ana@correo-privado.example'})
        no_existe = self.client.post(reverse('recuperar_contrasena'),
                                     {'email': 'nadie@correo-privado.example'})
        self.assertEqual(existe.status_code, 302)
        self.assertEqual(existe['Location'], no_existe['Location'])
        self.assertEqual(len(mail.outbox), 1)  # solo le llega a quien sí existe

    def test_registro_con_correo_usado_no_dice_ya_existe_y_cifra_igual(self):
        with mock.patch('usuarios.forms.make_password', wraps=make_password_real) as cifrado:
            respuesta = self.client.post(reverse('registro_paciente'), datos_registro(
                email='ANA@correo-privado.example', username='otra_ana'))
        self.assertFormError(respuesta.context['form'], 'email', AVISO_CORREO_NO_DISPONIBLE)
        self.assertNotContains(respuesta, 'Ya existe una cuenta')
        self.assertTrue(cifrado.called)
        self.assertEqual(Usuario.objects.count(), 1)

    def test_al_entrar_cambia_el_id_de_la_sesion(self):
        sesion = self.client.session
        sesion['algo'] = 1
        sesion.save()
        antes = sesion.session_key
        self.entrar('ana', CONTRASENA)
        despues = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        self.assertNotEqual(antes, despues)
        self.assertFalse(Session.objects.filter(session_key=antes).exists())

    def test_salir_borra_la_sesion_del_servidor(self):
        self.entrar('ana', CONTRASENA)
        clave = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        self.client.post(reverse('salir'))
        self.assertFalse(Session.objects.filter(session_key=clave).exists())
        # Alguien que copió la cookie vieja ya no entra
        otro = Client()
        otro.cookies[settings.SESSION_COOKIE_NAME] = clave
        respuesta = otro.get(reverse('mi_cuenta'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse('entrar'), respuesta['Location'])

    def test_salir_solo_por_post(self):
        self.entrar('ana', CONTRASENA)
        self.assertEqual(self.client.get(reverse('salir')).status_code, 405)

    def test_cookies_seguras(self):
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertTrue(settings.CSRF_COOKIE_HTTPONLY)
        self.assertEqual(settings.SESSION_COOKIE_SAMESITE, 'Lax')
        self.assertEqual(settings.CSRF_COOKIE_SAMESITE, 'Lax')
        respuesta = self.entrar('ana', CONTRASENA)
        cookie = respuesta.cookies[settings.SESSION_COOKIE_NAME]
        self.assertTrue(cookie['httponly'])
        self.assertEqual(cookie['samesite'], 'Lax')

    def test_cookie_secure_con_debug_false_por_defecto(self):
        """settings.py: SESSION_COOKIE_SECURE = config(..., default=not DEBUG)."""
        codigo = (Path(settings.BASE_DIR) / 'config' / 'settings.py').read_text(encoding='utf-8')
        self.assertIn("SESSION_COOKIE_SECURE = config('SESSION_COOKIE_SECURE', default=not DEBUG", codigo)
        self.assertIn("CSRF_COOKIE_SECURE = config('CSRF_COOKIE_SECURE', default=not DEBUG", codigo)
        with override_settings(SESSION_COOKIE_SECURE=True):
            respuesta = self.entrar('ana', CONTRASENA)
        self.assertTrue(respuesta.cookies[settings.SESSION_COOKIE_NAME]['secure'])

    def test_reglas_de_contrasena(self):
        casos = {
            'Corta-9ch': 'demasiado corta',          # 9 caracteres
            'password123': 'muy común',
            '12345678901': 'totalmente numérica',
            'otra_ana_2026': 'muy similar',          # parecida al usuario
        }
        for contrasena, aviso in casos.items():
            with self.subTest(contrasena=contrasena):
                respuesta = self.client.post(reverse('registro_paciente'), datos_registro(
                    email='nueva@example.com', username='otra_ana', password=contrasena))
                self.assertEqual(respuesta.status_code, 200)
                errores = ' '.join(respuesta.context['form'].errors.get('password', []))
                self.assertIn(aviso, errores)
        self.assertEqual(Usuario.objects.count(), 1)
        respuesta = self.client.post(reverse('registro_paciente'), datos_registro(
            email='nueva@example.com', username='otra_ana', password='Rodilla-Sana-26'))
        self.assertEqual(respuesta.status_code, 302)  # 15 caracteres, no común: sí

    def test_el_texto_de_ayuda_dice_10_caracteres(self):
        respuesta = self.client.get(reverse('registro_paciente'))
        self.assertContains(respuesta, 'Al menos 10 caracteres')
        self.assertNotContains(respuesta, 'Al menos 8 caracteres')


# ===================================================================
# 2. Doble factor del administrador
# ===================================================================

@override_settings(DOBLE_FACTOR_ADMIN=True)
class DobleFactorTests(CarpetaPrivadaTemporal, TestCase):

    def setUp(self):
        super().setUp()
        self.admin = crear_admin()
        self.panel = reverse('admin:index')

    def activar(self, cliente=None):
        """Hace el alta completa como lo haría la persona. Devuelve (secreto, códigos)."""
        cliente = cliente or self.client
        cliente.force_login(self.admin)
        cliente.get(reverse('doble_factor_activar'))
        secreto = descifrar(
            cliente.session[doble_factor.CLAVE_SECRETO_PENDIENTE].encode()).decode()
        respuesta = cliente.post(reverse('doble_factor_activar'),
                                 {'codigo': pyotp.TOTP(secreto).now()})
        self.assertEqual(respuesta.status_code, 302)
        codigos = cliente.get(reverse('doble_factor_codigos')).context['codigos']
        return secreto, codigos

    def codigo_siguiente(self, secreto, periodos=1):
        """El código de dentro de N periodos de 30 s (el actual ya se usó al activar)."""
        momento = time.time() + 30 * periodos
        return pyotp.TOTP(secreto).at(momento), momento

    def nueva_sesion(self):
        cliente = Client()
        cliente.force_login(self.admin)
        return cliente

    def test_sin_doble_factor_el_panel_manda_a_activarlo(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse('admin:usuarios_usuario_changelist'))
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(respuesta['Location'].startswith(reverse('doble_factor_activar')))
        self.assertIn('next=', respuesta['Location'])

    def test_activar_muestra_qr_y_clave_y_no_se_guarda_en_cache(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse('doble_factor_activar'))
        self.assertContains(respuesta, 'src="data:image/png;base64,')
        self.assertIn('no-store', respuesta['Cache-Control'])
        self.assertFalse(DobleFactor.objects.exists())  # aún no: falta el primer código

    def test_activar_con_codigo_correcto_entra_y_da_10_codigos_una_vez(self):
        secreto, codigos = self.activar()
        self.assertEqual(len(codigos), doble_factor.CODIGOS_DE_RESPALDO)
        self.assertEqual(len(set(codigos)), len(codigos))
        self.assertIsNone(self.client.get(reverse('doble_factor_codigos')).context['codigos'])
        self.assertEqual(self.client.get(self.panel).status_code, 200)

    def test_activar_con_codigo_incorrecto_no_activa(self):
        self.client.force_login(self.admin)
        self.client.get(reverse('doble_factor_activar'))
        respuesta = self.client.post(reverse('doble_factor_activar'), {'codigo': '000000'})
        self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(DobleFactor.objects.exists())

    def test_la_semilla_se_guarda_cifrada(self):
        secreto, _ = self.activar()
        guardado = DobleFactor.objects.get().secreto_cifrado
        self.assertNotIn(secreto, guardado)
        self.assertTrue(guardado.startswith('gAAAA'))
        # Los códigos de respaldo tampoco están en la base: solo su huella
        huellas = set(CodigoRespaldo.objects.values_list('huella', flat=True))
        self.assertEqual(len(huellas), doble_factor.CODIGOS_DE_RESPALDO)

    def test_sesion_nueva_pide_codigo_y_lo_acepta(self):
        secreto, _ = self.activar()
        cliente = self.nueva_sesion()
        respuesta = cliente.get(self.panel)
        self.assertTrue(respuesta['Location'].startswith(reverse('doble_factor_verificar')))
        codigo, momento = self.codigo_siguiente(secreto)
        with mock.patch('usuarios.doble_factor.time.time', return_value=momento):
            respuesta = cliente.post(reverse('doble_factor_verificar') + '?next=' + self.panel,
                                     {'codigo': codigo})
        self.assertRedirects(respuesta, self.panel)
        self.assertEqual(cliente.get(self.panel).status_code, 200)

    def test_el_mismo_codigo_no_sirve_dos_veces(self):
        secreto, _ = self.activar()
        codigo, momento = self.codigo_siguiente(secreto)
        with mock.patch('usuarios.doble_factor.time.time', return_value=momento):
            primera = self.nueva_sesion().post(reverse('doble_factor_verificar'), {'codigo': codigo})
            segunda = self.nueva_sesion().post(reverse('doble_factor_verificar'), {'codigo': codigo})
        self.assertEqual(primera.status_code, 302)
        self.assertEqual(segunda.status_code, 400)

    def test_codigo_de_respaldo_sirve_una_sola_vez(self):
        _, codigos = self.activar()
        primera = self.nueva_sesion().post(reverse('doble_factor_verificar'),
                                           {'codigo': codigos[0].lower()})
        self.assertEqual(primera.status_code, 302)
        segunda = self.nueva_sesion().post(reverse('doble_factor_verificar'),
                                           {'codigo': codigos[0]})
        self.assertEqual(segunda.status_code, 400)
        self.assertEqual(doble_factor.respaldos_restantes(self.admin),
                         doble_factor.CODIGOS_DE_RESPALDO - 1)

    def test_cinco_fallos_bloquean_aunque_despues_llegue_el_codigo_bueno(self):
        _, codigos = self.activar()
        cliente = self.nueva_sesion()
        for _ in range(doble_factor.MAX_INTENTOS):
            self.assertEqual(cliente.post(reverse('doble_factor_verificar'),
                                          {'codigo': '123456'}).status_code, 400)
        respuesta = cliente.post(reverse('doble_factor_verificar'), {'codigo': codigos[1]})
        self.assertEqual(respuesta.status_code, 429)
        self.assertNotEqual(cliente.get(self.panel).status_code, 200)

    def test_next_hacia_otro_sitio_se_ignora(self):
        _, codigos = self.activar()
        cliente = self.nueva_sesion()
        for malo in ('https://sitio-malo.example/', '//sitio-malo.example/', '/mi-cuenta/',
                     self.panel + '../entrar/'):
            with self.subTest(next=malo):
                respuesta = cliente.post(reverse('doble_factor_verificar') + '?next=' + malo,
                                         {'codigo': codigos.pop()})
                self.assertEqual(respuesta['Location'], self.panel)
                cliente = self.nueva_sesion()

    def test_salir_pierde_la_verificacion(self):
        self.activar()
        self.client.post(reverse('salir'))
        self.client.force_login(self.admin)
        respuesta = self.client.get(self.panel)
        self.assertTrue(respuesta['Location'].startswith(reverse('doble_factor_verificar')))

    def test_solo_staff_puede_abrir_las_pantallas(self):
        for usuario in (crear_usuario('paci'), crear_usuario('sop', Usuario.Rol.SOPORTE),
                        crear_especialista('luis_fisio', 'Luis', 'Pérez').usuario):
            for ruta in ('doble_factor_activar', 'doble_factor_verificar', 'doble_factor_codigos'):
                with self.subTest(usuario=usuario.username, ruta=ruta):
                    self.client.force_login(usuario)
                    self.assertEqual(self.client.get(reverse(ruta)).status_code, 404)
        self.client.logout()
        respuesta = self.client.get(reverse('doble_factor_verificar'))
        self.assertIn(reverse('entrar'), respuesta['Location'])

    def test_pacientes_y_especialistas_no_cambian(self):
        paciente = crear_usuario('paci')
        self.client.force_login(paciente)
        self.assertEqual(self.client.get(reverse('mis_citas')).status_code, 200)
        doctor = crear_especialista('luis_fisio', 'Luis', 'Pérez').usuario
        self.client.force_login(doctor)
        self.assertEqual(self.client.get(reverse('mi_perfil')).status_code, 200)
        self.assertFalse(DobleFactor.objects.exists())

    def test_login_del_panel_no_pide_codigo(self):
        self.assertEqual(self.client.get(reverse('admin:login')).status_code, 200)

    def test_documentos_e_imagenes_privadas_exigen_el_codigo(self):
        doctor = crear_especialista('pend', 'Pedro', 'Pendiente',
                                    verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        solicitud = SolicitudVerificacion(especialista=doctor.usuario, numero_cedula='1234567')
        solicitud.ruta_titulo.save('t.jpg', imagen_en_memoria(), save=False)
        solicitud.ruta_cedula.save('c.png', imagen_en_memoria('PNG', 'c.png'), save=False)
        solicitud.save()
        incidencia = Incidencia.objects.create(tipo=Incidencia.Tipo.FALLO, descripcion='x',
                                               correo_contacto='a@example.com')
        imagen = ImagenIncidencia.objects.create(incidencia=incidencia,
                                                 archivo=imagen_en_memoria(nombre='i.jpg'))
        doctor.foto = imagen_en_memoria(nombre='f.jpg')
        doctor.save()
        urls = [reverse('ver_documento', args=[solicitud.pk, 'titulo']),
                reverse('imagen_incidencia', args=[imagen.pk]),
                reverse('foto_perfil', args=[doctor.pk])]
        self.client.force_login(self.admin)
        for url in urls:
            with self.subTest(url=url, paso='solo contraseña'):
                self.assertEqual(self.client.get(url).status_code, 404)
        self.client.logout()
        self.activar()
        for url in urls:
            with self.subTest(url=url, paso='con código'):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_pedir_codigos_nuevos_invalida_los_anteriores(self):
        _, viejos = self.activar()
        self.client.post(reverse('doble_factor_codigos'))
        nuevos = self.client.get(reverse('doble_factor_codigos')).context['codigos']
        self.assertEqual(len(nuevos), doble_factor.CODIGOS_DE_RESPALDO)
        respuesta = self.nueva_sesion().post(reverse('doble_factor_verificar'), {'codigo': viejos[0]})
        self.assertEqual(respuesta.status_code, 400)

    def test_el_panel_muestra_el_enlace_a_los_codigos(self):
        self.activar()
        self.assertContains(self.client.get(self.panel), reverse('doble_factor_codigos'))

    def test_comando_quitar_doble_factor(self):
        self.activar()
        salida = StringIO()
        call_command('quitar_doble_factor', 'jefa', stdout=salida)
        self.assertFalse(DobleFactor.objects.exists())
        self.assertFalse(CodigoRespaldo.objects.exists())
        with self.assertRaises(CommandError):
            call_command('quitar_doble_factor', 'no-existe', stdout=StringIO())


# ===================================================================
# 3. Encabezados con DEBUG=False
# ===================================================================

@override_settings(DEBUG=False)
class EncabezadosTests(TestCase):

    def test_encabezados_de_seguridad(self):
        respuesta = self.client.get(reverse('entrar'))
        self.assertEqual(respuesta['X-Frame-Options'], 'DENY')
        self.assertEqual(respuesta['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(respuesta['Referrer-Policy'], 'same-origin')
        self.assertEqual(respuesta['Cross-Origin-Opener-Policy'], 'same-origin')
        for funcion in ('camera=()', 'microphone=()', 'geolocation=()', 'payment=()'):
            self.assertIn(funcion, respuesta['Permissions-Policy'])
        csp = respuesta['Content-Security-Policy']
        for regla in ("script-src 'self'", "frame-ancestors 'none'", "object-src 'none'",
                      "form-action 'self'", "base-uri 'self'"):
            self.assertIn(regla, csp)
        self.assertNotIn('unsafe-eval', csp)

    def test_no_se_anuncia_la_version(self):
        for url in (reverse('entrar'), '/no-existe/'):
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertEqual(respuesta['Server'], settings.NOMBRE_APP)
                self.assertNotIn('X-Powered-By', respuesta)
                contenido = respuesta.content.decode()
                self.assertNotIn('Django', contenido)
                self.assertNotIn('Python', contenido)

    def test_los_errores_tambien_llevan_encabezados(self):
        respuesta = self.client.get('/no-existe/')
        self.assertEqual(respuesta.status_code, 404)
        self.assertIn('Permissions-Policy', respuesta)
        self.assertIn('Content-Security-Policy', respuesta)


# ===================================================================
# 4. IDOR: lo que faltaba
# ===================================================================

class AccesoAjenoExtraTests(CarpetaPrivadaTemporal, TestCase):

    def setUp(self):
        super().setUp()
        self.ana = crear_usuario('ana')
        self.beto = crear_usuario('beto')
        self.luis = crear_especialista('luis_fisio', 'Luis', 'Pérez')
        self.raul = crear_especialista('raul_fisio', 'Raúl', 'Ríos')
        self.cita = Cita.objects.create(
            paciente=self.ana, especialista=self.luis.usuario,
            fecha_hora=timezone.now() + timedelta(days=3), estado=Cita.Estado.CONFIRMADA)

    def test_reprogramar_desde_otro_especialista(self):
        self.client.force_login(self.raul.usuario)
        for nombre in ('reprogramar_cita_especialista', 'reprogramar_cita_especialista_confirmar'):
            with self.subTest(ruta=nombre):
                url = reverse(nombre, args=[self.cita.pk])
                # 405 = esa página no acepta ese método (tampoco muestra nada)
                self.assertIn(self.client.get(url).status_code, (404, 405))
                self.assertIn(self.client.post(url).status_code, (404, 405))
        self.client.force_login(self.luis.usuario)  # el dueño sí la abre
        self.assertEqual(self.client.get(
            reverse('reprogramar_cita_especialista', args=[self.cita.pk])).status_code, 200)
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.estado, Cita.Estado.CONFIRMADA)

    def test_marcar_leidas_solo_cambia_las_propias(self):
        de_ana = Notificacion.objects.create(usuario=self.ana, tipo=Notificacion.Tipo.MENSAJE,
                                             mensaje='Aviso de Ana')
        self.client.force_login(self.beto)
        self.client.post(reverse('marcar_notificaciones'))
        de_ana.refresh_from_db()
        self.assertFalse(de_ana.leida)

    def test_mis_reportes_no_muestra_los_de_otra_persona(self):
        Incidencia.objects.create(tipo=Incidencia.Tipo.FALLO, descripcion='x',
                                  correo_contacto='a@example.com', reportante=self.ana)
        folio = Incidencia.objects.get().folio
        self.client.force_login(self.beto)
        self.assertNotContains(self.client.get(reverse('mis_reportes')), folio)

    def test_seguimiento_con_folio_ajeno_y_otro_correo_da_404(self):
        incidencia = Incidencia.objects.create(tipo=Incidencia.Tipo.FALLO, descripcion='secreto',
                                               correo_contacto='ana@example.com')
        respuesta = self.client.post(reverse('seguimiento_reporte'), {
            'folio': incidencia.folio, 'correo': 'beto@example.com'})
        self.assertEqual(respuesta.status_code, 404)
        self.assertNotContains(respuesta, 'secreto', status_code=404)

    def test_chat_con_un_especialista_no_publico_da_404(self):
        pendiente = crear_especialista('pend', 'Pedro', 'Pendiente',
                                       verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(reverse('chat_especialista', args=[pendiente.pk])).status_code, 404)
        self.assertFalse(Conversacion.objects.exists())

    def test_comentar_una_resena_oculta_da_404(self):
        self.cita.estado = Cita.Estado.COMPLETADA
        self.cita.fecha_hora = timezone.now() - timedelta(days=3)
        self.cita.save()
        resena = Resena.objects.create(cita=self.cita, calificacion=5, visible=False,
                                       motivo_oculta='ofensivo')
        self.client.force_login(self.beto)
        respuesta = self.client.post(reverse('comentar_resena', args=[resena.pk]),
                                     {'comentario': 'hola'})
        self.assertEqual(respuesta.status_code, 404)

    def test_imagen_de_incidencia_ni_siquiera_para_quien_la_envio(self):
        incidencia = Incidencia.objects.create(tipo=Incidencia.Tipo.FALLO, descripcion='x',
                                               correo_contacto='a@example.com', reportante=self.ana)
        imagen = ImagenIncidencia.objects.create(incidencia=incidencia,
                                                 archivo=imagen_en_memoria(nombre='i.jpg'))
        for usuario in (self.ana, self.beto, self.luis.usuario):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(
                    reverse('imagen_incidencia', args=[imagen.pk])).status_code, 404)

    def test_ninguna_ruta_nueva_devuelve_json_con_datos(self):
        admin = crear_admin()
        self.client.force_login(admin)
        for ruta in ('doble_factor_activar', 'doble_factor_codigos'):
            respuesta = self.client.get(reverse(ruta))
            self.assertNotEqual(respuesta.get('Content-Type', ''), 'application/json')


# ===================================================================
# 5. Cifrado de imágenes de incidencias y evidencia
# ===================================================================

class CifradoIncidenciasTests(CarpetaPrivadaTemporal, TestCase):

    def enviar_incidencia(self):
        original = imagen_en_memoria(nombre='captura.jpg')
        original.seek(0)
        datos = original.read()
        original.seek(0)
        respuesta = self.client.post(
            reverse('reportar_incidencia', args=['fallo']),
            {'descripcion': 'No carga', 'correo_contacto': 'a@example.com', 'imagenes': [original]})
        self.assertEqual(respuesta.status_code, 302)
        return ImagenIncidencia.objects.get(), datos

    def test_la_imagen_queda_cifrada_en_el_disco(self):
        imagen, _ = self.enviar_incidencia()
        [archivo] = self.en_disco('incidencias')
        guardado = archivo.read_bytes()
        self.assertTrue(guardado.startswith(b'gAAAA'))
        self.assertFalse(guardado.startswith(b'\xff\xd8'))
        with self.assertRaises(Exception):
            Image.open(io.BytesIO(guardado)).verify()
        self.assertRegex(imagen.archivo.name, r'^incidencias/[0-9a-f]{32}\.jpg$')

    def test_la_evidencia_de_un_reporte_tambien(self):
        ana = crear_usuario('ana')
        luis = crear_especialista('luis_fisio', 'Luis', 'Pérez')
        self.client.force_login(ana)
        respuesta = self.client.post(reverse('reportar_especialista', args=[luis.pk]), {
            'motivo': 'spam', 'descripcion': 'Me manda publicidad',
            'imagenes': [imagen_en_memoria(nombre='evidencia.png', formato='PNG')]})
        self.assertEqual(respuesta.status_code, 302)
        [archivo] = self.en_disco('incidencias')
        self.assertTrue(archivo.read_bytes().startswith(b'gAAAA'))

    def test_soporte_la_ve_descifrada_y_con_los_mismos_encabezados(self):
        imagen, _ = self.enviar_incidencia()
        self.client.force_login(crear_usuario('sop', Usuario.Rol.SOPORTE))
        respuesta = self.client.get(reverse('imagen_incidencia', args=[imagen.pk]))
        contenido = b''.join(respuesta.streaming_content)
        self.assertEqual(Image.open(io.BytesIO(contenido)).format, 'JPEG')
        self.assertIn('no-store', respuesta['Cache-Control'])
        self.assertEqual(respuesta['X-Content-Type-Options'], 'nosniff')

    def test_con_otra_clave_no_se_entrega_y_queda_en_el_registro(self):
        imagen, _ = self.enviar_incidencia()
        self.client.force_login(crear_usuario('sop', Usuario.Rol.SOPORTE))
        self.client.raise_request_exception = False
        with override_settings(DOCUMENTOS_CLAVE=CLAVE_B), \
                self.assertLogs('seguridad', level='ERROR') as registro:
            respuesta = self.client.get(reverse('imagen_incidencia', args=[imagen.pk]))
        self.assertEqual(respuesta.status_code, 500)
        self.assertIn('error_descifrar', registro.output[0])
        self.assertIn(imagen.archivo.name, registro.output[0])

    def test_la_foto_de_perfil_sigue_sin_cifrar(self):
        luis = crear_especialista('luis_fisio', 'Luis', 'Pérez')
        luis.foto = imagen_en_memoria(nombre='f.jpg')
        luis.save()
        [archivo] = self.en_disco('fotos')
        self.assertTrue(archivo.read_bytes().startswith(b'\xff\xd8'))

    def incidencia_antigua(self):
        """Una imagen de ANTES de este cambio: sin cifrar, escrita directo en el disco."""
        original = imagen_en_memoria(nombre='vieja.jpg')
        original.seek(0)
        datos = original.read()
        ruta = Path(self.carpeta) / 'incidencias' / 'vieja.jpg'
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_bytes(datos)
        incidencia = Incidencia.objects.create(tipo=Incidencia.Tipo.FALLO, descripcion='x',
                                               correo_contacto='a@example.com')
        imagen = ImagenIncidencia.objects.create(incidencia=incidencia,
                                                 archivo='incidencias/vieja.jpg')
        return imagen, ruta, datos

    def correr(self, *args):
        salida = StringIO()
        call_command('cifrar_documentos', *args, stdout=salida, stderr=StringIO())
        return salida.getvalue()

    def test_simulacro_no_toca_las_incidencias_viejas(self):
        _, ruta, datos = self.incidencia_antigua()
        salida = self.correr('--simulacro')
        self.assertIn('Se cifraría: incidencias/vieja.jpg', salida)
        self.assertIn('incidencias/ (imágenes de incidencias y reportes): se cifrarían 1.', salida)
        self.assertEqual(ruta.read_bytes(), datos)

    def test_el_comando_cifra_las_incidencias_viejas_y_se_siguen_viendo(self):
        imagen, ruta, datos = self.incidencia_antigua()
        salida = self.correr()
        self.assertIn('Cifrados ahora: 1', salida)
        self.assertTrue(ruta.read_bytes().startswith(b'gAAAA'))
        with imagen.archivo.storage.open(imagen.archivo.name) as abierto:
            self.assertEqual(abierto.read(), datos)
        self.assertIn('Cifrados ahora: 0', self.correr())  # repetirlo no cifra dos veces

    def test_antes_de_cifrar_la_imagen_vieja_se_sigue_viendo(self):
        imagen, _, datos = self.incidencia_antigua()
        self.client.force_login(crear_usuario('sop', Usuario.Rol.SOPORTE))
        respuesta = self.client.get(reverse('imagen_incidencia', args=[imagen.pk]))
        self.assertEqual(b''.join(respuesta.streaming_content), datos)

    def test_avisa_si_una_imagen_de_la_base_falta_en_el_disco(self):
        _, ruta, _ = self.incidencia_antigua()
        ruta.unlink()
        salida = self.correr()
        self.assertIn('incidencias/vieja.jpg', salida)
        self.assertIn('Faltan en el disco: 1', salida)

    def test_textos_legales_hablan_del_cifrado_de_incidencias(self):
        textos = ' '.join(' '.join((c.titulo,) + c.parrafos) for c in legal.CLAUSULAS_PRIVACIDAD)
        self.assertIn('imágenes de los reportes', textos)
        self.assertRegex(textos, r'imágenes de los reportes[^.]*cifrad')
        revision = (Path(settings.BASE_DIR) / 'docs' / 'legal' / 'REVISION_LEGAL.md').read_text(
            encoding='utf-8')
        self.assertIn('ImagenIncidencia.archivo', revision)


# ===================================================================
# 6. Registro de seguridad
# ===================================================================

@limites_fijos
class RegistroSeguridadTests(TestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.ana = crear_usuario('ana')

    def test_login_fallido_sin_contrasena_y_con_id(self):
        with self.assertLogs('seguridad', level='WARNING') as registro:
            self.client.post(reverse('entrar'), {'username': 'ana', 'password': 'MiClave-Secreta-1'})
        texto = '\n'.join(registro.output)
        self.assertIn('login_fallido', texto)
        self.assertIn(f'usuario_id={self.ana.pk}', texto)
        self.assertNotIn('MiClave-Secreta-1', texto)
        self.assertIn('ip=127.0.0.1', texto)

    def test_usuario_inexistente_se_anota_como_huella(self):
        with self.assertLogs('seguridad', level='WARNING') as registro:
            self.client.post(reverse('entrar'), {'username': 'Contraseña-En-La-Caja',
                                                 'password': 'x'})
        texto = '\n'.join(registro.output)
        self.assertIn('usuario=inexistente', texto)
        self.assertNotIn('Contraseña-En-La-Caja', texto)

    def test_bloqueo_de_axes(self):
        with self.assertLogs('seguridad', level='WARNING') as registro:
            for _ in range(settings.AXES_FAILURE_LIMIT):
                self.client.post(reverse('entrar'), {'username': 'ana', 'password': 'mala'})
        self.assertTrue(any('axes_bloqueo' in linea for linea in registro.output))

    def test_inicio_y_cierre_correctos(self):
        with self.assertLogs('seguridad', level='INFO') as registro:
            self.client.post(reverse('entrar'), {'username': 'ana', 'password': CONTRASENA})
            self.client.post(reverse('salir'))
        texto = '\n'.join(registro.output)
        self.assertIn('login_correcto', texto)
        self.assertIn('logout', texto)

    def test_respuestas_400_403_413_y_429(self):
        with self.assertLogs('seguridad', level='WARNING') as registro:
            self.client.get('/', HTTP_HOST='sitio-falso.example')
            Client(enforce_csrf_checks=True).post(reverse('entrar'), {'username': 'x'})
            self.client.post(reverse('reportar_incidencia', args=['fallo']), {},
                             CONTENT_LENGTH=str(settings.PETICION_MAX_BYTES + 1))
            for _ in range(settings.RECUPERAR_MAX_POR_HORA + 1):
                self.client.post(reverse('recuperar_contrasena'), {'email': 'x@example.com'})
        texto = '\n'.join(registro.output)
        for codigo in ('http_400', 'http_403', 'http_413', 'http_429'):
            self.assertIn(codigo, texto)

    def test_la_consulta_de_la_direccion_no_se_anota(self):
        with self.assertLogs('seguridad', level='WARNING') as registro:
            self.client.get('/?correo=ana@correo-privado.example', HTTP_HOST='sitio-falso.example')
        self.assertNotIn('ana@correo-privado.example', '\n'.join(registro.output))

    def test_cambios_del_administrador(self):
        admin = crear_admin()
        self.client.force_login(admin)
        # Las líneas del panel se escriben cuando la base confirma el cambio (on_commit)
        with self.assertLogs('seguridad', level='INFO') as registro, \
                self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse('admin:usuarios_usuario_delete', args=[self.ana.pk]),
                             {'post': 'yes'})
        texto = '\n'.join(registro.output)
        self.assertIn('admin_cambio', texto)
        self.assertIn('accion=borrado', texto)
        self.assertIn('admin_auditoria', texto)
        self.assertNotIn('Ana', texto)  # ni el nombre de la persona

    def test_no_se_pueden_inventar_lineas(self):
        """Un salto de línea en la dirección no crea una línea falsa en el registro."""
        self.assertNotIn('\n', limpiar('/ruta\nlogin_correcto usuario_id=1'))
        with self.assertLogs('seguridad', level='WARNING') as registro:
            registrar('prueba', ruta='/a\r\nFALSO')
        self.assertNotIn('\n', registro.records[0].getMessage())

    def test_en_las_pruebas_no_se_escribe_el_archivo(self):
        manejador = logging.getLogger('seguridad').handlers[0]
        self.assertIsInstance(manejador, logging.NullHandler)

    def test_la_carpeta_de_registros_esta_en_gitignore(self):
        ignorado = (Path(settings.BASE_DIR) / '.gitignore').read_text(encoding='utf-8')
        self.assertIn('registros/', ignorado.splitlines())


# ===================================================================
# 7. Respaldos
# ===================================================================

class RespaldoTests(CarpetaPrivadaTemporal, TestCase):

    def setUp(self):
        super().setUp()
        self.destino = Path(tempfile.mkdtemp(prefix='physio-respaldos-'))
        self.addCleanup(shutil.rmtree, self.destino, ignore_errors=True)
        # Un documento cifrado en la carpeta privada
        almacen_cifrado.save('verificacion/doc.jpg', ContentFile(b'\xff\xd8foto-de-prueba'))
        self.llamadas = []
        # Una contraseña de mentira con comillas, # y \ (nunca la real del .env)
        contrasena = mock.patch.dict(settings.DATABASES['default'],
                                     {'PASSWORD': 'Clave"De#Prueba\\1'})
        contrasena.start()
        self.addCleanup(contrasena.stop)
        buscar = mock.patch('usuarios.management.commands.respaldar.buscar_mysqldump',
                            return_value='mariadb-dump')
        buscar.start()
        self.addCleanup(buscar.stop)

    def mysqldump_falso(self, comando, **kwargs):
        """Hace lo que haría mysqldump: escribe el archivo de --result-file."""
        opciones = Path(comando[1].split('=', 1)[1])
        self.llamadas.append({'comando': comando, 'opciones': opciones.read_text(encoding='utf-8'),
                              'ruta_opciones': opciones})
        resultado = next(a for a in comando if a.startswith('--result-file='))
        Path(resultado.split('=', 1)[1]).write_text('-- volcado de prueba\n', encoding='utf-8')
        return subprocess.CompletedProcess(comando, 0, '', '')

    def respaldar(self, *args):
        salida = StringIO()
        with mock.patch('usuarios.management.commands.respaldar.subprocess.run',
                        side_effect=self.mysqldump_falso):
            call_command('respaldar', '--destino', str(self.destino), *args, stdout=salida)
        return salida.getvalue()

    def test_crea_una_carpeta_con_fecha_base_zip_y_leeme(self):
        self.respaldar()
        [carpeta] = [p for p in self.destino.iterdir()]
        self.assertRegex(carpeta.name, r'^physio-\d{8}-\d{6}$')
        nombres = sorted(p.name for p in carpeta.iterdir())
        self.assertEqual(nombres, ['LEEME.txt', 'base.sql', 'privado.zip'])
        leeme = (carpeta / 'LEEME.txt').read_text(encoding='utf-8')
        self.assertIn('base.sql', leeme)
        self.assertIn('DOCUMENTOS_CLAVE', leeme)

    def test_los_documentos_siguen_cifrados_en_el_respaldo(self):
        self.respaldar()
        [carpeta] = list(self.destino.iterdir())
        with zipfile.ZipFile(carpeta / 'privado.zip') as zip_:
            self.assertIn('verificacion/doc.jpg', zip_.namelist())
            self.assertTrue(zip_.read('verificacion/doc.jpg').startswith(b'gAAAA'))
            self.assertNotIn(settings.DOCUMENTOS_CLAVE.encode(),
                             b''.join(zip_.read(n) for n in zip_.namelist()))

    def test_la_contrasena_no_va_en_la_linea_de_comandos_y_el_archivo_se_borra(self):
        self.respaldar()
        [llamada] = self.llamadas
        self.assertNotIn('De#Prueba', ' '.join(llamada['comando']))
        self.assertTrue(llamada['comando'][1].startswith('--defaults-extra-file='))
        self.assertIn('password="Clave\\"De#Prueba\\\\1"', llamada['opciones'])
        self.assertFalse(llamada['ruta_opciones'].exists())
        self.assertIn('--single-transaction', llamada['comando'])

    def test_borra_solo_los_respaldos_viejos(self):
        viejo = self.destino / 'physio-20200101-000000'
        reciente = self.destino / f'physio-{timezone.localtime().strftime("%Y%m%d")}-000001'
        ajeno = self.destino / 'mis-fotos'
        for carpeta in (viejo, reciente, ajeno):
            carpeta.mkdir()
        salida = self.respaldar('--dias', '7')
        self.assertFalse(viejo.exists())
        self.assertTrue(reciente.exists())
        self.assertTrue(ajeno.exists())
        self.assertIn('borrados: 1', salida)

    def test_no_acepta_una_carpeta_dentro_del_proyecto(self):
        with self.assertRaises(CommandError):
            call_command('respaldar', '--destino', str(Path(settings.BASE_DIR) / 'respaldos'),
                         stdout=StringIO())
        self.assertFalse((Path(settings.BASE_DIR) / 'respaldos').exists())

    def test_si_mysqldump_falla_no_queda_nada_a_medias(self):
        fallo = subprocess.CompletedProcess([], 2, '', 'Access denied')
        with mock.patch('usuarios.management.commands.respaldar.subprocess.run',
                        return_value=fallo):
            with self.assertRaises(CommandError) as error:
                call_command('respaldar', '--destino', str(self.destino), stdout=StringIO())
        self.assertIn('Access denied', str(error.exception))
        self.assertEqual(list(self.destino.iterdir()), [])


# ===================================================================
# 8. Recordatorios programados
# ===================================================================

class RecordatoriosTests(TestCase):

    def test_correrlo_dos_veces_no_manda_duplicados(self):
        ana = crear_usuario('ana')
        luis = crear_especialista('luis_fisio', 'Luis', 'Pérez')
        manana = agenda.inicio_del_dia(timezone.localdate() + timedelta(days=1))
        Cita.objects.create(paciente=ana, especialista=luis.usuario,
                            fecha_hora=manana + timedelta(hours=10),
                            estado=Cita.Estado.CONFIRMADA)
        call_command('enviar_recordatorios', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 2)  # paciente y especialista
        salida = StringIO()
        call_command('enviar_recordatorios', stdout=salida)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('0 correo', salida.getvalue())

    def test_existen_los_scripts_para_el_programador_de_tareas(self):
        for nombre in ('tarea_recordatorios.ps1', 'tarea_respaldo.ps1'):
            ruta = Path(settings.BASE_DIR) / 'scripts' / nombre
            self.assertTrue(ruta.exists(), nombre)
            self.assertNotIn('.env', ruta.read_text(encoding='utf-8').replace('.env.example', ''))


# ===================================================================
# 9. Ajustes fuera de las pruebas
# ===================================================================

class AjustesTests(SimpleTestCase):

    def test_el_doble_factor_esta_encendido_en_la_app_de_verdad(self):
        codigo = ('import sys; sys.argv = ["manage.py", "runserver"];'
                  'import os; os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings");'
                  'from django.conf import settings;'
                  'print(settings.DOBLE_FACTOR_ADMIN, settings.CSRF_COOKIE_HTTPONLY)')
        resultado = subprocess.run(  # nosec B603 - Python del propio venv, sin shell
            [sys.executable, '-c', codigo], cwd=settings.BASE_DIR, env=dict(os.environ),
            capture_output=True, text=True, timeout=60)
        self.assertEqual(resultado.returncode, 0, resultado.stderr[-500:])
        self.assertEqual(resultado.stdout.split(), ['True', 'True'])

    def test_en_las_pruebas_esta_apagado(self):
        self.assertFalse(settings.DOBLE_FACTOR_ADMIN)

    def test_la_terminal_de_runserver_muestra_peticiones_y_errores_con_debug_false(self):
        """Como runserver en modo presentación: la petición y el Traceback de un 500 salen
        en la terminal (stderr), y el registro de seguridad sigue yendo a su archivo."""
        codigo = (
            'import sys, logging; sys.argv = ["manage.py", "runserver"];'
            'import os; os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings");'
            'import django; django.setup();'
            'logging.getLogger("django.server").info("PETICION-DE-PRUEBA 200", extra={"status_code": 200});'
            '\ntry:\n    1/0\nexcept ZeroDivisionError:\n'
            '    logging.getLogger("django.request").error("ERROR-500-DE-PRUEBA", exc_info=True)\n'
            'print(type(logging.getLogger("seguridad").handlers[0]).__name__)')
        resultado = subprocess.run(  # nosec B603 - Python del propio venv, sin shell
            [sys.executable, '-c', codigo], cwd=settings.BASE_DIR,
            env={**os.environ, 'DEBUG': 'False'}, capture_output=True, text=True, timeout=60)
        self.assertEqual(resultado.returncode, 0, resultado.stderr[-500:])
        self.assertIn('PETICION-DE-PRUEBA 200', resultado.stderr)
        self.assertIn('ERROR-500-DE-PRUEBA', resultado.stderr)
        self.assertIn('Traceback', resultado.stderr)
        self.assertIn('ZeroDivisionError', resultado.stderr)
        self.assertEqual(resultado.stdout.strip(), 'RotatingFileHandler')

    def test_aviso_si_staticfiles_esta_desactualizado(self):
        from .estaticos import revisar_estaticos
        self.assertEqual(revisar_estaticos(None), [])  # en las pruebas no hay huellas
        carpeta = Path(tempfile.mkdtemp(prefix='physio-estaticos-'))
        self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
        (carpeta / 'staticfiles.json').write_text(
            '{"paths": {}, "version": "1.1", "hash": "viejo"}', encoding='utf-8')
        with override_settings(STATIC_ROOT=str(carpeta), STORAGES=settings.STORAGES_PRODUCCION):
            avisos = revisar_estaticos(None)
        self.assertEqual([a.id for a in avisos], ['usuarios.W003'])
        self.assertIn('collectstatic', avisos[0].hint)

    def test_contrasena_minimo_10(self):
        minimo = [v for v in settings.AUTH_PASSWORD_VALIDATORS
                  if v['NAME'].endswith('MinimumLengthValidator')]
        self.assertEqual(minimo[0]['OPTIONS']['min_length'], 10)

    def test_middleware_en_orden(self):
        orden = settings.MIDDLEWARE
        self.assertLess(orden.index('usuarios.middleware.RegistroSeguridadMiddleware'),
                        orden.index('usuarios.middleware.LimiteTamanoPeticionMiddleware'))
        self.assertLess(orden.index('django.contrib.auth.middleware.AuthenticationMiddleware'),
                        orden.index('usuarios.middleware.DobleFactorMiddleware'))
        self.assertLess(orden.index('usuarios.middleware.DobleFactorMiddleware'),
                        orden.index('usuarios.middleware.AdministradorAlPanelMiddleware'))
