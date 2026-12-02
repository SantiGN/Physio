"""Pruebas de seguridad: simulan los ataques más comunes contra la app.

Cada clase es un tipo de ataque. La idea es la misma en todas: hacemos lo que
haría alguien que quiere romper la página y comprobamos que la app lo rechaza
sin romperse, sin mostrar datos de otros y sin dejar nada a medias.

  InyeccionSQLTests          texto "malicioso" en el buscador y en los filtros
  XSSTests                   código HTML/JavaScript en reseñas, chat, nombres...
  AccesoAjenoTests (IDOR)    cambiar el número de la dirección para ver lo de otro
  FuerzaBrutaTests           muchos intentos seguidos (login, formularios públicos)
  SubidasTests               archivos que no son imagen, imágenes enormes
  CsrfTests                  formularios enviados desde otra página (sin token)
  FormulariosGigantesTests   textos y peticiones enormes
  ErroresEnProduccionTests   con DEBUG=False los errores no muestran detalles

Todas usan la base de datos temporal de pruebas (se borra al terminar) y una
carpeta temporal para las imágenes: nunca tocan tus datos reales.
"""
import io
import os
import shutil
import tempfile
import time
from datetime import time as hora, timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import include, path, reverse
from django.utils import timezone
from PIL import Image

from .models import (
    Cita, CodigoDescuento, ComentarioResena, Conversacion, HorarioAtencion, ImagenIncidencia,
    Incidencia, Mensaje, Notificacion, PerfilEspecialista, Resena, SolicitudVerificacion,
    Usuario,
)
from .tests import (
    CONTRASENA, crear_especialista, datos_registro, imagen_en_memoria, limites_fijos)

# Textos de ataque que se repiten en varias pruebas
SQL = ["' OR '1'='1", "'; DROP TABLE usuarios_usuario; --", '" OR 1=1 --',
       "%' UNION SELECT username, password FROM usuarios_usuario --", '\\', "'", '%', '_']
XSS = '<script>alert("xss")</script>'
XSS_IMG = '"><img src=x onerror=alert(1)>'
XSS_ESCAPADO = '&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;'


def limpiar_cache(prueba):
    """Los límites de intentos usan la caché: cada prueba empieza en cero."""
    cache.clear()
    prueba.addCleanup(cache.clear)


class CarpetaTemporal:
    """Las imágenes de estas pruebas van a una carpeta temporal que se borra al final."""

    @classmethod
    def setUpClass(cls):
        cls.carpeta = tempfile.mkdtemp(prefix='physio-seguridad-')
        cls._ajuste = override_settings(DOCUMENTOS_PRIVADOS_ROOT=cls.carpeta)
        cls._ajuste.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._ajuste.disable()
        shutil.rmtree(cls.carpeta, ignore_errors=True)

    def tearDown(self):
        # La base se limpia sola después de cada prueba; la carpeta, no
        super().tearDown()
        for subcarpeta in os.listdir(self.carpeta):
            shutil.rmtree(os.path.join(self.carpeta, subcarpeta), ignore_errors=True)

    def archivos_guardados(self):
        return [os.path.join(raiz, nombre)
                for raiz, _, nombres in os.walk(self.carpeta) for nombre in nombres]


def crear_usuario(usuario, rol=Usuario.Rol.PACIENTE, **datos):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=datos.pop('first_name', usuario.capitalize()), last_name='Prueba',
        rol=rol, **datos)


# ===================================================================
# 1. Inyección SQL
# ===================================================================

class InyeccionSQLTests(TestCase):
    """Si la app armara el SQL pegando el texto del usuario, "' OR '1'='1" devolvería
    TODOS los especialistas (también los no verificados) o rompería la consulta (500).
    Con el ORM de Django el texto se manda como dato, nunca como parte del SQL."""

    def setUp(self):
        self.luis = crear_especialista('luis_fisio', 'Luis', 'Pérez')
        self.oculto = crear_especialista(
            'pend_fisio', 'Pedro', 'Pendiente',
            verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.total_usuarios = Usuario.objects.count()

    def nombres(self, respuesta):
        return [p.usuario.username for p in respuesta.context['pagina'].object_list]

    def test_buscador_y_filtros_no_se_rompen_ni_muestran_ocultos(self):
        for texto in SQL:
            for campo in ('q', 'especialidad', 'estado', 'ciudad', 'municipio', 'pagina'):
                with self.subTest(campo=campo, texto=texto):
                    respuesta = self.client.get(reverse('inicio'), {campo: texto})
                    self.assertEqual(respuesta.status_code, 200)
                    self.assertNotIn('pend_fisio', self.nombres(respuesta))
                    # El texto se trata como texto: "' OR '1'='1" no encuentra a nadie
                    if campo == 'q':
                        self.assertNotIn('luis_fisio', self.nombres(respuesta))
        # Las tablas siguen ahí y no se borró nadie
        self.assertEqual(Usuario.objects.count(), self.total_usuarios)

    def test_perfil_y_parametros_de_otras_paginas(self):
        url_perfil = reverse('perfil_especialista', args=[self.luis.pk])
        for texto in SQL:
            with self.subTest(texto=texto):
                self.assertEqual(self.client.get(url_perfil, {
                    'pagina_resenas': texto, 'desde': texto, 'q': texto}).status_code, 200)
                self.assertEqual(self.client.get(reverse('terminos'), {'desde': texto})
                                 .status_code, 200)
                self.assertEqual(self.client.get(reverse('solicitar_cita'), {
                    'perfil': texto, 'fecha': texto, 'hora': texto}).status_code, 302)

    def test_numero_en_la_direccion_solo_acepta_digitos(self):
        # Las rutas usan <int:pk>: cualquier otra cosa ni siquiera llega a la vista
        for texto in ("1 OR 1=1", "1;DROP", "-1", "1'"):
            with self.subTest(texto=texto):
                self.assertEqual(
                    self.client.get(f'/especialistas/{texto}/').status_code, 404)

    def test_seguimiento_de_reporte_con_inyeccion(self):
        limpiar_cache(self)
        Incidencia.objects.create(tipo=Incidencia.Tipo.FALLO, descripcion='x',
                                  correo_contacto='real@example.com')
        respuesta = self.client.post(reverse('seguimiento_reporte'), {
            'folio': "' OR '1'='1", 'correo': 'a@example.com'})
        self.assertEqual(respuesta.status_code, 404)
        self.assertNotIn('incidencia', respuesta.context)


# ===================================================================
# 2. XSS (meter HTML o JavaScript donde otros lo van a ver)
# ===================================================================

class XSSTests(CarpetaTemporal, TestCase):
    """Si la app pegara el texto tal cual, el <script> se ejecutaría en el navegador
    de quien lo vea (por ejemplo, para robar su sesión). Django lo "escapa":
    < se vuelve &lt; y el navegador lo muestra como texto."""

    def setUp(self):
        limpiar_cache(self)
        self.perfil = crear_especialista('luis_fisio', 'Luis', 'Pérez',
                                         trayectoria=XSS, credenciales=XSS_IMG)
        self.ana = crear_usuario('ana', first_name=XSS)
        self.beto = crear_usuario('beto')

    def sin_codigo(self, respuesta):
        contenido = respuesta.content.decode()
        self.assertNotIn(XSS, contenido)
        self.assertNotIn('<img src=x onerror', contenido)
        return contenido

    def test_resena_y_comentario_se_escapan(self):
        cita = Cita.objects.create(paciente=self.ana, especialista=self.perfil.usuario,
                                   fecha_hora=timezone.now() - timedelta(days=3),
                                   estado=Cita.Estado.COMPLETADA)
        resena = Resena.objects.create(cita=cita, calificacion=5, comentario=XSS)
        ComentarioResena.objects.create(resena=resena, paciente=self.beto, comentario=XSS_IMG)
        respuesta = self.client.get(reverse('perfil_especialista', args=[self.perfil.pk]))
        contenido = self.sin_codigo(respuesta)
        self.assertIn(XSS_ESCAPADO, contenido)

    def test_nombre_y_trayectoria_en_perfil_y_barra(self):
        contenido = self.sin_codigo(
            self.client.get(reverse('perfil_especialista', args=[self.perfil.pk])))
        self.assertIn(XSS_ESCAPADO, contenido)  # la trayectoria
        self.client.force_login(self.ana)       # su nombre sale en la barra
        self.sin_codigo(self.client.get(reverse('mi_cuenta')))

    def test_chat_pagina_y_json(self):
        self.client.force_login(self.ana)
        url = reverse('chat_especialista', args=[self.perfil.pk])
        self.client.post(url, {'texto': XSS})
        conversacion = Conversacion.objects.get()
        self.sin_codigo(self.client.get(reverse('chat_conversacion', args=[conversacion.pk])))
        self.client.force_login(self.perfil.usuario)
        self.sin_codigo(self.client.get(reverse('chat')))  # nombre de Ana en la lista
        # El JSON lleva el texto tal cual, pero como JSON: el navegador no lo ejecuta y
        # chat.js lo pone con textContent
        respuesta = self.client.get(reverse('chat_nuevos', args=[conversacion.pk]),
                                    {'despues': 0})
        self.assertEqual(respuesta['Content-Type'], 'application/json')
        self.assertEqual(respuesta['X-Content-Type-Options'], 'nosniff')

    def test_incidencia_publica_se_escapa_en_soporte(self):
        self.client.post(reverse('reportar_incidencia', args=['fallo']), {
            'descripcion': XSS, 'correo_contacto': 'a@example.com'})
        incidencia = Incidencia.objects.get()
        soporte = crear_usuario('soporte1', Usuario.Rol.SOPORTE)
        self.client.force_login(soporte)
        contenido = self.sin_codigo(
            self.client.get(reverse('detalle_incidencia', args=[incidencia.pk])))
        self.assertIn(XSS_ESCAPADO, contenido)

    def test_lo_que_se_escribe_en_el_buscador_se_escapa(self):
        for texto in (XSS, XSS_IMG):
            with self.subTest(texto=texto):
                self.sin_codigo(self.client.get(reverse('inicio'), {'q': texto}))

    def test_cabecera_csp_bloquea_scripts_de_otros_sitios(self):
        """Segunda protección: aunque algo se escapara, el navegador solo ejecuta
        los .js de nuestro propio sitio (Content-Security-Policy)."""
        politica = self.client.get(reverse('inicio'))['Content-Security-Policy']
        self.assertIn("script-src 'self'", politica)
        self.assertNotIn("'unsafe-inline'", politica.split('script-src')[1].split(';')[0])
        self.assertIn("frame-ancestors 'none'", politica)
        self.assertIn("object-src 'none'", politica)


# ===================================================================
# 3. Acceso a objetos ajenos cambiando el número de la dirección (IDOR)
# ===================================================================

class AccesoAjenoTests(CarpetaTemporal, TestCase):
    """Cada rol intenta abrir o cambiar lo de otra persona escribiendo su número
    en la dirección. Debe recibir 404 (como si no existiera) o 403 (no es su rol),
    y el objeto debe quedar igual."""

    def setUp(self):
        limpiar_cache(self)
        self.ana = crear_usuario('ana')                       # paciente dueña
        self.beto = crear_usuario('beto')                     # otro paciente
        self.luis = crear_especialista('luis_fisio', 'Luis', 'Pérez')   # dueño
        self.raul = crear_especialista('raul_fisio', 'Raúl', 'Ríos')    # otro especialista
        self.pendiente = crear_especialista(
            'pend_fisio', 'Pedro', 'Pendiente',
            verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
        self.soporte = crear_usuario('soporte1', Usuario.Rol.SOPORTE)
        self.marketing = crear_usuario('mkt1', Usuario.Rol.MARKETING)
        self.marketing2 = crear_usuario('mkt2', Usuario.Rol.MARKETING)

        self.cita = Cita.objects.create(
            paciente=self.ana, especialista=self.luis.usuario,
            fecha_hora=timezone.now() + timedelta(days=3), estado=Cita.Estado.SOLICITADA)
        self.conversacion = Conversacion.objects.create(
            paciente=self.ana, especialista=self.luis.usuario)
        Mensaje.objects.create(conversacion=self.conversacion, remitente=self.ana,
                               texto='Dato privado de Ana')
        self.aviso = Notificacion.objects.create(
            usuario=self.ana, tipo=Notificacion.Tipo.MENSAJE, mensaje='Aviso de Ana')
        self.horario = HorarioAtencion.objects.create(
            especialista=self.luis.usuario, dia_semana=0,
            hora_inicio=hora(9), hora_fin=hora(13))
        self.solicitud = SolicitudVerificacion.objects.create(
            especialista=self.pendiente.usuario, numero_cedula='1234567',
            ruta_titulo=imagen_en_memoria(nombre='t.jpg'),
            ruta_cedula=imagen_en_memoria('PNG', 'c.png'))
        self.pendiente.foto = imagen_en_memoria(nombre='f.jpg')
        self.pendiente.save()
        hoy = timezone.localdate()
        self.codigo = CodigoDescuento.objects.create(
            codigo='PROMO-ANA1', beneficio='10%', vigencia_inicio=hoy,
            vigencia_fin=hoy + timedelta(days=30), especialista=self.luis.usuario,
            creado_por=self.marketing, estado=CodigoDescuento.Estado.PROPUESTO)
        self.incidencia = Incidencia.objects.create(
            tipo=Incidencia.Tipo.FALLO, descripcion='x', correo_contacto='a@example.com')
        self.imagen = ImagenIncidencia.objects.create(
            incidencia=self.incidencia, archivo=imagen_en_memoria(nombre='i.jpg'))

    def comprobar(self, quienes, metodo, url, permitidos=(403, 404)):
        for usuario in quienes:
            with self.subTest(usuario=usuario.username, metodo=metodo, url=url):
                self.client.force_login(usuario)
                respuesta = getattr(self.client, metodo)(url)
                self.assertIn(respuesta.status_code, permitidos)
                self.assertNotContains(respuesta, 'Dato privado de Ana',
                                       status_code=respuesta.status_code)

    def todos_menos(self, *duenos):
        return [u for u in (self.ana, self.beto, self.luis.usuario, self.raul.usuario,
                            self.pendiente.usuario, self.soporte, self.marketing,
                            self.marketing2) if u not in duenos]

    def test_citas_ajenas(self):
        pk = self.cita.pk
        # Otro paciente: 404 exacto (mismo rol, otro dueño)
        for nombre in ('cancelar_cita', 'calificar_cita', 'reprogramar_cita',
                       'reprogramar_cita_confirmar'):
            # 405 = esa página no acepta ese método (tampoco muestra nada)
            self.comprobar([self.beto], 'get', reverse(nombre, args=[pk]), (404, 405))
            self.comprobar([self.beto], 'post', reverse(nombre, args=[pk]), (404, 405))
        # Otro especialista: 404 exacto
        for accion in ('confirmar', 'rechazar', 'cancelar', 'completar'):
            self.comprobar([self.raul.usuario], 'post',
                           reverse('responder_cita', args=[pk, accion]), (404,))
        self.comprobar([self.raul.usuario], 'get',
                       reverse('reprogramar_cita_especialista', args=[pk]), (404,))
        # Los demás roles tampoco
        self.comprobar(self.todos_menos(self.ana, self.luis.usuario), 'post',
                       reverse('responder_cita', args=[pk, 'confirmar']))
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.estado, Cita.Estado.SOLICITADA)

    def test_conversacion_ajena(self):
        pk = self.conversacion.pk
        for nombre in ('chat_conversacion', 'chat_nuevos', 'reportar_chat'):
            self.comprobar(self.todos_menos(self.ana, self.luis.usuario), 'get',
                           reverse(nombre, args=[pk]) + '?despues=0')
        # Escribir en la conversación de otros: 404 y no se guarda nada
        self.comprobar([self.beto, self.raul.usuario], 'post',
                       reverse('chat_conversacion', args=[pk]), (404,))
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_notificacion_ajena(self):
        self.comprobar(self.todos_menos(self.ana), 'get',
                       reverse('abrir_notificacion', args=[self.aviso.pk]), (404,))
        self.aviso.refresh_from_db()
        self.assertFalse(self.aviso.leida)

    def test_horario_ajeno(self):
        pk = self.horario.pk
        self.comprobar([self.raul.usuario], 'post', reverse('editar_horario', args=[pk]), (404,))
        self.comprobar([self.raul.usuario], 'post', reverse('eliminar_horario', args=[pk]), (404,))
        self.comprobar([self.ana, self.soporte, self.marketing], 'post',
                       reverse('eliminar_horario', args=[pk]))
        self.assertTrue(HorarioAtencion.objects.filter(pk=pk).exists())

    def test_documentos_y_fotos_privadas(self):
        for tipo in ('titulo', 'cedula'):
            self.comprobar(self.todos_menos(self.pendiente.usuario), 'get',
                           reverse('ver_documento', args=[self.solicitud.pk, tipo]), (404,))
        # Foto de un perfil no verificado: solo su dueño (y el admin)
        self.comprobar(self.todos_menos(self.pendiente.usuario), 'get',
                       reverse('foto_perfil', args=[self.pendiente.pk]), (404,))
        self.client.logout()
        self.assertEqual(self.client.get(
            reverse('foto_perfil', args=[self.pendiente.pk])).status_code, 404)
        # Imágenes de incidencias: solo Soporte
        self.comprobar(self.todos_menos(self.soporte), 'get',
                       reverse('imagen_incidencia', args=[self.imagen.pk]), (404,))

    def test_codigo_de_descuento_ajeno(self):
        pk = self.codigo.pk
        self.comprobar([self.raul.usuario], 'post',
                       reverse('responder_codigo', args=[pk, 'aceptar']), (404,))
        self.comprobar([self.raul.usuario], 'get',
                       reverse('contraproponer_codigo', args=[pk]), (404,))
        self.comprobar([self.marketing2], 'post',
                       reverse('responder_contrapropuesta', args=[pk, 'aceptar']), (404,))
        self.comprobar([self.marketing2], 'get',
                       reverse('nueva_propuesta_codigo', args=[pk]), (404,))
        self.codigo.refresh_from_db()
        self.assertEqual(self.codigo.estado, CodigoDescuento.Estado.PROPUESTO)

    def test_paneles_de_otros_roles(self):
        self.comprobar(self.todos_menos(self.soporte), 'get',
                       reverse('detalle_incidencia', args=[self.incidencia.pk]), (403,))
        self.comprobar(self.todos_menos(self.marketing, self.marketing2), 'get',
                       reverse('panel_marketing'), (403,))

    def test_panel_de_administracion(self):
        """Nadie sin is_staff entra al panel. Y /admin/ no existe (la ruta es secreta)."""
        for usuario in self.todos_menos():
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                respuesta = self.client.get(reverse('admin:usuarios_usuario_changelist'))
                self.assertEqual(respuesta.status_code, 302)
                self.assertIn(reverse('admin:login'), respuesta['Location'])
        self.assertEqual(self.client.get('/admin/').status_code, 404)

    def test_no_se_puede_ascender_a_administrador(self):
        """Mandar rol, is_staff o estado_verificacion en Mi cuenta / Mi perfil se ignora."""
        self.client.force_login(self.pendiente.usuario)
        self.client.post(reverse('mi_cuenta'), {
            'email': 'pend_fisio@correo-privado.example', 'first_name': 'Pedro',
            'last_name': 'Pendiente', 'telefono': '55 1234 5678',
            'rol': 'admin', 'is_staff': 'on', 'is_superuser': 'on'})
        self.client.post(reverse('mi_perfil'), {
            'especialidad': 'Fisioterapia deportiva', 'estado': 'Jalisco',
            'ciudad': 'Guadalajara', 'municipio': 'Zapopan', 'direccion': 'Calle 1',
            'estado_verificacion': 'verificado'})
        usuario = Usuario.objects.get(pk=self.pendiente.usuario.pk)
        self.assertEqual(usuario.rol, Usuario.Rol.DOCTOR)
        self.assertFalse(usuario.is_staff or usuario.is_superuser)
        self.pendiente.refresh_from_db()
        self.assertEqual(self.pendiente.estado_verificacion,
                         PerfilEspecialista.Verificacion.PENDIENTE)


# ===================================================================
# 4. Fuerza bruta y envíos sin límite
# ===================================================================

@limites_fijos
class FuerzaBrutaTests(TestCase):

    def setUp(self):
        limpiar_cache(self)
        self.ana = crear_usuario('ana')

    def test_axes_bloquea_al_quinto_intento(self):
        for _ in range(5):
            respuesta = self.client.post(reverse('entrar'),
                                         {'username': 'ana', 'password': 'mala'})
        self.assertEqual(respuesta.status_code, 429)
        # Ni con la contraseña correcta entra mientras dura el bloqueo
        respuesta = self.client.post(reverse('entrar'),
                                     {'username': 'ana', 'password': CONTRASENA})
        self.assertEqual(respuesta.status_code, 429)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_inventar_la_ip_en_encabezados_no_salta_el_bloqueo(self):
        """X-Forwarded-For y CF-Connecting-IP los puede escribir cualquiera: no se creen
        (salvo DETRAS_DE_CLOUDFLARE=True)."""
        for numero in range(6):
            respuesta = self.client.post(
                reverse('entrar'), {'username': 'ana', 'password': 'mala'},
                HTTP_X_FORWARDED_FOR=f'10.0.0.{numero}', HTTP_CF_CONNECTING_IP=f'10.0.1.{numero}')
        self.assertEqual(respuesta.status_code, 429)

    def test_probar_muchos_usuarios_desde_una_ip_tiene_limite(self):
        """axes bloquea usuario + IP. Probar 1 contraseña con cientos de usuarios
        distintos no lo activa, así que hay un límite aparte por IP."""
        codigos = [self.client.post(reverse('entrar'),
                                    {'username': f'usuario{n}', 'password': 'mala'}).status_code
                   for n in range(settings.ENTRAR_MAX_POR_IP + 1)]
        self.assertEqual(codigos[-1], 429)
        self.assertNotIn(429, codigos[:-1])

    def test_registro_tiene_limite_por_ip(self):
        for numero in range(settings.REGISTRO_MAX_POR_HORA):
            self.client.post(reverse('registro_paciente'), datos_registro(
                email=f'n{numero}@example.com', username=f'nuevo{numero}'))
            self.client.logout()
        total = Usuario.objects.count()
        respuesta = self.client.post(reverse('registro_paciente'), datos_registro(
            email='extra@example.com', username='extra_1'))
        self.assertEqual(respuesta.status_code, 429)
        self.assertEqual(Usuario.objects.count(), total)

    def test_formularios_publicos_tienen_limite(self):
        casos = [
            (reverse('recuperar_contrasena'), {'email': 'ana@correo-privado.example'}),
            (reverse('olvide_usuario'), {'email': 'ana@correo-privado.example'}),
            (reverse('seguimiento_reporte'), {'folio': 'INC-2026-000001',
                                              'correo': 'a@example.com'}),
            (reverse('reportar_incidencia', args=['fallo']),
             {'descripcion': 'Spam', 'correo_contacto': 'a@example.com'}),
        ]
        for url, datos in casos:
            with self.subTest(url=url):
                for _ in range(5):
                    self.client.post(url, datos)
                self.assertEqual(self.client.post(url, datos).status_code, 429)
        self.assertEqual(Incidencia.objects.count(), 5)

    def test_chat_tiene_limite_por_minuto(self):
        perfil = crear_especialista('luis_fisio', 'Luis', 'Pérez')
        self.client.force_login(self.ana)
        url = reverse('chat_especialista', args=[perfil.pk])
        for numero in range(30):
            self.client.post(url, {'texto': f'Mensaje {numero}'})
        conversacion = Conversacion.objects.get()
        respuesta = self.client.post(reverse('chat_conversacion', args=[conversacion.pk]),
                                     {'texto': 'Uno más'})
        self.assertEqual(respuesta.status_code, 429)
        self.assertEqual(Mensaje.objects.count(), 30)


# ===================================================================
# 5. Subidas de archivos
# ===================================================================

class SubidasTests(CarpetaTemporal, TestCase):

    def setUp(self):
        limpiar_cache(self)
        self.perfil = crear_especialista('luis_fisio', 'Luis', 'Pérez')
        self.client.force_login(self.perfil.usuario)
        self.url = reverse('subir_foto')

    def subir(self, archivo):
        return self.client.post(self.url, {'foto': archivo})

    def rechazada(self, respuesta):
        self.assertEqual(respuesta.status_code, 400)
        self.assertTrue(respuesta.context['foto_form'].errors)
        self.perfil.refresh_from_db()
        self.assertFalse(self.perfil.foto)
        self.assertEqual(self.archivos_guardados(), [])

    def test_texto_o_codigo_con_extension_de_imagen(self):
        disfrazados = [
            ('foto.png', b'<?php system($_GET["c"]); ?>', 'image/png'),
            ('foto.jpg', b'<html><script>alert(1)</script></html>', 'image/jpeg'),
            ('foto.png', b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
             'image/png'),
            ('foto.png', b'MZ\x90\x00' + b'\x00' * 200, 'image/png'),  # un .exe
            ('foto.png', b'\x89PNG\r\n\x1a\n' + b'basura' * 50, 'image/png'),  # PNG roto
        ]
        for nombre, contenido, tipo in disfrazados:
            with self.subTest(contenido=contenido[:12]):
                self.rechazada(self.subir(SimpleUploadedFile(nombre, contenido, tipo)))

    def test_gif_o_pdf_aunque_sean_reales(self):
        self.rechazada(self.subir(imagen_en_memoria('GIF', 'foto.png')))

    def test_imagen_de_mas_de_5_mb(self):
        enorme = SimpleUploadedFile('foto.png', b'\x89PNG' + os.urandom(6 * 1024 * 1024),
                                    'image/png')
        respuesta = self.subir(enorme)
        self.rechazada(respuesta)
        self.assertContains(respuesta, 'pesa más de 5 MB', status_code=400)

    def test_bomba_de_descompresion(self):
        """Un PNG de pocos KB que al abrirlo ocupa gigas (81 millones de píxeles)."""
        salida = io.BytesIO()
        Image.new('1', (9000, 9000)).save(salida, 'PNG')
        self.assertLess(len(salida.getvalue()), 1024 * 1024)
        self.rechazada(self.subir(SimpleUploadedFile('foto.png', salida.getvalue(),
                                                     'image/png')))

    def test_imagen_valida_se_guarda_con_nombre_aleatorio_en_carpeta_privada(self):
        respuesta = self.subir(imagen_en_memoria('PNG', '../../static/hackeo.png'))
        self.assertEqual(respuesta.status_code, 302)
        self.perfil.refresh_from_db()
        self.assertNotIn('hackeo', self.perfil.foto.name)
        self.assertTrue(self.perfil.foto.name.startswith('fotos/'))
        guardados = self.archivos_guardados()
        self.assertEqual(len(guardados), 1)
        self.assertTrue(guardados[0].startswith(self.carpeta))
        self.assertFalse(os.path.exists(os.path.join(settings.BASE_DIR, 'static', 'hackeo.png')))

    def test_peticion_anunciada_enorme_se_rechaza_sin_leerla(self):
        """Quien manda 1 GB llena el disco con archivos temporales antes de que el
        formulario revise los 5 MB. La app corta antes, solo con el tamaño anunciado."""
        respuesta = self.client.post(self.url, {'foto': imagen_en_memoria()},
                                     CONTENT_LENGTH=str(1024 * 1024 * 1024))
        self.assertEqual(respuesta.status_code, 413)
        self.assertContains(respuesta, 'demasiado grande', status_code=413)
        self.assertEqual(self.archivos_guardados(), [])

    def test_incidencia_con_mas_de_3_fotos(self):
        self.client.logout()
        fotos = [imagen_en_memoria(nombre=f'{n}.jpg') for n in range(4)]
        respuesta = self.client.post(reverse('reportar_incidencia', args=['fallo']), {
            'descripcion': 'x', 'correo_contacto': 'a@example.com', 'imagenes': fotos})
        self.assertEqual(respuesta.status_code, 400)
        self.assertEqual(Incidencia.objects.count(), 0)


# ===================================================================
# 6. CSRF: formularios enviados desde otra página
# ===================================================================

class CsrfTests(TestCase):
    """Otra página podría tener un formulario oculto que, al abrirla, mande un POST a
    Physio con la sesión de quien la visita. Sin el token CSRF, Django lo rechaza."""

    def setUp(self):
        self.ana = crear_usuario('ana')
        self.perfil = crear_especialista('luis_fisio', 'Luis', 'Pérez')
        self.cita = Cita.objects.create(
            paciente=self.ana, especialista=self.perfil.usuario,
            fecha_hora=timezone.now() + timedelta(days=3))
        self.cliente = Client(enforce_csrf_checks=True)
        self.cliente.force_login(self.ana)

    def test_post_sin_token_se_rechaza_y_no_cambia_nada(self):
        casos = [
            (reverse('cancelar_cita', args=[self.cita.pk]), {}),
            (reverse('mi_cuenta'), {'email': 'robado@example.com', 'first_name': 'X',
                                    'last_name': 'Y'}),
            (reverse('chat_especialista', args=[self.perfil.pk]), {'texto': 'spam'}),
            (reverse('eliminar_cuenta'), {'password': CONTRASENA}),
            (reverse('cambiar_contrasena'), {'old_password': CONTRASENA,
                                             'new_password1': 'Otra-clave-2026',
                                             'new_password2': 'Otra-clave-2026'}),
            (reverse('salir'), {}),
        ]
        for url, datos in casos:
            with self.subTest(url=url):
                self.assertEqual(self.cliente.post(url, datos).status_code, 403)
        self.cita.refresh_from_db()
        self.assertEqual(self.cita.estado, Cita.Estado.SOLICITADA)
        self.ana.refresh_from_db()
        self.assertEqual(self.ana.email, 'ana@correo-privado.example')
        self.assertTrue(self.ana.check_password(CONTRASENA))
        self.assertFalse(Mensaje.objects.exists())

    def test_con_token_si_funciona(self):
        pagina = self.cliente.get(reverse('mis_citas'))
        token = pagina.context['csrf_token']
        respuesta = self.cliente.post(reverse('cancelar_cita', args=[self.cita.pk]),
                                      {'csrfmiddlewaretoken': str(token)})
        self.assertEqual(respuesta.status_code, 302)

    def test_no_se_puede_meter_en_un_iframe(self):
        """Clickjacking: otra página no puede mostrar la nuestra escondida en un marco."""
        self.assertEqual(self.cliente.get(reverse('mi_cuenta'))['X-Frame-Options'], 'DENY')


# ===================================================================
# 7. Formularios y peticiones gigantes
# ===================================================================

class FormulariosGigantesTests(TestCase):

    def setUp(self):
        limpiar_cache(self)
        self.ana = crear_usuario('ana')
        self.perfil = crear_especialista('luis_fisio', 'Luis', 'Pérez')

    def test_mensaje_de_chat_muy_largo(self):
        self.client.force_login(self.ana)
        respuesta = self.client.post(reverse('chat_especialista', args=[self.perfil.pk]),
                                     {'texto': 'a' * (Mensaje.MAX_TEXTO + 1)})
        self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Mensaje.objects.exists())

    def test_incidencia_muy_larga(self):
        respuesta = self.client.post(reverse('reportar_incidencia', args=['fallo']), {
            'descripcion': 'a' * 100_000, 'correo_contacto': 'a@example.com'})
        self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Incidencia.objects.exists())

    def test_busqueda_muy_larga_se_recorta(self):
        respuesta = self.client.get(reverse('inicio'), {'q': 'fisio ' * 20_000})
        self.assertEqual(respuesta.status_code, 200)
        self.assertLessEqual(len(respuesta.context['q']), 100)

    def test_trayectoria_y_credenciales_tienen_limite(self):
        """Sin límite, un especialista podría guardar 2 MB de texto en su perfil
        público y cada visita a su perfil descargaría esos 2 MB."""
        self.client.force_login(self.perfil.usuario)
        datos = {'especialidad': 'Fisioterapia deportiva', 'estado': 'Jalisco',
                 'ciudad': 'Guadalajara', 'municipio': 'Zapopan', 'direccion': 'Calle 1'}
        for campo, maximo in (('trayectoria', PerfilEspecialista.MAX_TRAYECTORIA),
                              ('credenciales', PerfilEspecialista.MAX_CREDENCIALES)):
            with self.subTest(campo=campo):
                respuesta = self.client.post(reverse('mi_perfil'),
                                             {**datos, campo: 'a' * (maximo + 1)})
                self.assertEqual(respuesta.status_code, 200)
                self.assertIn(campo, respuesta.context['perfil_form'].errors)
                self.perfil.refresh_from_db()
                self.assertEqual(getattr(self.perfil, campo), '')

    @override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.PBKDF2PasswordHasher'])
    def test_contrasena_gigante_no_traba_el_servidor(self):
        """Una contraseña de 1 MB, con el cifrado REAL (PBKDF2, no el MD5 rápido de
        las pruebas), tarda casi lo mismo que una normal: PBKDF2 resume la contraseña
        una sola vez. Así que no hace falta un largo máximo."""
        inicio = time.monotonic()
        self.client.post(reverse('registro_paciente'), datos_registro())
        normal = time.monotonic() - inicio
        self.client.logout()
        inicio = time.monotonic()
        respuesta = self.client.post(reverse('registro_paciente'), datos_registro(
            email='gigante@example.com', username='gigante', password='aB3$' * 250_000))
        gigante = time.monotonic() - inicio
        self.assertEqual(respuesta.status_code, 302)
        self.assertLess(gigante, normal + 2)

    @override_settings(DEBUG=False)
    def test_demasiados_campos_o_texto_gigante_da_400_propio(self):
        muchos = {f'campo{n}': 'x' for n in range(settings.DATA_UPLOAD_MAX_NUMBER_FIELDS + 1)}
        texto_gigante = {'q': 'x' * (settings.DATA_UPLOAD_MAX_MEMORY_SIZE + 1)}
        for datos in (muchos, texto_gigante):
            with self.subTest(campos=len(datos)):
                respuesta = self.client.post(reverse('recuperar_contrasena'), datos)
                self.assertEqual(respuesta.status_code, 400)
                self.assertTemplateUsed(respuesta, '400.html')
                self.assertNotIn('TooManyFields', respuesta.content.decode())
                self.assertNotIn('RequestDataTooBig', respuesta.content.decode())


# ===================================================================
# 8. Errores con DEBUG=False
# ===================================================================

def _vista_que_falla(request):
    raise RuntimeError('Clave secreta: SECRETO-DE-PRUEBA en C:\\ruta\\interna.py')


def _vista_con_plantilla_rota(request):
    from django.shortcuts import render
    return render(request, 'no-existe-esta-plantilla.html')


urlpatterns = [
    path('prueba/falla/', _vista_que_falla),
    path('prueba/plantilla-rota/', _vista_con_plantilla_rota),
    path('', include('config.urls')),
]
handler400 = 'usuarios.views.error_400'
handler500 = 'usuarios.views.error_500'


@override_settings(ROOT_URLCONF=__name__, DEBUG=False)
class ErroresEnProduccionTests(TestCase):
    """Con DEBUG=True, Django muestra el error completo: código, rutas de archivos,
    variables y configuración. Con DEBUG=False debe salir nuestra página, sin nada de eso."""

    DETALLES = ['Traceback', 'RuntimeError', 'SECRETO-DE-PRUEBA', 'interna.py',
                'settings', 'SECRET_KEY', 'DB_PASSWORD', 'URLconf', 'TemplateDoesNotExist',
                'no-existe-esta-plantilla']

    def setUp(self):
        self.client.raise_request_exception = False

    def sin_detalles(self, respuesta, codigo):
        self.assertEqual(respuesta.status_code, codigo)
        contenido = respuesta.content.decode()
        for texto in self.DETALLES:
            self.assertNotIn(texto, contenido)
        self.assertIn('Physio', contenido)
        return contenido

    def test_500_propio_sin_detalles(self):
        contenido = self.sin_detalles(self.client.get('/prueba/falla/'), 500)
        self.assertIn('Algo falló de nuestro lado', contenido)

    def test_500_con_plantilla_rota(self):
        self.sin_detalles(self.client.get('/prueba/plantilla-rota/'), 500)

    def test_500_aunque_falle_la_propia_pagina_de_error(self):
        """Si dibujar 500.html también falla (por ejemplo, falta collectstatic),
        sale una página mínima en vez del error de Django."""
        from unittest import mock
        with mock.patch('usuarios.views.loader.get_template', side_effect=ValueError('x')):
            self.sin_detalles(self.client.get('/prueba/falla/'), 500)

    def test_404_no_lista_las_rutas(self):
        contenido = self.sin_detalles(self.client.get('/no-existe/'), 404)
        self.assertNotIn(settings.ROOT_URLCONF, contenido)

    def test_dominio_falso_da_400_propio(self):
        """Host: sitio-falso.com no está en ALLOWED_HOSTS."""
        respuesta = self.client.get('/', HTTP_HOST='sitio-falso.example')
        contenido = self.sin_detalles(respuesta, 400)
        self.assertNotIn('ALLOWED_HOSTS', contenido)
        self.assertNotIn('sitio-falso', contenido)

    def test_ajustes_seguros(self):
        # msg propio: si falla, la prueba NO imprime la clave en la pantalla
        self.assertFalse('django-insecure' in settings.SECRET_KEY,
                         msg='SECRET_KEY es la de ejemplo de Django')
        self.assertTrue(len(settings.SECRET_KEY) >= 50, msg='SECRET_KEY es muy corta')
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertNotEqual(settings.ALLOWED_HOSTS, ['*'])
        self.assertNotIn('*', settings.ALLOWED_HOSTS)
